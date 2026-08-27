"""Classification: disease relevance, single-cell detection, normalization, scoring.

All pattern sets come from ``config/filters.yaml`` so the rules are reviewable and
versioned independently of the code.
"""

from __future__ import annotations

import re
from functools import lru_cache

from .config import settings
from .schema import DatasetRecord


@lru_cache(maxsize=1)
def _rules() -> dict:
    f = settings().filters
    disease = {k: re.compile(v, re.I) for k, v in f["disease_patterns"].items()}
    # `{DISEASE}` in a demote pattern expands to an alternation over the real disease
    # names, so every comparative-aside rule applies to psoriasis and HS alike.
    # `psoriasis_model` is excluded: "imiquimod"/"CARD14" are not disease *names* and
    # would not appear in a phrase like "such as ...".
    disease_alt = "(?:" + "|".join(
        v for k, v in f["disease_patterns"].items() if k != "psoriasis_model"
    ) + ")"
    return {
        "disease": disease,
        "demote": [
            re.compile(p.replace("{DISEASE}", disease_alt), re.I)
            for p in f["disease_context_demote"]
        ],
        "sc": [
            {**e, "rx": re.compile(e["pattern"], re.I)} for e in f["single_cell_patterns"]
        ],
        "tech": [{**e, "rx": re.compile(e["pattern"], re.I)} for e in f["technology_patterns"]],
        "bulk": [{**e, "rx": re.compile(e["pattern"], re.I)} for e in f["bulk_modality_patterns"]],
        "tissue": [{**e, "rx": re.compile(e["pattern"], re.I)} for e in f["tissue_patterns"]],
        "species": [{**e, "rx": re.compile(e["pattern"], re.I)} for e in f["species_patterns"]],
        "artefact": [
            re.compile(p, re.I) for p in f.get("supplementary_artefact_patterns", [])
        ],
        "acceptance": f["acceptance"],
        "weights": f["confidence_weights"],
    }


def join(values, sep: str = "; ") -> str:
    """De-duplicate while preserving order, then join. Used for all list-ish columns."""
    seen, out = set(), []
    for v in values:
        if v is None:
            continue
        s = str(v).strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return sep.join(out)


# --------------------------------------------------------------------------
# Disease
# --------------------------------------------------------------------------
def classify_disease(text: str, title: str = "") -> tuple[str, list[str], bool]:
    """Return (canonical_disease, matched_terms, demote_flag).

    ``canonical_disease`` is "" when the record is not disease-relevant. When both
    psoriasis and HS match, the label becomes ``psoriasis+hidradenitis_suppurativa``
    so comparative studies stay findable from either side.
    """
    r = _rules()
    hits, matched = [], []
    for label, rx in r["disease"].items():
        found = rx.findall(text or "")
        if found:
            hits.append(label)
            matched.extend({m if isinstance(m, str) else m[0] for m in found if m})

    if not hits:
        return "", [], False

    # A record matching only `psoriasis_model` is still psoriasis-relevant, but a
    # bare CARD14/imiquimod hit with no psoriasis wording is weak evidence.
    primary = [h for h in hits if h in ("psoriasis", "hidradenitis_suppurativa")]
    if primary:
        # Fixed order, not `sorted()`: the combined label is a documented enum value
        # (docs/SCHEMA.md) and downstream `LIKE` filters depend on it being stable.
        disease = "+".join(
            d for d in ("psoriasis", "hidradenitis_suppurativa") if d in primary
        )
    elif "psoriatic_arthritis" in hits:
        disease = "psoriatic_arthritis"
    else:
        disease = "psoriasis_model"

    # Demote when the disease word appears only in a comparative aside and never
    # in the title (typical of atopic-dermatitis papers that name psoriasis once).
    title_hit = any(rx.search(title or "") for rx in r["disease"].values())
    demote = (not title_hit) and any(rx.search(text or "") for rx in r["demote"])
    return disease, sorted(set(matched))[:10], demote


# --------------------------------------------------------------------------
# Assay
# --------------------------------------------------------------------------
_TIER_ORDER = {"none": 0, "spatial": 1, "medium": 2, "high": 3}


def classify_single_cell(text: str) -> dict:
    """Detect single-cell modality/technology. Highest tier wins."""
    r = _rules()
    modalities, techs, tier, evidence = [], [], "none", []

    for entry in r["sc"]:
        m = entry["rx"].search(text or "")
        if not m:
            continue
        modalities.append(entry["modality"])
        if entry.get("technology"):
            techs.append(entry["technology"])
        if _TIER_ORDER[entry["tier"]] > _TIER_ORDER[tier]:
            tier = entry["tier"]
        evidence.append(f"sc:{entry['tier']}:{m.group(0)[:40]}")

    for entry in r["tech"]:
        m = entry["rx"].search(text or "")
        if m:
            techs.append(entry["label"])
            evidence.append(f"tech:{m.group(0)[:30]}")

    bulk = []
    for entry in r["bulk"]:
        if entry["rx"].search(text or ""):
            bulk.append(entry["label"])

    is_spatial = any("spatial" in m for m in modalities)
    # A spot-based-only record must not claim single-cell resolution.
    if tier == "spatial":
        modalities = [m for m in modalities if "spatial" in m]

    return {
        "tier": tier,
        "modalities": modalities,
        "technologies": techs,
        "bulk": bulk,
        "is_spatial": int(is_spatial),
        "evidence": evidence,
    }


def detect_tissue(text: str) -> list[str]:
    return [e["label"] for e in _rules()["tissue"] if e["rx"].search(text or "")]


def detect_species(text: str) -> list[str]:
    return [e["label"] for e in _rules()["species"] if e["rx"].search(text or "")]


ANIMAL = {"Mus musculus", "Rattus norvegicus", "Macaca spp.", "Sus scrofa",
          "Canis lupus familiaris", "Danio rerio"}


# --------------------------------------------------------------------------
# Scoring and acceptance
# --------------------------------------------------------------------------
def score(rec: DatasetRecord, demote: bool, sc: dict) -> float:
    w = _rules()["weights"]
    s = 0.0
    dis_rx = _rules()["disease"]
    if any(rx.search(rec.title or "") for rx in dis_rx.values()):
        s += w["disease_in_title"]
    if any(rx.search(rec.summary or "") for rx in dis_rx.values()):
        s += w["disease_in_summary"]
    if sc["tier"] == "high":
        s += w["sc_tier_high"]
    elif sc["tier"] == "medium":
        s += w["sc_tier_medium"]
    if rec.sc_technology and "unspecified" not in rec.sc_technology:
        s += w["named_technology"]
    if rec.n_samples:
        s += w["sample_count_known"]
    if rec.publication_pmid or rec.publication_doi:
        s += w["publication_linked"]
    if demote:
        s += w["demote_context_only"]
    return round(max(0.0, min(1.0, s)), 3)


def finalize(rec: DatasetRecord, searchable_text: str) -> tuple[DatasetRecord, bool]:
    """Classify and score a partially-filled record.

    Returns ``(record, accepted)``. Rejected records keep a
    ``screened_out_reason`` so the exclusion is inspectable in the database.
    """
    acc = _rules()["acceptance"]
    text = searchable_text or ""

    disease, terms, demote = classify_disease(text, rec.title)
    rec.disease = disease
    rec.disease_terms_matched = join(terms)

    sc = classify_single_cell(text)
    rec.sc_tier = sc["tier"]
    rec.is_single_cell = int(sc["tier"] in ("high", "medium"))
    rec.is_spatial = sc["is_spatial"]
    rec.data_modality = join(sc["modalities"]) or rec.data_modality
    rec.other_modalities = join(sc["bulk"])
    if sc["technologies"]:
        rec.sc_technology = join(sc["technologies"] + ([rec.sc_technology] if rec.sc_technology else []))

    if not rec.species:
        rec.species = join(detect_species(text))
    # Species is an unordered set, but connectors report it in submission order, so the
    # same pair arrived as both "Homo sapiens; Mus musculus" and the reverse — two
    # distinct strings that split every GROUP BY on species in half. Canonicalise by
    # sorting. (Modality and technology lists are left in rule order, which is already
    # stable because it comes from the config file rather than from the payload.)
    rec.species = join(sorted(s.strip() for s in rec.species.split(";") if s.strip()))
    rec.is_animal_model = int(any(sp in ANIMAL for sp in rec.species.split("; ") if sp))
    if not rec.tissue:
        rec.tissue = join(detect_tissue(text))

    rec.evidence = join(sc["evidence"], " | ")
    rec.confidence = score(rec, demote, sc)

    # A title that names a journal artefact (figure panel, supplementary table, a
    # listing of someone else's accessions) is not evidence of a dataset. The record
    # is still kept — the file behind "Data Sheet 1_..." is often the real processed
    # matrix — but a curator must confirm data is actually present.
    artefact = any(rx.search(rec.title or "") for rx in _rules()["artefact"])

    rec.review_required = int(
        (sc["tier"] == "medium" and acc.get("flag_medium_for_review", True))
        or demote
        or artefact
        or rec.confidence < 0.6
    )

    # Acceptance decision, most specific reason first.
    if not disease:
        rec.screened_out_reason = "no_disease_match"
        return rec, False
    if sc["tier"] == "none":
        rec.screened_out_reason = "no_single_cell_evidence"
        return rec, False
    if sc["tier"] == "spatial" and not acc.get("include_spot_spatial", False):
        rec.screened_out_reason = "spatial_not_single_cell"
        return rec, False
    if sc["tier"] not in acc["include_tiers"]:
        rec.screened_out_reason = f"tier_excluded:{sc['tier']}"
        return rec, False
    if rec.confidence < acc.get("min_confidence", 0.0):
        rec.screened_out_reason = f"below_min_confidence:{rec.confidence}"
        return rec, False

    if demote:
        rec.notes = join([rec.notes, "disease mentioned only in comparative context"])
    if artefact:
        rec.notes = join([rec.notes, "title reads as a publication artefact "
                                     "(figure/table/supplement) - confirm it holds data"])
    return rec, True
