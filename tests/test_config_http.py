"""Configuration and HTTP-client tests.

The config tests assert properties of the *shipped* YAML, because a typo there is a
silent coverage loss: a query that no longer runs produces no error, just fewer rows.
"""

from __future__ import annotations

import re

import pytest

from psohs.config import load_yaml, settings
from psohs.connectors import DERIVED, REGISTRY
from psohs.http import RATE_LIMITS, RETRY_STATUS, HttpClient


# --------------------------------------------------------------------------
# Shipped configuration
# --------------------------------------------------------------------------
def test_every_registered_connector_has_a_config_block():
    cfg = settings()
    for key in REGISTRY:
        assert cfg.repo(key), f"{key} missing from config/queries.yaml"


def test_every_config_block_has_a_connector():
    for key in settings().repositories:
        assert key in REGISTRY, f"{key} configured but has no connector"


def test_all_ten_requested_repositories_are_covered():
    """The brief named ten repositories; none may be silently dropped."""
    keys = set(REGISTRY)
    for required in ("geo", "sra", "biostudies", "scp", "zenodo", "figshare",
                     "synapse", "dbgap", "ega", "immport", "scea", "hca"):
        assert required in keys, required


def test_dbgap_is_marked_derived_so_it_runs_last():
    """dbGaP discovery consumes the other connectors' cross-references."""
    assert "dbgap" in DERIVED


def test_every_regex_in_filters_compiles():
    f = load_yaml("filters.yaml")
    pats = list(f["disease_patterns"].values()) + f["disease_context_demote"] + \
        f.get("supplementary_artefact_patterns", []) + \
        [e["pattern"] for k in ("single_cell_patterns", "technology_patterns",
                                "bulk_modality_patterns", "tissue_patterns",
                                "species_patterns") for e in f[k]]
    for p in pats:
        re.compile(p.replace("{DISEASE}", "psoriasis"), re.I)


def test_disease_patterns_use_only_non_capturing_groups():
    """Regression: a capturing group makes `re.findall` return fragments ('sis')
    instead of whole matches, corrupting `disease_terms_matched`."""
    for name, pat in load_yaml("filters.yaml")["disease_patterns"].items():
        # Strip escaped parens, then every remaining "(" must open "(?:" or "(?!".
        stripped = pat.replace(r"\(", "").replace(r"\)", "")
        for i, ch in enumerate(stripped):
            if ch == "(":
                assert stripped[i:i + 3] in ("(?:", "(?!", "(?="), f"{name}: {pat}"


def test_single_cell_tiers_are_known_values():
    for e in load_yaml("filters.yaml")["single_cell_patterns"]:
        assert e["tier"] in ("high", "medium", "spatial")


def test_species_is_never_used_as_an_acceptance_criterion():
    """The brief says human and animal data are both in scope."""
    acc = load_yaml("filters.yaml")["acceptance"]
    assert not any("species" in k for k in acc), acc


def test_page_sizes_respect_documented_api_ceilings():
    """Both were HTTP 400s discovered the hard way; keep them pinned."""
    repos = settings().repositories
    assert int(repos["hca"]["page_size"]) <= 75, "Azul rejects size > 75"
    assert int(repos["zenodo"]["page_size"]) <= 25, "Zenodo caps unauthenticated pages at 25"


def test_biostudies_queries_quote_their_phrases():
    """Unquoted terms are OR-ed by BioStudies: 'psoriasis single cell' returns ~47,900."""
    for q in settings().repositories["biostudies"]["queries"]:
        assert '"' in q["term"], q


def test_biostudies_queries_declare_collection_and_cap():
    for q in settings().repositories["biostudies"]["queries"]:
        assert q.get("collection") in ("arrayexpress", "all"), q
        assert int(q.get("max_records", 0)) > 0, q


def test_geo_queries_are_restricted_to_series():
    for q in settings().repositories["geo"]["queries"]:
        assert "gse" in q["term"].lower(), q


def test_animal_model_vocabulary_is_present():
    """Mouse studies often say 'imiquimod' and never 'psoriasis'."""
    terms = " ".join(load_yaml("queries.yaml")["vocabulary"]["disease_models"]["terms"]).lower()
    assert "imiquimod" in terms


# --------------------------------------------------------------------------
# HTTP client
# --------------------------------------------------------------------------
def test_ncbi_rate_limit_respects_the_anonymous_three_per_second_cap():
    assert RATE_LIMITS["eutils.ncbi.nlm.nih.gov"] >= 1 / 3


def test_deterministic_client_errors_are_not_retried():
    """Retrying a 400 four times with backoff wastes ~15 s and never succeeds."""
    assert 400 not in RETRY_STATUS
    assert 404 not in RETRY_STATUS


def test_throttle_codes_are_retried():
    assert {429, 500, 502, 503, 504} <= RETRY_STATUS


def test_figshare_403_is_treated_as_a_throttle():
    """Figshare answers 403 (not 429) under load and clears after a cooldown."""
    assert 403 in RETRY_STATUS


def test_cache_key_is_stable_and_request_specific():
    k = HttpClient._cache_key
    assert k("GET", "u", {"a": 1}, None) == k("GET", "u", {"a": 1}, None)
    assert k("GET", "u", {"a": 1}, None) != k("GET", "u", {"a": 2}, None)
    assert k("GET", "u", None, None) != k("POST", "u", None, None)


def test_client_sends_an_explicit_accept_header():
    """Regression: Single Cell Portal answers HTTP 406 without one."""
    assert "application/json" in HttpClient(use_cache=False).session.headers["Accept"]


@pytest.mark.parametrize("host", list(RATE_LIMITS))
def test_no_host_is_unthrottled(host):
    assert RATE_LIMITS[host] > 0
