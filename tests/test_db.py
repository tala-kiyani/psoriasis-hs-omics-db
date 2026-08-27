"""Persistence tests: schema round-trip, the accept/screen-out partition, curation."""

from __future__ import annotations

import sqlite3

import pytest

from psohs.db import apply_manual_curation, init_db, reconcile_partition, upsert_records
from psohs.schema import DatasetRecord


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    init_db(c)
    yield c
    c.close()


def rec(rid="GEO:GSE1", **kw) -> DatasetRecord:
    base = dict(repository="GEO", accession="GSE1", title="scRNA-seq of psoriasis skin",
                disease="psoriasis", is_single_cell=1, sc_tier="high", confidence=0.85)
    base.update(kw)
    return DatasetRecord(record_id=rid, **base)


def test_schema_round_trip_preserves_every_column(conn):
    r = rec(n_samples="12", species="Homo sapiens", is_animal_model=0,
            sc_technology="10x Genomics Chromium 3' v3", review_required=1)
    upsert_records(conn, "datasets", [r])
    row = conn.execute("SELECT * FROM datasets WHERE record_id=?", (r.record_id,)).fetchone()
    for col in DatasetRecord.columns():
        assert row[col] == getattr(r, col), col


def test_n_samples_stays_text(conn):
    """Repositories disagree on what a sample is; casting to INTEGER invents
    comparability that does not exist."""
    upsert_records(conn, "datasets", [rec(n_samples="9 donors, 18 libraries")])
    assert conn.execute("SELECT n_samples FROM datasets").fetchone()[0] == "9 donors, 18 libraries"


def test_upsert_is_idempotent(conn):
    upsert_records(conn, "datasets", [rec()])
    upsert_records(conn, "datasets", [rec(title="corrected title")])
    rows = conn.execute("SELECT title FROM datasets").fetchall()
    assert len(rows) == 1 and rows[0][0] == "corrected title"


class TestPartition:
    """`datasets` and `screened_out` are one partition, never overlapping.

    Regression: a tightened rule moved GSE141814 to `screened_out` but the stale
    `datasets` row survived, so the record was counted as accepted *and* rejected.
    """

    def test_tightened_rule_drops_the_stale_accepted_row(self, conn):
        upsert_records(conn, "datasets", [rec()])
        # Re-classified: same record, now rejected.
        upsert_records(conn, "screened_out",
                       [rec(is_single_cell=0, screened_out_reason="below_min_confidence:0.3")])
        n_d, n_s = reconcile_partition(conn, accepted_ids=set(), screened_ids={"GEO:GSE1"})
        assert (n_d, n_s) == (1, 0)
        assert conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM screened_out").fetchone()[0] == 1

    def test_loosened_rule_drops_the_stale_screened_row(self, conn):
        upsert_records(conn, "screened_out", [rec(screened_out_reason="no_single_cell_evidence")])
        upsert_records(conn, "datasets", [rec()])
        n_d, n_s = reconcile_partition(conn, accepted_ids={"GEO:GSE1"}, screened_ids=set())
        assert (n_d, n_s) == (0, 1)
        assert conn.execute("SELECT COUNT(*) FROM screened_out").fetchone()[0] == 0

    def test_no_overlap_after_reconcile(self, conn):
        upsert_records(conn, "datasets", [rec("GEO:A"), rec("GEO:B")])
        upsert_records(conn, "screened_out", [rec("GEO:B"), rec("GEO:C")])
        reconcile_partition(conn, accepted_ids={"GEO:A"}, screened_ids={"GEO:B", "GEO:C"})
        overlap = conn.execute(
            "SELECT COUNT(*) FROM datasets d JOIN screened_out s USING (record_id)"
        ).fetchone()[0]
        assert overlap == 0

    def test_manual_records_are_never_touched(self, conn):
        """Manual rows are in neither incoming set and must survive reconciliation."""
        upsert_records(conn, "datasets", [rec("dbGaP:phs001234", curation_status="manual")])
        reconcile_partition(conn, accepted_ids={"GEO:GSE1"}, screened_ids={"GEO:GSE2"})
        assert conn.execute(
            "SELECT COUNT(*) FROM datasets WHERE record_id='dbGaP:phs001234'"
        ).fetchone()[0] == 1


class TestCuration:
    def test_rejection_removes_the_record_from_the_curated_view(self, conn, tmp_path):
        upsert_records(conn, "datasets", [rec()])
        csv = tmp_path / "manual_curation.csv"
        csv.write_text("record_id,curation_status,curator,curation_notes\n"
                       "GEO:GSE1,rejected,tester,not actually single-cell\n", encoding="utf-8")
        assert apply_manual_curation(conn, csv) == 1
        assert conn.execute("SELECT COUNT(*) FROM v_datasets_curated").fetchone()[0] == 0
        # The row itself survives, so the decision stays inspectable.
        assert conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0] == 1

    def test_field_override_reaches_the_export_view(self, conn, tmp_path):
        upsert_records(conn, "datasets", [rec(sc_technology="")])
        csv = tmp_path / "manual_curation.csv"
        csv.write_text("record_id,curation_status,sc_technology\n"
                       "GEO:GSE1,corrected,Smart-seq2\n", encoding="utf-8")
        apply_manual_curation(conn, csv)
        row = conn.execute("SELECT sc_technology, curation_status FROM v_datasets_curated").fetchone()
        assert row["sc_technology"] == "Smart-seq2"
        assert row["curation_status"] == "corrected"

    def test_manually_added_record_is_inserted_as_a_stub(self, conn, tmp_path):
        """dbGaP has no public search API, so its records arrive this way."""
        csv = tmp_path / "manual_curation.csv"
        csv.write_text(
            "record_id,repository,accession,title,disease,curation_status,access_type\n"
            "dbGaP:phs001234,dbGaP,phs001234,HS cohort WGS + scRNA-seq,"
            "hidradenitis_suppurativa,manual,controlled\n", encoding="utf-8")
        apply_manual_curation(conn, csv)
        row = conn.execute("SELECT * FROM datasets WHERE record_id='dbGaP:phs001234'").fetchone()
        assert row["repository"] == "dbGaP"
        assert row["access_type"] == "controlled"

    def test_comment_and_blank_rows_are_skipped(self, conn, tmp_path):
        csv = tmp_path / "manual_curation.csv"
        csv.write_text("record_id,curation_status\n#GEO:GSE9,confirmed\n,\n", encoding="utf-8")
        assert apply_manual_curation(conn, csv) == 0

    def test_missing_file_is_not_an_error(self, conn, tmp_path):
        assert apply_manual_curation(conn, tmp_path / "absent.csv") == 0
