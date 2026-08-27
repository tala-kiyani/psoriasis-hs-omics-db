"""EMBL-EBI connectors: BioStudies / ArrayExpress and the Single Cell Expression Atlas.

BioStudies search returns only a snippet, so each hit is followed by a detail fetch
(``/studies/{accno}``) to pull Organism, Study type, Description and the sample
subsection — the fields the database actually needs.

The Single Cell Expression Atlas exposes its whole catalogue in one call; it is
screened locally rather than through a remote free-text search, so the disease and
assay rules stay identical to every other repository.
"""

from __future__ import annotations

import logging
import re

from ..normalize import join
from ..schema import DatasetRecord
from .base import Connector, HarvestResult, utcnow

log = logging.getLogger(__name__)

# BioStudies mints `S-EPMC<pmcid>` for data attached to a Europe PMC article, so the
# accession itself carries the publication link — no extra lookup needed.
SEPMC_RX = re.compile(r"^S-EPMC(\d+)$", re.I)


def _attrs(node: dict) -> dict:
    return {
        (a.get("name") or "").strip(): (a.get("value") or "")
        for a in (node.get("attributes") or [])
        if isinstance(a, dict)
    }


class BioStudiesConnector(Connector):
    key, label = "biostudies", "BioStudies/ArrayExpress"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        api = self.cfg["api"]
        page_size = int(self.cfg.get("page_size", 100))
        seen: set[str] = set()

        for q in self.cfg.get("queries", []):
            started = utcnow()
            coll = q.get("collection", "arrayexpress")
            cap = int(q.get("max_records", 200))
            params = {"query": q["term"], "pageSize": page_size, "page": 1}
            if coll and coll != "all":
                params["collection"] = coll
            total, n_new, fetched = 0, 0, 0
            while fetched < cap:
                res = self.client.fetch(api, params=dict(params))
                if not res:
                    break
                total = res.get("totalHits", 0)
                hits = res.get("hits") or []
                if not hits:
                    break
                for h in hits:
                    if fetched >= cap:
                        break
                    acc = h.get("accession")
                    fetched += 1
                    if not acc or acc in seen:
                        continue
                    seen.add(acc)
                    out.records.append(self._to_record(h, coll, q["name"]))
                    n_new += 1
                if params["page"] * page_size >= total:
                    break
                params["page"] += 1
            out.provenance.append(
                self.prov(q["name"], q["term"], f"{api}?collection={coll}",
                          total, n_new, started,
                          notes=f"detail fetched per hit; page_size={page_size}; "
                                f"cap={cap}; hits_inspected={fetched}"
                                + ("; TRUNCATED at cap" if total > cap else ""))
            )
        return out

    def _to_record(self, hit: dict, coll: str, qname: str) -> DatasetRecord:
        acc = hit["accession"]
        detail = self.client.fetch(f"https://www.ebi.ac.uk/biostudies/api/v1/studies/{acc}") or {}
        sec = detail.get("section") or {}
        a = _attrs(sec)
        top = _attrs(detail)

        organism, sample_bits, n_samples, protocols = "", [], "", []
        for sub in sec.get("subsections") or []:
            if not isinstance(sub, dict):
                continue
            stype = (sub.get("type") or "").lower()
            sa = _attrs(sub)
            if stype == "samples":
                organism = organism or sa.get("Organism", "")
                n_samples = sa.get("Sample count", "") or n_samples
                sample_bits += [f"{k}={v}" for k, v in sa.items() if k != "Organism"]
            elif "assay" in stype:
                sample_bits += [f"{k}={v}" for k, v in sa.items()]
            elif "protocol" in stype:
                protocols.append(join(list(sa.values())))

        is_ae = acc.upper().startswith("E-")
        # BioStudies returns explicit JSON nulls for absent fields, so `.get(k, "")`
        # yields None rather than "". Coalesce before any string operation.
        def s(*candidates) -> str:
            for c in candidates:
                if c:
                    return str(c)
            return ""

        pmc = SEPMC_RX.match(acc)
        notes = [f"files={s(hit.get('files'))}", f"collection={coll or 'all'}"]
        if pmc:
            notes.append(f"source publication: https://europepmc.org/article/PMC/PMC{pmc.group(1)}")
            notes.append("BioStudies entry is data attached to a Europe PMC article, "
                         "not a primary repository submission")

        return DatasetRecord(
            record_id=f"{'ArrayExpress' if is_ae else 'BioStudies'}:{acc}",
            repository="ArrayExpress" if is_ae else "BioStudies",
            accession=acc,
            title=s(a.get("Title"), hit.get("title")),
            summary=s(a.get("Description"), hit.get("content"))[:4000],
            species=s(organism, a.get("Organism")),
            n_samples=s(n_samples),
            sample_info=join(sample_bits[:30]),
            data_modality=s(a.get("Study type")),
            publication_doi=s(top.get("DOI"), a.get("DOI")),
            publication_pmid=f"PMC{pmc.group(1)}" if pmc else "",
            access_type="open" if hit.get("isPublic", True) else "restricted",
            data_url=f"https://www.ebi.ac.uk/biostudies/{'arrayexpress/' if is_ae else ''}studies/{acc}",
            download_url=f"https://www.ebi.ac.uk/biostudies/files/{acc}/",
            release_date=s(hit.get("release_date")),
            notes=join(notes),
            source_query=qname,
            harvest_utc=utcnow(),
            raw_ref=f"biostudies:{acc}",
            extra={"searchable_extra": join(
                [s(a.get("Study type")), *sample_bits[:30], *protocols[:10]]
            )},
        )


class SceaConnector(Connector):
    """Single Cell Expression Atlas — every experiment here is single-cell by design."""

    key, label = "scea", "Single Cell Expression Atlas"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        started = utcnow()
        api = self.cfg["api"]
        res = self.client.fetch(api) or {}
        experiments = res.get("experiments") or []
        for e in experiments:
            acc = e.get("experimentAccession")
            if not acc:
                continue
            desc = e.get("experimentDescription", "") or ""
            factors = join(e.get("experimentalFactors") or [])
            techs = join(e.get("technologyType") or [])
            rec = DatasetRecord(
                record_id=f"SCEA:{acc}",
                repository="Single Cell Expression Atlas",
                accession=acc,
                secondary_accessions=acc if acc.startswith("E-") else "",
                title=desc,
                summary=join([desc, factors, e.get("rawExperimentType", "")]),
                species=e.get("species", ""),
                n_samples=str(e.get("numberOfAssays") or ""),
                sample_info=factors,
                sc_technology=techs,
                data_modality=(e.get("rawExperimentType", "") or "").replace("_", " ").lower(),
                access_type="open",
                data_url=f"https://www.ebi.ac.uk/gxa/sc/experiments/{acc}",
                download_url=f"https://www.ebi.ac.uk/gxa/sc/experiments/{acc}/downloads",
                release_date=e.get("loadDate", ""),
                last_update_date=e.get("lastUpdate", ""),
                notes="processed expression matrices + cell-type annotation available via SCEA",
                source_query="full_catalogue_scan",
                harvest_utc=utcnow(),
                raw_ref=f"scea:{acc}",
                extra={"searchable_extra": join([techs, factors, e.get("rawExperimentType", ""),
                                                 "single cell"])},
            )
            out.records.append(rec)
            if acc.startswith("E-"):
                out.links.append((rec.record_id, "ArrayExpress", acc, "scea_reuses_arrayexpress"))
        out.provenance.append(self.prov(
            "full_catalogue_scan", "(no remote query; full catalogue filtered locally)",
            api, len(experiments), len(out.records), started,
            notes="entire SCEA catalogue screened with the shared disease/assay rules",
        ))
        return out
