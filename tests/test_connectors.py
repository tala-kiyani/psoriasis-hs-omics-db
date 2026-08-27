"""Connector-level tests.

These exercise record construction and cross-reference bookkeeping only. Nothing here
touches the network: connectors that need an API are covered by the shipped HTTP cache
and by the end-to-end run, not by unit tests that would silently pass offline.
"""

from __future__ import annotations

from psohs.cli import _dedupe_records
from psohs.connectors.ncbi import PHS_RX, DbGapConnector, _phs_version
from psohs.schema import DatasetRecord


def test_phs_regex_accepts_bare_and_versioned_accessions():
    found = PHS_RX.findall("see phs001539 and phs002766.v1.p1 for details")
    assert found == ["phs001539", "phs002766.v1.p1"]


def test_phs_version_orders_bare_below_versioned():
    assert _phs_version("phs001539") < _phs_version("phs001539.v1.p1")
    assert _phs_version("phs001539.v1.p1") < _phs_version("phs001539.v4.p1")
    assert _phs_version("phs001539.v1.p1") < _phs_version("phs001539.v1.p2")


class TestDbGapDerivation:
    """dbGaP has no search API, so records are derived from cross-references.

    Regression: candidates were keyed on the *versioned* accession while ``record_id``
    used the version-stripped base, so HCA's three citations of phs001539
    ("phs001539", "phs001539.v1.p1", "phs001539.v4.p1", from three different projects)
    produced three records all claiming ``dbGaP:phs001539``. ``load`` upserts on
    ``record_id``, so two referrers vanished without a word.
    """

    LINKS = [
        ("HCA:aaa", "dbGaP", "phs001539.v4.p1", "hca_project_accession"),
        ("HCA:bbb", "dbGaP", "phs001539", "hca_project_accession"),
        ("HCA:ccc", "dbGaP", "phs001539.v1.p1", "hca_project_accession"),
        ("BioProject:PRJNA1", "dbGaP", "phs000019.v1.p1", "phs_in_bioproject"),
    ]

    def harvest(self, links=None, records=None):
        conn = DbGapConnector(None, {}, "run_test",
                              upstream_links=links or [], upstream_records=records or [])
        return conn.harvest().records

    def test_one_record_per_study_not_per_version(self):
        recs = self.harvest(self.LINKS)
        assert sorted(r.record_id for r in recs) == ["dbGaP:phs000019", "dbGaP:phs001539"]

    def test_record_ids_are_unique(self):
        recs = self.harvest(self.LINKS)
        assert len({r.record_id for r in recs}) == len(recs)

    def test_every_referrer_survives_the_merge(self):
        rec = next(r for r in self.harvest(self.LINKS) if r.accession.startswith("phs001539"))
        for parent in ("HCA:aaa", "HCA:bbb", "HCA:ccc"):
            assert parent in rec.summary, rec.summary

    def test_most_specific_version_becomes_the_accession(self):
        rec = next(r for r in self.harvest(self.LINKS) if r.record_id == "dbGaP:phs001539")
        assert rec.accession == "phs001539.v4.p1"
        assert "phs001539.v4.p1" in rec.data_url
        # The other spellings stay recorded rather than being thrown away.
        assert "phs001539.v1.p1" in rec.secondary_accessions
        assert "cited as" in rec.notes

    def test_namespace_casing_does_not_hide_cross_references(self):
        """HCA's Azul namespace is lowercase "dbgap"; an exact-match filter missed it."""
        assert self.harvest([("HCA:x", "dbgap", "phs009999.v1.p1", "hca_project_accession")])

    def test_records_are_marked_controlled_and_flagged(self):
        for rec in self.harvest(self.LINKS):
            assert rec.access_type == "controlled"
            assert rec.review_required == 1

    def test_phs_in_free_text_of_upstream_records_is_picked_up(self):
        recs = self.harvest(records=[DatasetRecord(
            record_id="GEO:GSE1", repository="GEO", accession="GSE1",
            summary="Raw reads are in dbGaP under phs001234.v2.p1.",
        )])
        assert [r.record_id for r in recs] == ["dbGaP:phs001234"]

    def test_no_cross_references_yields_no_records(self):
        assert self.harvest() == []


class TestHarvestDedupe:
    """``load`` upserts on record_id, so duplicates must be caught before that."""

    def rec(self, rid, title=""):
        return DatasetRecord(record_id=rid, repository="GEO", accession="GSE1", title=title)

    def test_duplicates_are_collapsed(self):
        out = _dedupe_records([self.rec("GEO:GSE1"), self.rec("GEO:GSE1"), self.rec("GEO:GSE2")])
        assert sorted(r.record_id for r in out) == ["GEO:GSE1", "GEO:GSE2"]

    def test_first_occurrence_wins(self):
        out = _dedupe_records([self.rec("GEO:GSE1", "first"), self.rec("GEO:GSE1", "second")])
        assert out[0].title == "first"

    def test_duplicate_is_logged_as_an_error(self, caplog):
        """A duplicate record_id is a connector bug; it must not pass quietly."""
        with caplog.at_level("ERROR", logger="psohs"):
            _dedupe_records([self.rec("GEO:GSE1"), self.rec("GEO:GSE1")])
        assert any("duplicate record_id" in r.getMessage() for r in caplog.records)

    def test_unique_input_is_returned_unchanged(self):
        recs = [self.rec(f"GEO:GSE{i}") for i in range(5)]
        assert _dedupe_records(recs) == recs
