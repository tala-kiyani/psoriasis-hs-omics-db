"""Pipeline stages and CLI.

    psohs harvest [--repos geo,sra,...] [--no-cache]
    psohs classify
    psohs load
    psohs export
    psohs report
    psohs run            # harvest -> classify -> load -> curate -> export -> report

Stages communicate through files, not memory, so any stage can be re-run alone:

    data/raw/_cache/**        cached API responses      (harvest)
    data/interim/records.jsonl  unified, unclassified   (harvest)
    data/interim/classified.jsonl                       (classify)
    data/processed/psohs_omics.sqlite                   (load)
    data/processed/*.csv|tsv|jsonl|xlsx                 (export)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import fields as dc_fields
from pathlib import Path

from . import __version__
from .config import INTERIM_DIR, PROCESSED_DIR, RECORDS_JSONL, ensure_dirs, settings
from .connectors import REGISTRY
from .db import (
    apply_manual_curation,
    connect,
    export,
    init_db,
    log_provenance,
    reconcile_partition,
    upsert_links,
    upsert_records,
)
from .http import HttpClient
from .linking import group_records
from .normalize import finalize
from .schema import DatasetRecord

log = logging.getLogger("psohs")
CLASSIFIED_JSONL = INTERIM_DIR / "classified.jsonl"
LINKS_JSON = INTERIM_DIR / "links.json"
PROV_JSON = INTERIM_DIR / "provenance.json"


# ---------------------------------------------------------------------------
def _dump(records: list[DatasetRecord], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            row = r.as_row()
            row["_searchable_extra"] = r.extra.get("searchable_extra", "")
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _load(path: Path) -> list[DatasetRecord]:
    known = {f.name for f in dc_fields(DatasetRecord)}
    out = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            d = json.loads(line)
            extra = {"searchable_extra": d.pop("_searchable_extra", "")}
            rec = DatasetRecord(**{k: v for k, v in d.items() if k in known})
            rec.extra = extra
            out.append(rec)
    return out


def searchable_text(rec: DatasetRecord) -> str:
    """Everything the classifier is allowed to look at, in one string."""
    return " \n ".join(filter(None, [
        rec.title, rec.summary, rec.sample_info, rec.cell_types, rec.data_modality,
        rec.other_modalities, rec.sc_technology, rec.platform, rec.tissue, rec.notes,
        rec.extra.get("searchable_extra", ""),
    ]))


def _dedupe_records(records: list[DatasetRecord]) -> list[DatasetRecord]:
    """Enforce ``record_id`` uniqueness, loudly.

    ``load`` upserts on ``record_id``, so a duplicate is collapsed there *silently* and
    the harvest count stops matching the row count — which is how three
    ``dbGaP:phs001539`` records went unnoticed until the two totals were compared by
    hand. Dedupe here instead and name the offenders: a duplicate ``record_id`` is
    always a connector bug, never a property of the source data.
    """
    out: dict[str, DatasetRecord] = {}
    dups: dict[str, int] = {}
    for rec in records:
        if rec.record_id in out:
            dups[rec.record_id] = dups.get(rec.record_id, 1) + 1
            continue
        out[rec.record_id] = rec
    for rid, n in sorted(dups.items()):
        log.error("duplicate record_id %s emitted %d times; kept the first occurrence "
                  "- fix the connector rather than relying on this", rid, n)
    return list(out.values())


# ---------------------------------------------------------------------------
def stage_harvest(repos: list[str] | None, use_cache: bool = True) -> None:
    ensure_dirs()
    cfg = settings()
    run_id = time.strftime("run_%Y%m%dT%H%M%SZ", time.gmtime())
    client = HttpClient(use_cache=use_cache)

    selected = [k for k in REGISTRY if (not repos or k in repos) and cfg.repo_enabled(k)]
    # dbGaP is derived from the others; force it last.
    selected = [k for k in selected if k != "dbgap"] + (["dbgap"] if "dbgap" in selected else [])

    all_records: list[DatasetRecord] = []
    all_links: list[tuple[str, str, str, str]] = []
    all_prov: list[dict] = []

    for key in selected:
        rcfg = cfg.repo(key)
        cls = REGISTRY[key]
        log.info("harvesting %s (%s)", key, rcfg.get("label", key))
        try:
            if key == "dbgap":
                conn = cls(client, rcfg, run_id, upstream_links=all_links,
                           upstream_records=all_records)
            else:
                conn = cls(client, rcfg, run_id)
            res = conn.harvest()
        except Exception as exc:  # noqa: BLE001 - one dead repo must not kill the run
            log.exception("connector %s failed: %s", key, exc)
            continue
        # Connectors that stash links on records (HCA) are drained here.
        for rec in res.records:
            for lk in rec.extra.pop("links", []) or []:
                res.links.append(lk)
        all_records += res.records
        all_links += res.links
        all_prov += res.provenance
        log.info("  %s -> %d records", key, len(res.records))

    all_records = _dedupe_records(all_records)
    _dump(all_records, RECORDS_JSONL)
    LINKS_JSON.write_text(json.dumps(all_links, ensure_ascii=False), encoding="utf-8")
    PROV_JSON.write_text(json.dumps(all_prov, ensure_ascii=False), encoding="utf-8")
    log.info("harvest complete: %d records | http: %s", len(all_records), client.stats)


def stage_classify() -> tuple[list[DatasetRecord], list[DatasetRecord]]:
    records = _load(RECORDS_JSONL)
    links = json.loads(LINKS_JSON.read_text(encoding="utf-8")) if LINKS_JSON.exists() else []
    accepted, screened = [], []
    for rec in records:
        rec, ok = finalize(rec, searchable_text(rec))
        (accepted if ok else screened).append(rec)

    n_groups = group_records(accepted, [tuple(x) for x in links])
    _dump(accepted, CLASSIFIED_JSONL)
    _dump(screened, INTERIM_DIR / "screened_out.jsonl")
    log.info(
        "classify: %d accepted (%d distinct studies) | %d screened out",
        len(accepted), n_groups, len(screened),
    )
    return accepted, screened


def stage_load() -> None:
    accepted = _load(CLASSIFIED_JSONL)
    screened = _load(INTERIM_DIR / "screened_out.jsonl")
    links = json.loads(LINKS_JSON.read_text(encoding="utf-8")) if LINKS_JSON.exists() else []
    prov = json.loads(PROV_JSON.read_text(encoding="utf-8")) if PROV_JSON.exists() else []

    conn = connect()
    init_db(conn)
    n1 = upsert_records(conn, "datasets", accepted)
    n2 = upsert_records(conn, "screened_out", screened)
    # The two tables are one partition; drop rows a rule change moved to the other side.
    reconcile_partition(
        conn, {r.record_id for r in accepted}, {r.record_id for r in screened}
    )
    upsert_links(conn, [tuple(x) for x in links])
    log_provenance(conn, prov)
    log.info("load: datasets=%d screened_out=%d links=%d provenance=%d", n1, n2, len(links), len(prov))
    conn.close()


def stage_curate() -> None:
    conn = connect()
    init_db(conn)
    n = apply_manual_curation(conn)
    log.info("curate: %d manual curation rows applied", n)
    conn.close()


def stage_export() -> None:
    conn = connect()
    init_db(conn)
    paths = export(conn)
    for k, p in paths.items():
        log.info("export %-5s -> %s", k, p)
    conn.close()


def stage_report() -> str:
    conn = connect()
    init_db(conn)
    q = lambda sql: conn.execute(sql).fetchall()  # noqa: E731

    # Every count below reads `v_datasets_curated`, not `datasets`: a curator's
    # `rejected` verdict must be reflected in the headline numbers, otherwise the
    # report and the exports disagree about how many datasets there are.
    lines = [
        "# Psoriasis / HS single-cell omics database — summary",
        "",
        f"generated: {time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())}  |  psohs {__version__}",
        "",
    ]
    total = q("SELECT COUNT(*) FROM v_datasets_curated")[0][0]
    groups = q("SELECT COUNT(DISTINCT study_group) FROM v_datasets_curated")[0][0]
    prim = q("SELECT COUNT(*) FROM v_datasets_curated WHERE is_group_primary=1")[0][0]
    flagged = q("SELECT COUNT(*) FROM v_datasets_curated WHERE review_required=1")[0][0]
    scr = q("SELECT COUNT(*) FROM screened_out")[0][0]
    rej = q("SELECT COUNT(*) FROM curation WHERE curation_status='rejected'")[0][0]
    lines += [
        f"- accepted records: **{total}**",
        f"- distinct studies after cross-repository grouping: **{groups}** ({prim} primary records)",
        f"- records still flagged for manual review: **{flagged}**",
        f"- disease-relevant records screened out (not single-cell): **{scr}**",
        f"- records rejected by a curator: **{rej}**",
        "",
        "## Records per repository",
        "",
        "| repository | records | primary | flagged for review |",
        "|---|---:|---:|---:|",
    ]
    for row in q(
        "SELECT repository, COUNT(*), SUM(is_group_primary), SUM(review_required) "
        "FROM v_datasets_curated GROUP BY repository ORDER BY 2 DESC"
    ):
        lines.append(f"| {row[0]} | {row[1]} | {row[2] or 0} | {row[3] or 0} |")

    lines += ["", "## Disease", "", "| disease | records | studies |", "|---|---:|---:|"]
    for row in q(
        "SELECT disease, COUNT(*), COUNT(DISTINCT study_group) FROM v_datasets_curated "
        "GROUP BY disease ORDER BY 2 DESC"
    ):
        lines.append(f"| {row[0]} | {row[1]} | {row[2]} |")

    lines += ["", "## Species", "", "| species | records |", "|---|---:|"]
    for row in q(
        "SELECT CASE WHEN species='' THEN '(unstated)' ELSE species END, COUNT(*) "
        "FROM v_datasets_curated GROUP BY 1 ORDER BY 2 DESC LIMIT 15"
    ):
        lines.append(f"| {row[0]} | {row[1]} |")

    lines += ["", "## Data modality", "", "| modality | records |", "|---|---:|"]
    for row in q(
        "SELECT data_modality, COUNT(*) FROM v_datasets_curated GROUP BY 1 ORDER BY 2 DESC LIMIT 20"
    ):
        lines.append(f"| {row[0] or '(unstated)'} | {row[1]} |")

    lines += ["", "## Why records were screened out", "",
              "| reason | records |", "|---|---:|"]
    for row in q(
        "SELECT screened_out_reason, COUNT(*) FROM screened_out GROUP BY 1 ORDER BY 2 DESC"
    ):
        lines.append(f"| {row[0]} | {row[1]} |")

    cur = q("SELECT curation_status, COUNT(*) FROM curation GROUP BY 1 ORDER BY 2 DESC")
    if cur:
        lines += ["", "## Manual curation applied", "",
                  "| verdict | records |", "|---|---:|"]
        lines += [f"| {row[0]} | {row[1]} |" for row in cur]

    lines += ["", "## Query provenance (last run)", "",
              "| repository | query | hits | records |", "|---|---|---:|---:|"]
    for row in q(
        "SELECT repository, query_name, n_hits, n_records FROM provenance "
        "WHERE run_id=(SELECT MAX(run_id) FROM provenance) ORDER BY repository, query_name"
    ):
        lines.append(f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} |")

    text = "\n".join(lines) + "\n"
    out = PROCESSED_DIR / "SUMMARY.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    log.info("report -> %s", out)
    conn.close()
    return text


# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="psohs", description=__doc__.split("\n")[0])
    p.add_argument("stage", choices=["harvest", "classify", "load", "curate", "export",
                                     "report", "run"])
    p.add_argument("--repos", default="", help="comma-separated subset, e.g. geo,scp,hca")
    p.add_argument("--no-cache", action="store_true", help="bypass the HTTP response cache")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    repos = [x.strip() for x in a.repos.split(",") if x.strip()] or None

    if a.stage in ("harvest", "run"):
        stage_harvest(repos, use_cache=not a.no_cache)
    if a.stage in ("classify", "run"):
        stage_classify()
    if a.stage in ("load", "run"):
        stage_load()
    if a.stage in ("curate", "run"):
        stage_curate()
    if a.stage in ("export", "run"):
        stage_export()
    if a.stage in ("report", "run"):
        print(stage_report())
    return 0


if __name__ == "__main__":
    sys.exit(main())
