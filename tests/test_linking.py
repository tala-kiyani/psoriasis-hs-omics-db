"""Cross-repository grouping tests.

The property under test: one study mirrored across N repositories must produce one
group with exactly one primary, and independent studies must never merge.
"""

from __future__ import annotations

from psohs.linking import PRIMARY_RANK, _title_key, group_records
from psohs.schema import DatasetRecord


def rec(repo, acc, title="", summary="", notes="", conf=0.8) -> DatasetRecord:
    return DatasetRecord(
        record_id=f"{repo}:{acc}", repository=repo, accession=acc,
        title=title, summary=summary, notes=notes, confidence=conf,
    )


def primaries(records):
    return [r for r in records if r.is_group_primary]


def test_geo_and_arrayexpress_mirror_collapse():
    """E-GEOD-12345 is the ArrayExpress mirror of GSE12345."""
    recs = [rec("GEO", "GSE12345"), rec("ArrayExpress", "E-GEOD-12345")]
    assert group_records(recs) == 1
    assert len(primaries(recs)) == 1
    assert primaries(recs)[0].repository == "GEO"


def test_bioproject_and_sra_group_with_geo_via_cross_reference():
    recs = [
        rec("GEO", "GSE12345", notes="bioproject=PRJNA999888"),
        rec("BioProject", "PRJNA999888"),
        rec("SRA", "SRP123456", summary="linked to PRJNA999888"),
    ]
    assert group_records(recs) == 1
    assert primaries(recs)[0].repository == "GEO"


def test_primary_election_follows_repository_rank():
    recs = [rec("Zenodo", "111", summary="data for GSE12345"), rec("GEO", "GSE12345")]
    group_records(recs)
    assert primaries(recs)[0].repository == "GEO"
    assert PRIMARY_RANK.index("GEO") < PRIMARY_RANK.index("Zenodo")


def test_independent_studies_do_not_merge():
    recs = [rec("GEO", "GSE111111"), rec("GEO", "GSE222222")]
    assert group_records(recs) == 2


def test_mirrors_are_recorded_on_every_member():
    recs = [rec("GEO", "GSE12345"), rec("ArrayExpress", "E-GEOD-12345")]
    group_records(recs)
    assert all("mirrors:" in r.secondary_accessions for r in recs)


def test_extra_links_join_groups():
    """HCA supplies GEO cross-references out of band, via the links table."""
    recs = [rec("Human Cell Atlas", "abc-123"), rec("GEO", "GSE12345")]
    links = [("Human Cell Atlas:abc-123", "GEO", "GSE12345", "hca_accession")]
    assert group_records(recs, links) == 1


def test_every_record_gets_exactly_one_group_and_group_has_one_primary():
    recs = [rec("GEO", f"GSE{i:06d}") for i in range(1, 6)] + [
        rec("ArrayExpress", "E-GEOD-000001")
    ]
    n = group_records(recs)
    assert all(r.study_group for r in recs)
    assert len(primaries(recs)) == n


class TestSiblingDepositions:
    """Zenodo mints one record per file, so one study becomes many sibling records.

    Regression: eight Zenodo records titled "Single-cell transcriptome of skin
    biopsy-derived cells ... (P2)" .. "(N6)" were counted as eight studies.
    """

    TITLE = ("Single-cell transcriptome of skin biopsy-derived cells from healthy "
             "controls and psoriasis vulgaris patients")

    def test_parenthesised_subject_codes_collapse(self):
        recs = [rec("Zenodo", str(1000 + i), title=f"{self.TITLE} ({c})")
                for i, c in enumerate(["P2", "P3", "N1", "N6"])]
        assert group_records(recs) == 1

    def test_spelled_out_enumerators_collapse(self):
        recs = [rec("Zenodo", str(2000 + i), title=f"{self.TITLE} part {i}")
                for i in range(1, 4)]
        assert group_records(recs) == 1

    def test_accession_parenthetical_is_not_stripped(self):
        """"(GSE278330)" identifies the study — stripping it would over-merge."""
        a = rec("Zenodo", "1", title="Donor-aware secondary reanalysis (GSE278330)")
        b = rec("Zenodo", "2", title="Donor-aware secondary reanalysis (GSE111111)")
        # They group by the GSE accession token, not by title, and to different studies.
        assert group_records([a, b]) == 2

    def test_title_grouping_never_applies_across_repositories(self):
        """A study and an independent re-analysis often share a title."""
        recs = [rec("GEO", "GSE111111", title=self.TITLE),
                rec("Zenodo", "3000", title=self.TITLE)]
        assert group_records(recs) == 2

    def test_title_grouping_limited_to_general_purpose_repositories(self):
        assert _title_key(rec("Zenodo", "1", title=self.TITLE)) is not None
        assert _title_key(rec("GEO", "GSE1", title=self.TITLE)) is None
        # BioProject auto-generates titles like "Homo sapiens Transcriptome or Gene
        # expression"; grouping on those would merge unrelated projects wholesale.
        assert _title_key(
            rec("BioProject", "PRJNA1", title="Homo sapiens Transcriptome or Gene expression")
        ) is None

    def test_generic_short_titles_are_not_identifying(self):
        assert _title_key(rec("Figshare", "1", title="Table 1")) is None
        assert _title_key(rec("Figshare", "2", title="")) is None
