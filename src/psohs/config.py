"""Paths and configuration loading.

Every tunable lives in ``config/*.yaml``; this module only resolves and loads it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
INTERIM_DIR = DATA_DIR / "interim"
PROCESSED_DIR = DATA_DIR / "processed"
MANUAL_DIR = ROOT / "manual"
CACHE_DIR = RAW_DIR / "_cache"

DB_PATH = PROCESSED_DIR / "psohs_omics.sqlite"
RECORDS_JSONL = INTERIM_DIR / "records.jsonl"
MANUAL_CURATION_CSV = MANUAL_DIR / "manual_curation.csv"

# NCBI allows 3 requests/second anonymously, 10/second with an API key.
NCBI_EMAIL = os.environ.get("NCBI_EMAIL", "")
NCBI_API_KEY = os.environ.get("NCBI_API_KEY", "")
NCBI_TOOL = "psohs-omics-db"


def ensure_dirs() -> None:
    for d in (RAW_DIR, INTERIM_DIR, PROCESSED_DIR, MANUAL_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


@cache
def load_yaml(name: str) -> dict:
    path = CONFIG_DIR / name
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@dataclass(frozen=True)
class Settings:
    queries: dict
    filters: dict

    @property
    def repositories(self) -> dict:
        return self.queries["repositories"]

    def repo(self, key: str) -> dict:
        return self.repositories.get(key, {})

    def repo_enabled(self, key: str) -> bool:
        return bool(self.repo(key).get("enabled", False))


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings(queries=load_yaml("queries.yaml"), filters=load_yaml("filters.yaml"))
