"""General-purpose repository connectors: Zenodo, Figshare, Synapse.

These hold a mix of real datasets and journal artefacts (figures, PDFs, supplements).
Each connector therefore applies a *record-type* filter — a repository-specific
concern, unlike the disease/assay rules, which stay centralized in ``normalize``.
"""

from __future__ import annotations

import html
import logging
import re

from ..normalize import join
from ..schema import DatasetRecord
from .base import Connector, HarvestResult, utcnow

log = logging.getLogger(__name__)

TAG_RX = re.compile(r"<[^>]+>")


def strip_html(text: str, limit: int = 4000) -> str:
    return html.unescape(TAG_RX.sub(" ", text or "")).strip()[:limit]


# Zenodo/Figshare types that are journal artefacts rather than data.
ZENODO_KEEP = {"dataset", "software", "other"}
FIGSHARE_KEEP = {"dataset", "software", "collection", "code"}


class ZenodoConnector(Connector):
    key, label = "zenodo", "Zenodo"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        api = self.cfg["api"]
        size = int(self.cfg.get("page_size", 100))
        max_pages = int(self.cfg.get("max_pages", 5))
        seen: set[str] = set()

        for q in self.cfg.get("queries", []):
            started = utcnow()
            total, n_new, skipped = 0, 0, 0
            for page in range(1, max_pages + 1):
                res = self.client.fetch(
                    api, params={"q": q["term"], "size": size, "page": page,
                                 "sort": "bestmatch"}
                )
                if not res:
                    break
                total = ((res.get("hits") or {}).get("total")) or 0
                hits = (res.get("hits") or {}).get("hits") or []
                if not hits:
                    break
                for h in hits:
                    rid = str(h.get("id"))
                    if rid in seen:
                        continue
                    seen.add(rid)
                    m = h.get("metadata") or {}
                    rtype = ((m.get("resource_type") or {}).get("type") or "").lower()
                    if rtype not in ZENODO_KEEP:
                        skipped += 1
                        continue
                    out.records.append(self._to_record(h, m, rtype, q["name"]))
                    n_new += 1
                if page * size >= total:
                    break
            out.provenance.append(self.prov(
                q["name"], q["term"], api, total, n_new, started,
                notes=f"kept resource_type in {sorted(ZENODO_KEEP)}; {skipped} publications skipped",
            ))
        return out

    def _to_record(self, h: dict, m: dict, rtype: str, qname: str) -> DatasetRecord:
        rid = str(h.get("id"))
        rel = [r.get("identifier", "") for r in (m.get("related_identifiers") or [])
               if isinstance(r, dict)]
        return DatasetRecord(
            record_id=f"Zenodo:{rid}",
            repository="Zenodo",
            accession=rid,
            secondary_accessions=join(rel),
            title=m.get("title", ""),
            summary=strip_html(m.get("description", "")),
            sample_info=join(m.get("keywords") or []),
            publication_doi=m.get("doi") or h.get("doi", ""),
            access_type="open" if (m.get("access_right") == "open") else
                        (m.get("access_right") or "unknown"),
            data_url=h.get("links", {}).get("self_html")
                     or f"https://zenodo.org/records/{rid}",
            download_url=h.get("links", {}).get("files", ""),
            release_date=m.get("publication_date", ""),
            last_update_date=(h.get("updated") or "")[:10],
            notes=join([f"resource_type={rtype}",
                        f"license={(m.get('license') or {}).get('id','')}",
                        f"n_files={len(h.get('files') or [])}"]),
            source_query=qname,
            harvest_utc=utcnow(),
            raw_ref=f"zenodo:{rid}",
            extra={"searchable_extra": join(
                (m.get("keywords") or []) + [rtype] +
                [f.get("key", "") for f in (h.get("files") or [])][:40]
            )},
        )


class FigshareConnector(Connector):
    """Figshare is dominated by journal figures; only data-bearing types are kept."""

    key, label = "figshare", "Figshare"
    SEARCH = "https://api.figshare.com/v2/articles/search"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        size = int(self.cfg.get("page_size", 100))
        max_pages = int(self.cfg.get("max_pages", 5))
        seen: set[str] = set()

        for q in self.cfg.get("queries", []):
            started = utcnow()
            n_new, skipped, n_seen = 0, 0, 0
            for page in range(1, max_pages + 1):
                # Figshare rejects quoted phrases with HTTP 400; send bare terms.
                # No `order` key: `order=relevance` is also rejected (the valid values
                # are date/views/shares fields), and the default ordering is relevance.
                term = q["term"].replace('"', "")
                res = self.client.fetch(
                    self.SEARCH, method="POST",
                    json_body={"search_for": term, "page": page, "page_size": size},
                )
                if not res:
                    break
                if not isinstance(res, list) or not res:
                    break
                n_seen += len(res)
                for a in res:
                    aid = str(a.get("id"))
                    if aid in seen:
                        continue
                    seen.add(aid)
                    dtype = (a.get("defined_type_name") or "").lower()
                    if dtype not in FIGSHARE_KEEP:
                        skipped += 1
                        continue
                    out.records.append(self._to_record(a, dtype, q["name"]))
                    n_new += 1
                if len(res) < size:
                    break
            out.provenance.append(self.prov(
                q["name"], q["term"], self.SEARCH, n_seen, n_new, started,
                notes=f"kept defined_type_name in {sorted(FIGSHARE_KEEP)}; {skipped} artefacts skipped",
            ))
        return out

    def _to_record(self, a: dict, dtype: str, qname: str) -> DatasetRecord:
        aid = str(a.get("id"))
        detail = self.client.fetch(f"https://api.figshare.com/v2/articles/{aid}") or {}
        cats = [c.get("title", "") for c in (detail.get("categories") or [])
                if isinstance(c, dict)]
        tags = detail.get("tags") or []
        return DatasetRecord(
            record_id=f"Figshare:{aid}",
            repository="Figshare",
            accession=aid,
            title=strip_html(a.get("title", ""), 500),
            summary=strip_html(detail.get("description", "")),
            sample_info=join(tags),
            publication_doi=a.get("doi", "") or detail.get("doi", ""),
            access_type="open" if detail.get("is_public", True) else "restricted",
            data_url=a.get("url_public_html") or a.get("url", ""),
            download_url=f"https://api.figshare.com/v2/articles/{aid}/files",
            release_date=(a.get("published_date") or "")[:10],
            last_update_date=(a.get("modified_date") or "")[:10],
            notes=join([f"defined_type={dtype}", f"categories={join(cats)}"]),
            source_query=qname,
            harvest_utc=utcnow(),
            raw_ref=f"figshare:{aid}",
            extra={"searchable_extra": join(tags + cats + [dtype] +
                                            [f.get("name", "") for f in
                                             (detail.get("files") or [])][:40])},
        )


class SynapseConnector(Connector):
    """Synapse public search (no authentication needed for the search index).

    Downloading Synapse files does require an account and, for many projects, an
    accepted data-use agreement — recorded as ``access_type=registered``.
    """

    key, label = "synapse", "Synapse"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        api = self.cfg["api"]
        size = int(self.cfg.get("page_size", 50))
        max_pages = int(self.cfg.get("max_pages", 4))
        seen: set[str] = set()

        for q in self.cfg.get("queries", []):
            started = utcnow()
            found, n_new = 0, 0
            for page in range(max_pages):
                res = self.client.fetch(
                    api, method="POST",
                    json_body={"queryTerm": [q["term"]], "size": size, "start": page * size},
                )
                if not res:
                    break
                found = res.get("found", 0)
                hits = res.get("hits") or []
                if not hits:
                    break
                for h in hits:
                    sid = h.get("id")
                    if not sid or sid in seen:
                        continue
                    seen.add(sid)
                    out.records.append(self._to_record(h, q["name"]))
                    n_new += 1
                if (page + 1) * size >= found:
                    break
            out.provenance.append(self.prov(q["name"], q["term"], api, found, n_new, started))
        return out

    def _to_record(self, h: dict, qname: str) -> DatasetRecord:
        sid = h["id"]
        return DatasetRecord(
            record_id=f"Synapse:{sid}",
            repository="Synapse",
            accession=sid,
            title=h.get("name", ""),
            summary=strip_html(h.get("description", "")),
            species=join(h.get("species") or []),
            sample_info=join([f"tissue={join(h.get('tissue') or [])}",
                              f"disease={join(h.get('disease') or [])}",
                              f"platform={join(h.get('platform') or [])}"]),
            tissue=join(h.get("tissue") or []),
            data_modality=join(h.get("dataType") or h.get("assay") or []),
            access_type="registered",
            data_url=f"https://www.synapse.org/Synapse:{sid}",
            download_url=f"https://www.synapse.org/Synapse:{sid}",
            release_date=str(h.get("created_on", "") or ""),
            last_update_date=str(h.get("modified_on", "") or ""),
            notes=join([f"node_type={h.get('node_type','')}",
                        f"parent={h.get('parentId','')}",
                        "Synapse download requires an account and may require a DUA"]),
            source_query=qname,
            harvest_utc=utcnow(),
            raw_ref=f"synapse:{sid}",
            extra={"searchable_extra": join(
                (h.get("dataType") or []) + (h.get("assay") or []) +
                (h.get("platform") or []) + [h.get("node_type", "")]
            )},
        )
