"""Single Cell Portal (Broad) and Human Cell Atlas (Azul) connectors.

Both are single-cell-only repositories, so the assay filter is nearly always
satisfied; the work here is disease screening and pulling the rich metadata these
two provide (cell counts, annotated cell types, cross-repository accessions).
"""

from __future__ import annotations

import json
import logging

from ..normalize import join
from ..schema import DatasetRecord
from .base import Connector, HarvestResult, utcnow

log = logging.getLogger(__name__)


class ScpConnector(Connector):
    key, label = "scp", "Single Cell Portal"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        api = self.cfg["api"]
        seen: set[str] = set()
        for q in self.cfg.get("queries", []):
            started = utcnow()
            res = self.client.fetch(
                api,
                params={"type": "study", "terms": q["term"]},
                headers={"Accept": "application/json"},
            )
            if not res:
                out.provenance.append(
                    self.prov(q["name"], q["term"], api, 0, 0, started, notes="no response")
                )
                continue
            n_new = 0
            for s in res.get("studies") or []:
                acc = s.get("accession")
                if not acc or acc in seen:
                    continue
                seen.add(acc)
                meta = s.get("metadata") or {}
                url = s.get("study_url") or ""
                if url and not url.startswith("http"):
                    url = "https://singlecell.broadinstitute.org" + url
                rec = DatasetRecord(
                    record_id=f"SCP:{acc}",
                    repository="Single Cell Portal",
                    accession=acc,
                    title=s.get("name", ""),
                    summary=(s.get("description") or "")[:4000],
                    species=join(meta.get("species") or meta.get("taxon_names") or []),
                    n_samples=str(meta.get("biosample_count") or ""),
                    sample_info=join([f"{k}={join(v) if isinstance(v, list) else v}"
                                      for k, v in meta.items() if v]),
                    cell_types=join(meta.get("cell_type") or []),
                    data_modality="scRNA-seq" if s.get("cell_count") else "",
                    access_type="open" if s.get("public", True) else "controlled",
                    data_url=url or f"https://singlecell.broadinstitute.org/single_cell/study/{acc}",
                    download_url=(url + "?tab=download") if url else "",
                    notes=join([
                        f"cells={s.get('cell_count','')}",
                        f"genes={s.get('gene_count','')}",
                        f"source={s.get('study_source','')}",
                        f"matched_terms={join(list(s.get('term_matches') or []))}",
                    ]),
                    source_query=q["name"],
                    harvest_utc=utcnow(),
                    raw_ref=f"scp:{acc}",
                    # SCP hosts single-cell data exclusively; make that explicit to the
                    # shared classifier instead of relying on wording in the abstract.
                    extra={"searchable_extra": join(
                        ["single cell", json.dumps(meta, default=str)[:2000]]
                    )},
                )
                out.records.append(rec)
                n_new += 1
            out.provenance.append(
                self.prov(q["name"], q["term"], api, res.get("total_studies", 0), n_new, started)
            )
        return out


class HcaConnector(Connector):
    """HCA Azul: facet-filtered query plus a full catalogue title scan.

    The facet query is precise but depends on submitters having filled in
    ``sampleDisease``; the catalogue scan catches projects that name the disease only
    in the title/description. Both feed the same dedup key.
    """

    key, label = "hca", "Human Cell Atlas"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        api = self.cfg["api"]
        size = int(self.cfg.get("page_size", 100))
        seen: set[str] = set()

        passes = [
            ("disease_facet_psoriasis", {"sampleDisease": {"is": ["psoriasis"]}}),
            ("full_catalogue_scan", None),
        ]
        for name, filters in passes:
            started = utcnow()
            params = {"size": size}
            if filters:
                params["filters"] = json.dumps(filters)
            total, n_new, url = 0, 0, api
            while url:
                res = self.client.fetch(url, params=params if url == api else None)
                if not res:
                    break
                total = res.get("pagination", {}).get("total", total)
                for hit in res.get("hits") or []:
                    eid = hit.get("entryId")
                    if not eid or eid in seen:
                        continue
                    seen.add(eid)
                    out.records.append(self._to_record(hit, name))
                    n_new += 1
                url = res.get("pagination", {}).get("next")
                params = None
            out.provenance.append(
                self.prov(name, json.dumps(filters) if filters else "(all projects)",
                          api, total, n_new, started)
            )
        return out

    def _to_record(self, hit: dict, qname: str) -> DatasetRecord:
        p = (hit.get("projects") or [{}])[0]
        donors = hit.get("donorOrganisms") or [{}]
        specimens = hit.get("specimens") or [{}]
        susp = hit.get("cellSuspensions") or [{}]
        protocols = hit.get("protocols") or []

        species, diseases, n_donors = [], [], 0
        for d in donors:
            species += d.get("genusSpecies") or []
            diseases += d.get("disease") or []
            n_donors += d.get("donorCount") or 0
        organs, organparts = [], []
        for s in specimens:
            organs += s.get("organ") or []
            organparts += s.get("organPart") or []
            diseases += s.get("disease") or []
        cell_types, total_cells = [], 0
        for c in susp:
            cell_types += c.get("selectedCellType") or []
            total_cells += c.get("totalCells") or 0

        lib, instruments = [], []
        for pr in protocols:
            lib += pr.get("libraryConstructionApproach") or []
            instruments += pr.get("instrumentManufacturerModel") or []

        accs = p.get("accessions") or []
        cross = [f"{a.get('namespace','')}:{a.get('accession','')}" for a in accs
                 if isinstance(a, dict)]
        pubs = p.get("publications") or []
        doi = next((pb.get("doi") for pb in pubs if pb.get("doi")), "")
        pmid = next((str(pb.get("publicationId") or "") for pb in pubs
                     if pb.get("publicationId")), "")
        ptitle = next((pb.get("publicationTitle", "") for pb in pubs), "")

        eid = hit["entryId"]
        rec = DatasetRecord(
            record_id=f"HCA:{eid}",
            repository="Human Cell Atlas",
            accession=p.get("projectShortname") or eid,
            secondary_accessions=join(cross),
            title=p.get("projectTitle", ""),
            summary=(p.get("projectDescription") or "")[:4000],
            disease="",  # set by the shared classifier
            species=join(species),
            n_samples=str(n_donors or ""),
            sample_info=join([f"organ={join(organs)}", f"organPart={join(organparts[:15])}",
                              f"disease_annotated={join(diseases)}",
                              f"donors={n_donors}", f"cells={total_cells or p.get('estimatedCellCount','')}"]),
            tissue=join(organs),
            cell_types=join(cell_types),
            sc_technology=join(lib),
            platform=join(instruments),
            publication_doi=doi or "",
            publication_pmid=pmid,
            publication_title=ptitle,
            access_type="controlled" if (p.get("dataUseRestriction") or "") not in
                        ("", "NRES", None) else "open",
            data_url=f"https://data.humancellatlas.org/explore/projects/{eid}",
            download_url=f"https://data.humancellatlas.org/explore/projects/{eid}/get-curl-command",
            release_date=(hit.get("dates") or [{}])[0].get("aggregateSubmissionDate", "") or "",
            last_update_date=(hit.get("dates") or [{}])[0].get("aggregateLastModifiedDate", "") or "",
            notes=join([f"dataUseRestriction={p.get('dataUseRestriction','')}",
                        f"estimatedCellCount={p.get('estimatedCellCount','')}",
                        f"laboratory={join(p.get('laboratory') or [])}"]),
            source_query=qname,
            harvest_utc=utcnow(),
            raw_ref=f"hca:{eid}",
            extra={"searchable_extra": join(
                ["single cell", *lib, *instruments, *diseases, *organs, *cell_types]
            )},
        )
        links = []
        for a in accs:
            if not isinstance(a, dict):
                continue
            ns = (a.get("namespace") or "").lower()
            # Map Azul's namespace strings onto the repository labels the rest of the
            # pipeline uses. `dbgap`/`ega`/`biostudies` were previously passed through
            # verbatim, so `accession_links` held both "dbgap" and "dbGaP" and the
            # dbGaP connector's exact-match filter saw only half the cross-references.
            repo = {"geo_series": "GEO", "array_express": "ArrayExpress",
                    "insdc_project": "BioProject", "insdc_study": "SRA",
                    "dbgap": "dbGaP", "ega": "EGA", "biostudies": "BioStudies",
                    "biostudies_study": "BioStudies"}.get(ns, ns)
            if a.get("accession"):
                links.append((rec.record_id, repo, a["accession"], "hca_project_accession"))
        # Links are attached by the caller through HarvestResult; stash for it.
        rec.extra["links"] = links
        return rec
