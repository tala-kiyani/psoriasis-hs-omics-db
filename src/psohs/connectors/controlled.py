"""Controlled-access repository connectors: EGA and ImmPort.

Both are included because a psoriasis/HS single-cell atlas is incomplete without
them, but each needed a workaround that is worth stating plainly:

* **EGA** — the metadata API (``EGA-API-Version: 3``) accepts ``limit``/``offset``
  but silently ignores free-text parameters (``query``, ``search``, ``title`` all
  return the unfiltered list). Verified 2026-08. The connector therefore pages the
  study and dataset catalogues and applies the disease filter locally.
* **ImmPort** — the documented Data Query API needs a bearer token, but the portal's
  own search index is reachable unauthenticated and returns full study metadata.
  That is what is used here; the token path stays available for bulk export.
"""

from __future__ import annotations

import logging
import os
import re

from ..normalize import join
from ..schema import DatasetRecord
from .base import Connector, HarvestResult, utcnow

log = logging.getLogger(__name__)

# Cheap pre-filter so the local scan does not classify 20k irrelevant studies.
DISEASE_PREFILTER = re.compile(r"psoria|hidradenitis|acne inversa|verneuil", re.I)


class EgaConnector(Connector):
    key, label = "ega", "EGA"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        base = self.cfg["api"].rstrip("/")
        limit = int(self.cfg.get("page_size", 500))
        max_records = int(self.cfg.get("max_records", 20000))

        for kind in ("studies", "datasets"):
            started = utcnow()
            url = f"{base}/{kind}"
            scanned, kept = 0, 0
            offset = 0
            while offset < max_records:
                page = self.client.fetch(url, params={"limit": limit, "offset": offset})
                if not isinstance(page, list) or not page:
                    break
                scanned += len(page)
                for item in page:
                    if not isinstance(item, dict):
                        continue
                    acc = item.get("accession_id") or ""
                    if not acc or acc.startswith("DUMMY"):
                        continue
                    blob = " ".join(str(item.get(k) or "") for k in
                                    ("title", "description", "abstract"))
                    if not DISEASE_PREFILTER.search(blob):
                        continue
                    out.records.append(self._to_record(item, kind, acc))
                    kept += 1
                if len(page) < limit:
                    break
                offset += limit
            out.provenance.append(self.prov(
                f"{kind}_catalogue_scan",
                "(API ignores free-text params; full catalogue paged and filtered locally)",
                url, scanned, kept, started,
                notes=f"limit={limit}; stopped at offset={offset}",
            ))
        return out

    def _to_record(self, item: dict, kind: str, acc: str) -> DatasetRecord:
        pmids = item.get("pubmed_ids") or []
        if isinstance(pmids, str):
            pmids = [pmids]
        techs = item.get("technologies") or []
        dtypes = item.get("dataset_types") or []
        return DatasetRecord(
            record_id=f"EGA:{acc}",
            repository="EGA",
            accession=acc,
            title=item.get("title", "") or "",
            summary=join([item.get("description") or "", item.get("abstract") or ""], " "),
            n_samples=str(item.get("num_samples") or ""),
            sc_technology=join(techs),
            data_modality=join(dtypes),
            publication_pmid=join([str(p) for p in pmids], ","),
            access_type=item.get("access_type") or "controlled",
            data_url=f"https://ega-archive.org/{'studies' if kind == 'studies' else 'datasets'}/{acc}",
            download_url="https://ega-archive.org/access/download/ (DAC approval required)",
            release_date=str(item.get("released_date") or "")[:10],
            notes=join([f"ega_object={kind[:-1]}",
                        f"study_type={item.get('study_type','')}",
                        "access requires Data Access Committee approval"]),
            source_query=f"{kind}_catalogue_scan",
            harvest_utc=utcnow(),
            raw_ref=f"ega:{acc}",
            review_required=1,
            extra={"searchable_extra": join(techs + dtypes + [item.get("study_type", "")])},
        )


class ImmPortConnector(Connector):
    key, label = "immport", "ImmPort"
    PUBLIC_SEARCH = "https://www.immport.org/shared/data/query/api/search/study"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        seen: set[str] = set()
        for q in self.cfg.get("queries", []):
            started = utcnow()
            res = self.client.fetch(self.PUBLIC_SEARCH, params={"term": q["term"]})
            if not res:
                out.provenance.append(self.prov(
                    q["name"], q["term"], self.PUBLIC_SEARCH, 0, 0, started,
                    notes="no response; fall back to manual search (see REPOSITORY_NOTES.md)",
                ))
                continue
            hits = ((res.get("hits") or {}).get("hits")) or []
            total = (((res.get("hits") or {}).get("total")) or {}).get("value", len(hits))
            n_new = 0
            for h in hits:
                s = h.get("_source") or {}
                acc = s.get("study_accession") or ""
                if not acc or acc in seen:
                    continue
                seen.add(acc)
                out.records.append(self._to_record(s, acc, q["name"]))
                n_new += 1
            out.provenance.append(self.prov(
                q["name"], q["term"], self.PUBLIC_SEARCH, total, n_new, started,
                notes="unauthenticated portal search index; token API unused",
            ))
        if os.environ.get("IMMPORT_USERNAME") and os.environ.get("IMMPORT_PASSWORD"):
            log.info("ImmPort credentials present; token-based bulk export is a manual step")
        return out

    def _to_record(self, s: dict, acc: str, qname: str) -> DatasetRecord:
        assays = s.get("assay_method") or []
        conds = s.get("condition_or_disease") or []
        return DatasetRecord(
            record_id=f"ImmPort:{acc}",
            repository="ImmPort",
            accession=acc,
            title=s.get("brief_title", "") or "",
            summary=(s.get("brief_description") or "")[:4000],
            species=join(s.get("species") or []),
            n_samples=str(s.get("actual_enrollment") or s.get("study_size_number") or ""),
            sample_info=join([f"conditions={join(conds)}",
                              f"biosample_type={join(s.get('biosample_type') or [])}",
                              f"arms={join(s.get('arm_name') or [])}",
                              f"age_range={s.get('age_range','')}"]),
            data_modality=join(assays),
            publication_pmid=join([str(p) for p in (s.get("pubmed_id") or [])], ","),
            publication_doi=s.get("doi", "") or "",
            access_type="registered",
            data_url=f"https://www.immport.org/shared/study/{acc}",
            download_url=f"https://www.immport.org/shared/study/{acc}?filterState=%7B%7D",
            release_date=str(s.get("initial_data_release_date") or "")[:10],
            last_update_date=str(s.get("latest_data_release_date") or "")[:10],
            notes=join([f"research_focus={join(s.get('research_focus') or [])}",
                        f"pi={join(s.get('study_pi') or [])}",
                        "ImmPort download requires free registration"]),
            source_query=qname,
            harvest_utc=utcnow(),
            raw_ref=f"immport:{acc}",
            extra={"searchable_extra": join(assays + conds +
                                            (s.get("biosample_type") or []) +
                                            (s.get("research_focus") or []))},
        )
