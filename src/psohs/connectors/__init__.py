"""Connector registry."""

from __future__ import annotations

from .controlled import EgaConnector, ImmPortConnector
from .ebi import BioStudiesConnector, SceaConnector
from .generic import FigshareConnector, SynapseConnector, ZenodoConnector
from .ncbi import BioProjectConnector, DbGapConnector, GeoConnector, SraConnector
from .scp_hca import HcaConnector, ScpConnector

# Order matters: dbGaP consumes cross-references produced by the NCBI connectors,
# so it must run last.
REGISTRY = {
    "geo": GeoConnector,
    "sra": SraConnector,
    "bioproject": BioProjectConnector,
    "biostudies": BioStudiesConnector,
    "scea": SceaConnector,
    "scp": ScpConnector,
    "hca": HcaConnector,
    "zenodo": ZenodoConnector,
    "figshare": FigshareConnector,
    "synapse": SynapseConnector,
    "ega": EgaConnector,
    "immport": ImmPortConnector,
    "dbgap": DbGapConnector,
}

DERIVED = {"dbgap"}

__all__ = ["REGISTRY", "DERIVED"]
