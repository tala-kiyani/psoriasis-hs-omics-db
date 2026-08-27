"""Connector protocol.

A connector turns one repository's API into a list of ``DatasetRecord`` objects plus
provenance entries. It must not filter on disease or assay — that belongs to
``normalize.finalize`` so the rules stay in one place for every repository.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..http import HttpClient
from ..schema import DatasetRecord


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass
class HarvestResult:
    records: list[DatasetRecord] = field(default_factory=list)
    provenance: list[dict] = field(default_factory=list)
    links: list[tuple[str, str, str, str]] = field(default_factory=list)

    def extend(self, other: HarvestResult) -> HarvestResult:
        self.records += other.records
        self.provenance += other.provenance
        self.links += other.links
        return self


class Connector:
    key: str = ""
    label: str = ""

    def __init__(self, client: HttpClient, cfg: dict, run_id: str):
        self.client = client
        self.cfg = cfg
        self.run_id = run_id

    def harvest(self) -> HarvestResult:  # pragma: no cover - interface
        raise NotImplementedError

    def prov(self, query_name: str, query_string: str, endpoint: str,
             n_hits: int, n_records: int, started: str, notes: str = "") -> dict:
        import hashlib

        from ..config import CONFIG_DIR

        h = hashlib.sha256()
        for name in sorted(("queries.yaml", "filters.yaml")):
            h.update((CONFIG_DIR / name).read_bytes())
        from .. import __version__
        from ..db import git_commit

        return {
            "run_id": self.run_id,
            "repository": self.label,
            "query_name": query_name,
            "query_string": query_string,
            "endpoint": endpoint,
            "n_hits": n_hits,
            "n_records": n_records,
            "started_utc": started,
            "finished_utc": utcnow(),
            "tool_version": __version__,
            "git_commit": git_commit(),
            "config_sha256": h.hexdigest()[:16],
            "notes": notes,
        }
