"""Unified dataset record and SQLite schema.

`DatasetRecord` is the single contract between connectors and the database: every
connector emits these fields and nothing else, which is what makes ten
heterogeneous repositories comparable in one table.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields


@dataclass
class DatasetRecord:
    # --- identity ---------------------------------------------------------
    record_id: str = ""                  # "<repository>:<accession>", primary key
    repository: str = ""                 # GEO, SRA, ArrayExpress, SCP, HCA, ...
    accession: str = ""                  # GSE162183, E-MTAB-1234, SCP781, syn123
    secondary_accessions: str = ""       # "; "-joined cross-references
    study_group: str = ""                # shared key for one study mirrored across repos
    is_group_primary: int = 0            # 1 for the preferred record of a study_group
    # --- descriptive ------------------------------------------------------
    title: str = ""
    summary: str = ""
    # --- disease ----------------------------------------------------------
    disease: str = ""                    # controlled: psoriasis | hidradenitis_suppurativa | ...
    disease_terms_matched: str = ""
    # --- biology ----------------------------------------------------------
    species: str = ""                    # "; "-joined scientific names
    is_animal_model: int = 0
    n_samples: str = ""                  # str: repositories report this inconsistently
    sample_info: str = ""                # conditions / groups / tissue detail
    tissue: str = ""
    cell_types: str = ""
    # --- assay ------------------------------------------------------------
    is_single_cell: int = 0
    sc_tier: str = ""                    # high | medium | spatial | none
    sc_technology: str = ""
    platform: str = ""                   # sequencer / instrument
    data_modality: str = ""              # "; "-joined normalized modalities
    other_modalities: str = ""           # bulk assays present in the same study
    is_spatial: int = 0
    # --- linkage ----------------------------------------------------------
    publication_pmid: str = ""
    publication_doi: str = ""
    publication_title: str = ""
    # --- access -----------------------------------------------------------
    access_type: str = "open"            # open | controlled | registered | unknown
    data_url: str = ""                   # landing page
    download_url: str = ""               # direct/bulk download entry point
    # --- housekeeping -----------------------------------------------------
    release_date: str = ""
    last_update_date: str = ""
    notes: str = ""
    confidence: float = 0.0
    review_required: int = 0
    curation_status: str = "auto"        # auto | confirmed | rejected | corrected
    source_query: str = ""               # which configured query surfaced it
    harvest_utc: str = ""
    raw_ref: str = ""                    # cache key / raw payload pointer
    screened_out_reason: str = ""
    evidence: str = ""                   # human-readable classification trace
    extra: dict = field(default_factory=dict, repr=False)  # not persisted flat

    def as_row(self) -> dict:
        d = asdict(self)
        d.pop("extra", None)
        return d

    @classmethod
    def columns(cls) -> list[str]:
        return [f.name for f in fields(cls) if f.name != "extra"]


# Columns that are TEXT in SQLite unless listed here.
_INT_COLS = {"is_animal_model", "is_single_cell", "is_spatial", "review_required",
             "is_group_primary"}
_REAL_COLS = {"confidence"}


def _col_type(name: str) -> str:
    if name in _INT_COLS:
        return "INTEGER"
    if name in _REAL_COLS:
        return "REAL"
    return "TEXT"


def _table_ddl(table: str) -> str:
    cols = ",\n  ".join(f"{c} {_col_type(c)}" for c in DatasetRecord.columns())
    return f"CREATE TABLE IF NOT EXISTS {table} (\n  {cols},\n  PRIMARY KEY (record_id)\n);"


SCHEMA_SQL = f"""
PRAGMA journal_mode = WAL;

-- Accepted datasets: disease-relevant AND single-cell.
{_table_ddl("datasets")}

-- Disease-relevant but rejected by the single-cell filter. Kept so that every
-- exclusion is auditable and so the corpus can be re-filtered without re-harvesting.
{_table_ddl("screened_out")}

-- One row per (repository, configured query) execution.
CREATE TABLE IF NOT EXISTS provenance (
  run_id            TEXT,
  repository        TEXT,
  query_name        TEXT,
  query_string      TEXT,
  endpoint          TEXT,
  n_hits            INTEGER,
  n_records         INTEGER,
  started_utc       TEXT,
  finished_utc      TEXT,
  tool_version      TEXT,
  git_commit        TEXT,
  config_sha256     TEXT,
  notes             TEXT
);

-- Cross-repository accession links (GEO <-> SRA <-> BioProject <-> ArrayExpress).
CREATE TABLE IF NOT EXISTS accession_links (
  record_id         TEXT,
  linked_repository TEXT,
  linked_accession  TEXT,
  relation          TEXT,
  PRIMARY KEY (record_id, linked_accession)
);

-- Manual curation overrides, applied on top of the automated result.
CREATE TABLE IF NOT EXISTS curation (
  record_id         TEXT PRIMARY KEY,
  curation_status   TEXT,
  curator           TEXT,
  curated_utc       TEXT,
  field_overrides   TEXT,   -- JSON object of column -> corrected value
  curation_notes    TEXT
);

CREATE INDEX IF NOT EXISTS idx_datasets_disease   ON datasets(disease);
CREATE INDEX IF NOT EXISTS idx_datasets_repo      ON datasets(repository);
CREATE INDEX IF NOT EXISTS idx_datasets_modality  ON datasets(data_modality);
CREATE INDEX IF NOT EXISTS idx_datasets_species   ON datasets(species);

-- Convenience view: curated values win over harvested values.
CREATE VIEW IF NOT EXISTS v_datasets_curated AS
SELECT d.*, c.curator, c.curation_notes AS curator_notes
FROM datasets d
LEFT JOIN curation c USING (record_id)
WHERE COALESCE(c.curation_status, 'auto') <> 'rejected';
"""
