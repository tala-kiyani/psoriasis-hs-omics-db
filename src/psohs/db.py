"""SQLite persistence and tabular exports."""

from __future__ import annotations

import csv
import json
import logging
import sqlite3
import subprocess
from pathlib import Path

from .config import DB_PATH, MANUAL_CURATION_CSV, PROCESSED_DIR, ensure_dirs
from .schema import SCHEMA_SQL, DatasetRecord

log = logging.getLogger(__name__)


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:  # noqa: BLE001
        return "uncommitted"


def upsert_records(conn: sqlite3.Connection, table: str, records: list[DatasetRecord]) -> int:
    if not records:
        return 0
    cols = DatasetRecord.columns()
    sql = (
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
        f"ON CONFLICT(record_id) DO UPDATE SET "
        + ", ".join(f"{c}=excluded.{c}" for c in cols if c != "record_id")
    )
    rows = [[r.as_row()[c] for c in cols] for r in records]
    conn.executemany(sql, rows)
    conn.commit()
    return len(rows)


def reconcile_partition(
    conn: sqlite3.Connection,
    accepted_ids: set[str],
    screened_ids: set[str],
) -> tuple[int, int]:
    """Delete rows stranded on the wrong side of the accept/screen-out partition.

    ``classify`` emits a *complete* partition of every harvested record into accepted
    and screened-out. Upsert alone cannot express that: when a tightened rule moves a
    record from ``datasets`` to ``screened_out``, the stale ``datasets`` row survives
    and the record is counted as accepted *and* rejected. (Observed with GSE141814, a
    mouse wound-healing study, once the comparative-aside rules became
    disease-agnostic.)

    The verdict is taken from the id sets the caller just loaded, not from row
    timestamps: replaying ``classify`` over an unchanged harvest gives both rows the
    same ``harvest_utc``, so a timestamp comparison cannot tell which side won.

    Manually added records are exempt — they exist only in ``datasets`` and are in
    neither incoming set, so they are never touched.

    Returns ``(n_removed_from_datasets, n_removed_from_screened_out)``.
    """
    n_d = conn.executemany(
        "DELETE FROM datasets WHERE record_id=?", [(r,) for r in sorted(screened_ids)]
    ).rowcount if screened_ids else 0
    n_s = conn.executemany(
        "DELETE FROM screened_out WHERE record_id=?", [(r,) for r in sorted(accepted_ids)]
    ).rowcount if accepted_ids else 0
    conn.commit()
    if n_d or n_s:
        log.info("reconcile: dropped %d stale accepted, %d stale screened-out row(s)", n_d, n_s)
    return n_d, n_s


def log_provenance(conn: sqlite3.Connection, entries: list[dict]) -> None:
    if not entries:
        return
    keys = [
        "run_id", "repository", "query_name", "query_string", "endpoint", "n_hits",
        "n_records", "started_utc", "finished_utc", "tool_version", "git_commit",
        "config_sha256", "notes",
    ]
    conn.executemany(
        f"INSERT INTO provenance ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
        [[e.get(k) for k in keys] for e in entries],
    )
    conn.commit()


def upsert_links(conn: sqlite3.Connection, links: list[tuple[str, str, str, str]]) -> None:
    if not links:
        return
    conn.executemany(
        "INSERT OR REPLACE INTO accession_links "
        "(record_id, linked_repository, linked_accession, relation) VALUES (?,?,?,?)",
        links,
    )
    conn.commit()


def apply_manual_curation(conn: sqlite3.Connection, path: Path = MANUAL_CURATION_CSV) -> int:
    """Load ``manual/manual_curation.csv`` into the ``curation`` table.

    The CSV is the human layer: it can confirm, reject, or correct any field of an
    automated record, and it can add records the APIs cannot reach (dbGaP, EGA,
    ImmPort) by supplying a ``record_id`` that does not exist yet.
    """
    if not path.exists():
        return 0
    n = 0
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            rid = (row.get("record_id") or "").strip()
            if not rid or rid.startswith("#"):
                continue
            known = set(DatasetRecord.columns())
            overrides = {
                k: v for k, v in row.items()
                if k in known and v not in (None, "") and k != "record_id"
            }
            conn.execute(
                "INSERT INTO curation (record_id, curation_status, curator, curated_utc, "
                "field_overrides, curation_notes) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(record_id) DO UPDATE SET curation_status=excluded.curation_status, "
                "curator=excluded.curator, curated_utc=excluded.curated_utc, "
                "field_overrides=excluded.field_overrides, curation_notes=excluded.curation_notes",
                (
                    rid,
                    row.get("curation_status") or "confirmed",
                    row.get("curator") or "",
                    row.get("curated_utc") or "",
                    json.dumps(overrides, ensure_ascii=False),
                    row.get("curation_notes") or "",
                ),
            )
            # Manually added records: insert a stub so the override has a target row.
            exists = conn.execute(
                "SELECT 1 FROM datasets WHERE record_id=?", (rid,)
            ).fetchone()
            if not exists and row.get("repository"):
                cols = DatasetRecord.columns()
                stub = DatasetRecord(record_id=rid, curation_status="manual")
                for k, v in overrides.items():
                    setattr(stub, k, v)
                srow = stub.as_row()
                conn.execute(
                    f"INSERT INTO datasets ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [srow[c] for c in cols],
                )
            # Push overrides onto the live row so exports reflect curation.
            for col, val in overrides.items():
                conn.execute(f"UPDATE datasets SET {col}=? WHERE record_id=?", (val, rid))
            conn.execute(
                "UPDATE datasets SET curation_status=? WHERE record_id=?",
                (row.get("curation_status") or "confirmed", rid),
            )
            n += 1
    conn.commit()
    return n


EXPORT_COLUMNS = [
    "repository", "accession", "title", "disease", "species", "is_animal_model",
    "n_samples", "sample_info", "tissue", "cell_types", "sc_technology",
    "data_modality", "other_modalities", "is_spatial", "platform",
    "publication_pmid", "publication_doi", "access_type", "data_url",
    "download_url", "release_date", "last_update_date", "confidence",
    "review_required", "curation_status", "secondary_accessions", "source_query",
    "evidence", "notes", "record_id",
]


def export(conn: sqlite3.Connection, outdir: Path = PROCESSED_DIR) -> dict[str, Path]:
    """Write CSV / TSV / JSONL / XLSX exports of the accepted datasets."""
    import pandas as pd

    outdir.mkdir(parents=True, exist_ok=True)
    df = pd.read_sql_query(
        "SELECT * FROM v_datasets_curated ORDER BY disease, repository, accession", conn
    )
    cols = [c for c in EXPORT_COLUMNS if c in df.columns]
    df = df[cols + [c for c in df.columns if c not in cols]]

    paths = {
        "csv": outdir / "psohs_singlecell_datasets.csv",
        "tsv": outdir / "psohs_singlecell_datasets.tsv",
        "jsonl": outdir / "psohs_singlecell_datasets.jsonl",
        "xlsx": outdir / "psohs_singlecell_datasets.xlsx",
    }
    df.to_csv(paths["csv"], index=False, encoding="utf-8")
    df.to_csv(paths["tsv"], index=False, sep="\t", encoding="utf-8")
    df.to_json(paths["jsonl"], orient="records", lines=True, force_ascii=False)

    screened = pd.read_sql_query(
        "SELECT repository, accession, title, disease, screened_out_reason, data_url "
        "FROM screened_out ORDER BY screened_out_reason, repository", conn
    )
    screened.to_csv(outdir / "screened_out.csv", index=False, encoding="utf-8")

    try:
        with pd.ExcelWriter(paths["xlsx"], engine="openpyxl") as xw:
            df.to_excel(xw, sheet_name="single_cell_datasets", index=False)
            screened.to_excel(xw, sheet_name="screened_out", index=False)
            pd.read_sql_query("SELECT * FROM provenance", conn).to_excel(
                xw, sheet_name="provenance", index=False
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("xlsx export skipped: %s", exc)
        paths.pop("xlsx")
    return paths
