"""NCBI connectors: GEO (gds), SRA, BioProject, and dbGaP-by-cross-reference.

All three use E-utilities esearch -> esummary with the shared rate-limited client.
GEO is the highest-yield source, so its per-sample titles are pulled into the
searchable text: strings like "psoriasis1 10x scRNA-seq" are frequently the only
place the chemistry is stated.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET

from ..normalize import join
from ..schema import DatasetRecord
from .base import Connector, HarvestResult, utcnow

log = logging.getLogger(__name__)

PHS_RX = re.compile(r"\bphs\d{6}(?:\.v\d+\.p\d+)?\b", re.I)
CHUNK = 200


def _phs_version(phs: str) -> tuple[int, int]:
    """Sort key for competing citations of one dbGaP study: (version, participant set).

    An unversioned ``phs001539`` sorts below ``phs001539.v1.p1``, so ``max()`` picks the
    most specific citation available.
    """
    m = re.match(r"phs\d+(?:\.v(\d+)(?:\.p(\d+))?)?$", phs, re.I)
    if not m or not m.group(1):
        return (0, 0)
    return (int(m.group(1)), int(m.group(2) or 0))


def _esearch_ids(conn: Connector, db: str, term: str, retmax: int) -> tuple[list[str], int]:
    res = conn.client.entrez(
        "esearch", db=db, term=term, retmax=retmax, retmode="json", usehistory="n"
    )
    if not res or "esearchresult" not in res:
        return [], 0
    r = res["esearchresult"]
    return r.get("idlist", []), int(r.get("count", 0))


def _esummary(conn: Connector, db: str, ids: list[str]) -> dict:
    out = {}
    for i in range(0, len(ids), CHUNK):
        chunk = ids[i : i + CHUNK]
        res = conn.client.entrez("esummary", db=db, id=",".join(chunk), retmode="json")
        if not res or "result" not in res:
            continue
        for uid, rec in res["result"].items():
            if uid != "uids" and isinstance(rec, dict):
                out[uid] = rec
    return out


# ---------------------------------------------------------------------------
class GeoConnector(Connector):
    key, label = "geo", "GEO"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        db = self.cfg.get("entrez_db", "gds")
        retmax = int(self.cfg.get("retmax", 1000))
        seen: dict[str, DatasetRecord] = {}

        for q in self.cfg.get("queries", []):
            started = utcnow()
            term = " ".join(q["term"].split())
            ids, count = _esearch_ids(self, db, term, retmax)
            summaries = _esummary(self, db, ids)
            n_new = 0
            for uid, s in summaries.items():
                if (s.get("entrytype") or "").upper() != "GSE":
                    continue
                acc = s.get("accession") or f"GDS{uid}"
                rid = f"GEO:{acc}"
                if rid in seen:
                    seen[rid].source_query = join([seen[rid].source_query, q["name"]], ",")
                    continue
                rec, links = self._to_record(s, acc, q["name"])
                seen[rid] = rec
                out.links += links
                n_new += 1
            out.provenance.append(
                self.prov(q["name"], term, f"eutils/esummary?db={db}", count, n_new, started,
                          notes=f"retmax={retmax}; ids_retrieved={len(ids)}")
            )
        out.records = list(seen.values())
        return out

    def _to_record(self, s: dict, acc: str, qname: str):
        samples = s.get("samples") or []
        sample_titles = [x.get("title", "") for x in samples if isinstance(x, dict)]
        pmids = [str(p) for p in (s.get("pubmedids") or [])]
        ftp = s.get("ftplink") or ""
        rel_text = join(
            [f"{r.get('relationtype','')}={r.get('targetobject','')}"
             for r in (s.get("extrelations") or []) + (s.get("relations") or [])
             if isinstance(r, dict)]
        )
        bioproject = s.get("bioproject") or ""

        rec = DatasetRecord(
            record_id=f"GEO:{acc}",
            repository="GEO",
            accession=acc,
            secondary_accessions=join([bioproject, rel_text]),
            title=s.get("title", ""),
            summary=s.get("summary", ""),
            species=join([t.strip() for t in (s.get("taxon") or "").split(";")]),
            n_samples=str(s.get("n_samples") or len(samples) or ""),
            sample_info=join(sample_titles[:40]),
            platform=join([f"GPL{g}" for g in str(s.get("gpl") or "").split(";") if g]),
            data_modality=s.get("gdstype", ""),
            publication_pmid=join(pmids, ","),
            access_type="open",
            data_url=f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={acc}",
            download_url=ftp.replace("ftp://", "https://") if ftp else "",
            release_date=s.get("pdat", ""),
            notes=join([f"supplementary_files={s.get('suppfile','')}" if s.get("suppfile") else ""]),
            source_query=qname,
            harvest_utc=utcnow(),
            raw_ref=f"eutils:gds:{s.get('uid','')}",
            extra={"searchable_extra": join([s.get("gdstype", ""), *sample_titles, rel_text])},
        )
        links = []
        if bioproject:
            links.append((rec.record_id, "BioProject", bioproject, "geo_series_to_bioproject"))
        for phs in PHS_RX.findall(f"{rec.summary} {rel_text}"):
            links.append((rec.record_id, "dbGaP", phs, "mentioned_in_geo_series"))
        for srp in re.findall(r"\bSRP\d{6,}\b", rel_text):
            links.append((rec.record_id, "SRA", srp, "geo_series_to_sra_study"))
        return rec, links


# ---------------------------------------------------------------------------
def _parse_expxml(blob: str) -> dict:
    """Parse the SRA esummary ``expxml`` fragment (not a valid standalone doc)."""
    try:
        root = ET.fromstring(f"<root>{blob}</root>")
    except ET.ParseError:
        return {}
    g = {}
    if (t := root.find(".//Summary/Title")) is not None:
        g["title"] = t.text or ""
    if (p := root.find(".//Platform")) is not None:
        g["platform"] = f"{p.text or ''} {p.attrib.get('instrument_model','')}".strip()
    if (st := root.find(".//Study")) is not None:
        g["study_acc"] = st.attrib.get("acc", "")
        g["study_name"] = st.attrib.get("name", "")
    if (o := root.find(".//Organism")) is not None:
        g["organism"] = o.attrib.get("ScientificName", "")
        g["taxid"] = o.attrib.get("taxid", "")
    if (ld := root.find(".//Library_descriptor")) is not None:
        for tag in ("LIBRARY_NAME", "LIBRARY_STRATEGY", "LIBRARY_SOURCE",
                    "LIBRARY_SELECTION", "LIBRARY_CONSTRUCTION_PROTOCOL"):
            el = ld.find(tag)
            if el is not None and el.text:
                g[tag.lower()] = el.text.strip()
    if (b := root.find(".//Bioproject")) is not None:
        g["bioproject"] = (b.text or "").strip()
    if (e := root.find(".//Experiment")) is not None:
        g["experiment_acc"] = e.attrib.get("acc", "")
    if (sub := root.find(".//Submitter")) is not None:
        g["center"] = sub.attrib.get("center_name", "")
    stats = root.find(".//Statistics")
    if stats is not None:
        g["total_runs"] = stats.attrib.get("total_runs", "")
    return g


class SraConnector(Connector):
    """SRA is experiment-level; records are rolled up to study (SRP/PRJ) level."""

    key, label = "sra", "SRA"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        db = self.cfg.get("entrez_db", "sra")
        retmax = int(self.cfg.get("retmax", 3000))
        studies: dict[str, dict] = {}

        for q in self.cfg.get("queries", []):
            started = utcnow()
            term = " ".join(q["term"].split())
            ids, count = _esearch_ids(self, db, term, retmax)
            summaries = _esummary(self, db, ids)
            n_new = 0
            for uid, s in summaries.items():
                g = _parse_expxml(s.get("expxml", ""))
                study = g.get("study_acc") or g.get("bioproject") or f"SRA_UID_{uid}"
                st = studies.setdefault(
                    study,
                    {"study": study, "queries": set(), "titles": set(), "platforms": set(),
                     "organisms": set(), "strategies": set(), "protocols": set(),
                     "libnames": set(), "bioprojects": set(), "n_exp": 0,
                     "dates": set(), "uids": set(), "study_name": g.get("study_name", "")},
                )
                st["queries"].add(q["name"])
                st["titles"].add(g.get("title", ""))
                st["platforms"].add(g.get("platform", ""))
                st["organisms"].add(g.get("organism", ""))
                st["strategies"].add(g.get("library_strategy", ""))
                st["protocols"].add((g.get("library_construction_protocol", "") or "")[:400])
                st["libnames"].add(g.get("library_name", ""))
                if g.get("bioproject"):
                    st["bioprojects"].add(g["bioproject"])
                st["n_exp"] += 1
                st["dates"].add(s.get("createdate", ""))
                st["uids"].add(uid)
                if g.get("study_name") and not st["study_name"]:
                    st["study_name"] = g["study_name"]
                n_new += 1
            out.provenance.append(
                self.prov(q["name"], term, f"eutils/esummary?db={db}", count, n_new, started,
                          notes=f"experiment-level hits rolled up to studies; retmax={retmax}")
            )

        for study, st in studies.items():
            acc = study
            rec = DatasetRecord(
                record_id=f"SRA:{acc}",
                repository="SRA",
                accession=acc,
                secondary_accessions=join(sorted(st["bioprojects"])),
                title=st["study_name"] or join(sorted(st["titles"]))[:300],
                summary=join(sorted(st["titles"]))[:2000],
                species=join(sorted(st["organisms"])),
                n_samples=str(st["n_exp"]),
                sample_info=join(sorted(x for x in st["libnames"] if x)[:40]),
                platform=join(sorted(x for x in st["platforms"] if x)),
                other_modalities=join(sorted(x for x in st["strategies"] if x)),
                access_type="open",
                data_url=f"https://www.ncbi.nlm.nih.gov/sra/?term={acc}",
                download_url=f"https://trace.ncbi.nlm.nih.gov/Traces/study/?acc={acc}",
                release_date=min(sorted(x for x in st["dates"] if x), default=""),
                notes=f"{st['n_exp']} SRA experiments matched",
                source_query=join(sorted(st["queries"]), ","),
                harvest_utc=utcnow(),
                raw_ref=f"eutils:sra:{join(sorted(st['uids'])[:5], ',')}",
                extra={"searchable_extra": join(
                    sorted(st["protocols"]) + sorted(st["strategies"]) + sorted(st["libnames"])
                )},
            )
            out.records.append(rec)
            for bp in st["bioprojects"]:
                out.links.append((rec.record_id, "BioProject", bp, "sra_study_to_bioproject"))
            if acc.lower().startswith("phs"):
                out.links.append((rec.record_id, "dbGaP", acc, "sra_study_is_dbgap"))
        return out


# ---------------------------------------------------------------------------
class BioProjectConnector(Connector):
    """BioProject: catches consortium/controlled-access projects with no GEO series."""

    key, label = "bioproject", "BioProject"

    def harvest(self) -> HarvestResult:
        out = HarvestResult()
        db = self.cfg.get("entrez_db", "bioproject")
        retmax = int(self.cfg.get("retmax", 1000))
        for q in self.cfg.get("queries", []):
            started = utcnow()
            term = " ".join(q["term"].split())
            ids, count = _esearch_ids(self, db, term, retmax)
            summaries = _esummary(self, db, ids)
            for uid, s in summaries.items():
                acc = s.get("project_acc") or f"BP_UID_{uid}"
                desc = s.get("project_description", "") or ""
                rec = DatasetRecord(
                    record_id=f"BioProject:{acc}",
                    repository="BioProject",
                    accession=acc,
                    title=s.get("project_title") or s.get("project_name", ""),
                    summary=desc,
                    species=s.get("organism_name", ""),
                    data_modality=s.get("project_data_type", ""),
                    access_type="open",
                    data_url=f"https://www.ncbi.nlm.nih.gov/bioproject/{acc}",
                    release_date=(s.get("registration_date") or "").split()[0],
                    notes=join([
                        f"submitter={s.get('submitter_organization','')}",
                        f"method={s.get('project_methodtype','')}",
                    ]),
                    source_query=q["name"],
                    harvest_utc=utcnow(),
                    raw_ref=f"eutils:bioproject:{uid}",
                    extra={"searchable_extra": join([
                        s.get("project_data_type", ""), s.get("project_methodtype", ""),
                        s.get("project_target_material", ""), s.get("keyword", ""),
                    ])},
                )
                out.records.append(rec)
                for phs in PHS_RX.findall(f"{rec.title} {desc}"):
                    out.links.append((rec.record_id, "dbGaP", phs, "phs_in_bioproject"))
            out.provenance.append(
                self.prov(q["name"], term, f"eutils/esummary?db={db}", count,
                          len(summaries), started)
            )
        return out


# ---------------------------------------------------------------------------
class DbGapConnector(Connector):
    """dbGaP has no Entrez/JSON search endpoint (verified: no ``gap`` db in einfo).

    Discovery is therefore *derived*: every ``phsNNNNNN`` accession mentioned by a
    harvested GEO/SRA/BioProject record becomes a dbGaP candidate. This is
    intentionally incomplete — ``docs/REPOSITORY_NOTES.md`` documents the manual
    browse that must accompany it, and hits go into ``manual/manual_curation.csv``.
    """

    key, label = "dbgap", "dbGaP"

    def __init__(self, client, cfg, run_id, upstream_links=None, upstream_records=None):
        super().__init__(client, cfg, run_id)
        self.upstream_links = upstream_links or []
        self.upstream_records = upstream_records or []

    def harvest(self) -> HarvestResult:
        started = utcnow()
        out = HarvestResult()
        # Keyed on the *version-stripped* accession, because that is what `record_id`
        # uses. Keying on the versioned string instead produced three records all
        # claiming `dbGaP:phs001539` — HCA cites that study as "phs001539",
        # "phs001539.v1.p1" and "phs001539.v4.p1" from three different projects — and
        # the upsert in `load` then silently kept one, dropping the other two referrers.
        candidates: dict[str, dict[str, set[str]]] = {}

        def cite(phs: str, source: str) -> None:
            entry = candidates.setdefault(
                phs.split(".")[0].lower(), {"versions": set(), "sources": set()}
            )
            entry["versions"].add(phs)
            entry["sources"].add(source)

        for rid, repo, acc, rel in self.upstream_links:
            if repo.lower() == "dbgap":
                cite(acc, f"{rid}({rel})")
        for rec in self.upstream_records:
            for phs in PHS_RX.findall(f"{rec.title} {rec.summary} {rec.secondary_accessions}"):
                cite(phs, rec.record_id)

        for base, entry in sorted(candidates.items()):
            versions = sorted(entry["versions"], key=_phs_version)
            best = versions[-1]
            sources = sorted(entry["sources"])
            out.records.append(DatasetRecord(
                record_id=f"dbGaP:{base}",
                repository="dbGaP",
                accession=best,
                secondary_accessions=join(v for v in versions if v != best),
                title=f"dbGaP study {best} (cross-referenced from {join(sources, ', ')})",
                summary=join(sources, " "),
                access_type="controlled",
                data_url=(
                    "https://www.ncbi.nlm.nih.gov/projects/gap/cgi-bin/study.cgi?study_id="
                    + best
                ),
                notes=join([
                    "derived from cross-reference; title/metadata require dbGaP login to confirm",
                    f"cited as {join(versions)}" if len(versions) > 1 else "",
                ]),
                source_query="derived_from_cross_references",
                harvest_utc=utcnow(),
                review_required=1,
                extra={"searchable_extra": join(sources)},
            ))
        out.provenance.append(self.prov(
            "derived_from_cross_references",
            "phs\\d{6} regex over GEO/SRA/BioProject/HCA records",
            "n/a (no public dbGaP search API)",
            len(candidates), len(out.records), started,
            notes="dbGaP requires manual browse; see docs/REPOSITORY_NOTES.md",
        ))
        return out
