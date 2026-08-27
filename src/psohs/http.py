"""Rate-limited, retrying, disk-cached HTTP client.

Two properties matter for reproducibility:

1. **Caching.** Every distinct request is stored under ``data/raw/_cache`` keyed by
   a hash of (method, url, params, body). Re-running the pipeline replays the cache
   instead of re-querying, so downstream changes can be tested without hammering
   public APIs and without the result set shifting underneath you.
2. **Provenance.** Each response is written alongside the request that produced it,
   so any row in the final database can be traced to a raw payload.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import time
from collections import defaultdict
from typing import Any
from urllib.parse import urlparse

import requests

from .config import CACHE_DIR, NCBI_API_KEY, NCBI_EMAIL, NCBI_TOOL

log = logging.getLogger(__name__)

# Minimum seconds between requests, per host.
RATE_LIMITS = {
    "eutils.ncbi.nlm.nih.gov": 0.34 if not NCBI_API_KEY else 0.11,
    "www.ncbi.nlm.nih.gov": 0.4,
    "www.ebi.ac.uk": 0.2,
    "service.azul.data.humancellatlas.org": 0.2,
    "singlecell.broadinstitute.org": 0.35,
    "zenodo.org": 0.5,
    # Figshare starts answering HTTP 403 (not 429) under sustained load from one IP;
    # 1.2 s/request kept a ~400-record detail sweep clean. Do not lower.
    "api.figshare.com": 1.2,
    "repo-prod.prod.sagebase.org": 0.3,
    "metadata.ega-archive.org": 0.25,
}
RETRY_STATUS = {403, 429, 500, 502, 503, 504}
"""Statuses worth retrying with backoff.

429 and 5xx are the obvious ones. **403 is here deliberately**: Figshare throttles by
returning ``403 Forbidden`` with an HTML body rather than 429, and holds a cooldown
window on the client IP. Article IDs that 403 during a burst return 200 a few minutes
later, so treating 403 as permanent silently loses records.
"""

DEFAULT_RATE = 0.25
USER_AGENT = f"{NCBI_TOOL}/0.1 (+https://github.com/) {NCBI_EMAIL}".strip()


class HttpClient:
    def __init__(self, use_cache: bool = True, timeout: int = 60, max_retries: int = 4):
        self.session = requests.Session()
        # Some endpoints (Single Cell Portal) answer 406 without an explicit Accept.
        self.session.headers.update(
            {"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"}
        )
        self.use_cache = use_cache
        self.timeout = timeout
        self.max_retries = max_retries
        self._last_call: dict[str, float] = defaultdict(float)
        self.stats = {"cache_hits": 0, "requests": 0, "errors": 0}

    # -- internals ---------------------------------------------------------
    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        wait = RATE_LIMITS.get(host, DEFAULT_RATE)
        elapsed = time.monotonic() - self._last_call[host]
        if elapsed < wait:
            time.sleep(wait - elapsed)
        self._last_call[host] = time.monotonic()

    @staticmethod
    def _cache_key(method: str, url: str, params: Any, data: Any) -> str:
        blob = json.dumps(
            {"m": method, "u": url, "p": params, "d": data}, sort_keys=True, default=str
        )
        return hashlib.sha256(blob.encode()).hexdigest()[:24]

    def _cache_path(self, key: str, url: str):
        host = urlparse(url).netloc.replace(":", "_")
        d = CACHE_DIR / host
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{key}.json.gz"

    # -- public API --------------------------------------------------------
    def fetch(
        self,
        url: str,
        *,
        params: dict | None = None,
        method: str = "GET",
        json_body: dict | None = None,
        headers: dict | None = None,
        parse: str = "json",
    ) -> Any:
        """Fetch ``url`` and return parsed JSON (``parse='json'``) or raw text.

        Returns ``None`` on unrecoverable failure rather than raising, so one dead
        endpoint cannot abort a multi-repository harvest.
        """
        key = self._cache_key(method, url, params, json_body)
        cpath = self._cache_path(key, url)

        if self.use_cache and cpath.exists():
            self.stats["cache_hits"] += 1
            with gzip.open(cpath, "rt", encoding="utf-8") as fh:
                payload = json.load(fh)
            return payload["body"] if parse != "json" else payload["parsed"]

        body = None
        for attempt in range(self.max_retries):
            try:
                self._throttle(url)
                self.stats["requests"] += 1
                resp = self.session.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    timeout=self.timeout,
                )
                # 4xx other than the throttle codes is a deterministic client error:
                # the same request will fail identically, so retrying only wastes time
                # and rate budget. Surface the server's message, which usually names
                # the offending parameter.
                if 400 <= resp.status_code < 500 and resp.status_code not in RETRY_STATUS:
                    log.error(
                        "%s %s -> HTTP %d (not retried): %s",
                        method, url, resp.status_code, resp.text[:300],
                    )
                    self.stats["errors"] += 1
                    return None
                if resp.status_code in RETRY_STATUS:
                    raise requests.HTTPError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                body = resp.text
                break
            except Exception as exc:  # noqa: BLE001 - deliberately broad, see docstring
                backoff = 2**attempt
                log.warning("%s %s failed (attempt %d): %s", method, url, attempt + 1, exc)
                if attempt == self.max_retries - 1:
                    self.stats["errors"] += 1
                    return None
                time.sleep(backoff)

        parsed = None
        if parse == "json" and body is not None:
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                log.warning("non-JSON response from %s", url)
                self.stats["errors"] += 1
                return None

        if self.use_cache:
            with gzip.open(cpath, "wt", encoding="utf-8") as fh:
                json.dump(
                    {
                        "request": {"method": method, "url": url, "params": params,
                                    "json": json_body},
                        "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "body": body,
                        "parsed": parsed,
                    },
                    fh,
                )
        return parsed if parse == "json" else body

    # -- NCBI helpers ------------------------------------------------------
    def entrez(self, endpoint: str, **params) -> Any:
        """Call an E-utilities endpoint with tool/email/api_key attached."""
        base = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/{endpoint}.fcgi"
        params.setdefault("tool", NCBI_TOOL)
        if NCBI_EMAIL:
            params.setdefault("email", NCBI_EMAIL)
        if NCBI_API_KEY:
            params.setdefault("api_key", NCBI_API_KEY)
        parse = "json" if params.get("retmode") == "json" else "text"
        return self.fetch(base, params=params, parse=parse)
