"""Classification rule tests.

These run against the *shipped* ``config/filters.yaml``, not fixtures, so editing a
rule that breaks a known case fails the suite. Every case marked "regression" is a
bug that reached the database during development.
"""

from __future__ import annotations

import pytest

from psohs.normalize import (
    ANIMAL,
    classify_disease,
    classify_single_cell,
    detect_species,
    detect_tissue,
    finalize,
    join,
)
from psohs.schema import DatasetRecord


# --------------------------------------------------------------------------
# Disease
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("scRNA-seq of psoriasis lesional skin", "psoriasis"),
        ("Single cell profiling of hidradenitis suppurativa", "hidradenitis_suppurativa"),
        ("acne inversa tunnel biopsies", "hidradenitis_suppurativa"),
        ("psoriatic arthritis synovial fluid", "psoriasis"),  # 'psoriatic' is a psoriasis hit
        ("imiquimod-induced psoriasiform dermatitis in mice", "psoriasis"),
        ("CARD14 gain-of-function mouse epidermis", "psoriasis_model"),
        ("scRNA-seq of atopic dermatitis skin", ""),
        ("", ""),
    ],
)
def test_disease_labels(text, expected):
    assert classify_disease(text, text)[0] == expected


def test_comparative_study_keeps_both_diseases_in_fixed_order():
    """The combined label is a documented enum value, so its order must be stable."""
    label, _terms, _demote = classify_disease(
        "Comparative single-cell atlas of psoriasis and hidradenitis suppurativa skin",
        "Comparative atlas of psoriasis and hidradenitis suppurativa",
    )
    assert label == "psoriasis+hidradenitis_suppurativa"


def test_matched_terms_are_whole_matches_not_capture_groups():
    """Regression: `psoria(sis|tic)` made findall return 'sis' instead of 'psoriasis'.

    Every disease pattern group must be non-capturing.
    """
    _label, terms, _demote = classify_disease("psoriasis and psoriatic lesions", "")
    assert "psoriasis" in terms
    assert not any(t in ("sis", "tic", "siform") for t in terms), terms


class TestComparativeAside:
    """The demote rules must be disease-agnostic.

    Regression: every rule hardcoded the word "psoriasis", so an HS aside never
    demoted. GSE141814 (a mouse wound-healing study whose abstract says "In the human
    skin condition Hidradenitis suppurativa, phagocytosis of SFRP4 ...") was accepted
    as an HS single-cell dataset.
    """

    def test_hs_aside_demotes(self):
        _l, _t, demote = classify_disease(
            "In the human skin condition Hidradenitis suppurativa, phagocytosis of "
            "SFRP4 by macrophages correlated with fibrotic wound repair.",
            "Single cell RNA-seq of dermis from large skin wounds",
        )
        assert demote is True

    def test_psoriasis_aside_demotes(self):
        _l, _t, demote = classify_disease(
            "We compared with other inflammatory skin diseases such as psoriasis.",
            "Single-cell atlas of atopic dermatitis",
        )
        assert demote is True

    def test_definitional_opener_does_not_demote(self):
        """Nearly every genuine psoriasis abstract opens this way."""
        _l, _t, demote = classify_disease(
            "Psoriasis is a chronic inflammatory skin disease. We performed scRNA-seq.",
            "scRNA-seq atlas of psoriasis lesional skin",
        )
        assert demote is False

    def test_disease_in_title_never_demotes(self):
        """A title hit means the study is about the disease, whatever the abstract says."""
        _l, _t, demote = classify_disease(
            "Diseases such as psoriasis were compared with other skin disorders.",
            "Single-cell atlas of psoriasis",
        )
        assert demote is False


# --------------------------------------------------------------------------
# Single-cell assay
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,tier,modality_fragment",
    [
        ("scRNA-seq of lesional skin", "high", "scRNA-seq"),
        ("single nucleus RNA sequencing", "high", "snRNA-seq"),
        ("snATAC-seq of epidermis", "high", "snATAC-seq"),
        ("10x Multiome joint RNA and ATAC", "high", "multiome"),
        ("CITE-seq with TotalSeq antibodies", "high", "CITE-seq"),
        ("imaging mass cytometry of skin", "high", "proteomics"),
        ("Xenium in situ profiling", "high", "single-cell resolved"),
        ("single cell analysis of keratinocytes", "medium", "unspecified"),
        ("Visium spatial transcriptomics", "spatial", "spot/region-resolved"),
        ("bulk RNA-seq of 30 biopsies", "none", ""),
    ],
)
def test_single_cell_tiers(text, tier, modality_fragment):
    sc = classify_single_cell(text)
    assert sc["tier"] == tier
    if modality_fragment:
        assert any(modality_fragment in m for m in sc["modalities"]), sc["modalities"]


def test_spot_spatial_does_not_claim_single_cell_resolution():
    sc = classify_single_cell("Visium spatial transcriptomics of psoriasis plaques")
    assert sc["is_spatial"] == 1
    assert all("spatial" in m for m in sc["modalities"])


def test_atac_kit_label_does_not_bridge_unrelated_words():
    """Regression: `10x.{0,20}ATAC` matched across "Chromium 3' v3 and snATAC",
    mislabelling a 3' gene-expression study as a scATAC kit."""
    techs = classify_single_cell("Chromium 3' v3 and snATAC libraries")["technologies"]
    assert "10x Genomics Chromium scATAC" not in techs, techs


def test_named_chemistry_is_extracted():
    techs = classify_single_cell("10x Genomics Chromium 3' v3 libraries")["technologies"]
    assert "10x Genomics Chromium 3' v3" in techs


# --------------------------------------------------------------------------
# Species and tissue
# --------------------------------------------------------------------------
def test_species_detection_is_not_a_filter():
    """Animal data is in scope by design; the flag only records it."""
    assert "Mus musculus" in detect_species("imiquimod-treated mice")
    assert ANIMAL & {"Mus musculus"}


def test_tissue_distinguishes_lesional_from_non_lesional():
    assert "non-lesional skin" in detect_tissue("paired lesional and non-lesional skin")


def test_hs_tunnel_tissue():
    assert "HS tunnel/sinus tract" in detect_tissue("sinus tract biopsies from HS patients")


def test_multi_species_order_is_canonical():
    """Regression: connectors report species in submission order, so the same pair
    arrived as both "Homo sapiens; Mus musculus" and the reverse — two distinct strings
    that split every GROUP BY on species."""
    a, _ = finalize(_rec(title="scRNA-seq of psoriasis skin",
                         species="Mus musculus; Homo sapiens"), "scRNA-seq of psoriasis skin")
    b, _ = finalize(_rec(title="scRNA-seq of psoriasis skin",
                         species="Homo sapiens; Mus musculus"), "scRNA-seq of psoriasis skin")
    assert a.species == b.species == "Homo sapiens; Mus musculus"
    assert a.is_animal_model == 1


# --------------------------------------------------------------------------
# Acceptance
# --------------------------------------------------------------------------
def _rec(**kw) -> DatasetRecord:
    base = {"record_id": "T:1", "repository": "GEO", "accession": "GSE1"}
    return DatasetRecord(**(base | kw))


def test_accepts_high_tier_disease_relevant():
    rec, ok = finalize(
        _rec(title="scRNA-seq of psoriasis lesional skin",
             summary="10x Genomics Chromium 3' v3 on 12 biopsies", n_samples="12"),
        "scRNA-seq of psoriasis lesional skin. 10x Genomics Chromium 3' v3, 12 biopsies.",
    )
    assert ok
    assert rec.is_single_cell == 1
    assert rec.sc_tier == "high"
    assert rec.screened_out_reason == ""


@pytest.mark.parametrize(
    "title,text,reason",
    [
        ("Bulk RNA-seq of psoriasis skin", "bulk RNA-seq of psoriasis skin",
         "no_single_cell_evidence"),
        ("scRNA-seq of atopic dermatitis", "scRNA-seq of atopic dermatitis skin",
         "no_disease_match"),
        ("Visium of psoriasis plaques", "Visium spatial transcriptomics of psoriasis",
         "spatial_not_single_cell"),
    ],
)
def test_screen_out_reasons_are_recorded(title, text, reason):
    """No exclusion may be silent — every rejection carries an auditable reason."""
    rec, ok = finalize(_rec(title=title, summary=text), text)
    assert not ok
    assert rec.screened_out_reason == reason


def test_medium_tier_is_flagged_for_review():
    rec, ok = finalize(
        _rec(title="Single cell study of psoriasis", summary="single cell analysis"),
        "Single cell study of psoriasis. single cell analysis of keratinocytes.",
    )
    assert ok and rec.sc_tier == "medium" and rec.review_required == 1


def test_publication_artefact_title_is_flagged_but_kept():
    """Figshare supplements often *are* the processed matrix, so flag rather than drop."""
    rec, ok = finalize(
        _rec(repository="Figshare", title="Data Sheet 1_scRNA-seq of psoriasis skin",
             summary="single-cell RNA sequencing of psoriasis lesional skin"),
        "Data Sheet 1_scRNA-seq of psoriasis skin. single-cell RNA sequencing.",
    )
    assert ok
    assert rec.review_required == 1
    assert "artefact" in rec.notes


def test_accession_listing_title_is_flagged():
    rec, ok = finalize(
        _rec(repository="Figshare", title="Details of GEO datasets used in the study.",
             summary="scRNA-seq psoriasis"),
        "Details of GEO datasets used in the study. single-cell RNA sequencing psoriasis",
    )
    assert ok and rec.review_required == 1


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def test_join_dedupes_case_insensitively_and_preserves_order():
    assert join(["scRNA-seq", "ScRNA-Seq", "CITE-seq", None, ""]) == "scRNA-seq; CITE-seq"
