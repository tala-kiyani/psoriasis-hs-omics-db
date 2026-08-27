# Reproducible workflow

This document is the method. It specifies how datasets are discovered, what is kept,
what metadata is extracted, how it is stored, how the stages fit together, and what
tooling is required — in that order.

The design goal is that **a run is fully described by two things: this repository at a
given git commit, and the two YAML files in `config/`.** Nothing that affects which
datasets end up in the database lives in Python. If you change a search term, a
classification rule, or an acceptance threshold, you change YAML and commit it, and the
`provenance` table records the config hash that produced each row.

Contents, matching the six required deliverables:

1. [Data discovery](#1-data-discovery)
2. [Filtering rules](#2-filtering-rules)
3. [Metadata extraction](#3-metadata-extraction)
4. [Database schema](#4-database-schema)
5. [Pipeline structure](#5-pipeline-structure)
6. [Tools and scripts](#6-tools-and-scripts)

---

## 1. Data discovery

### 1.1 Principle: query broadly, decide locally

Every repository is queried on **disease terms**, and single-cell status is decided
afterwards from the retrieved metadata — not by asking the remote API for single-cell
studies.

This is the single most important design decision here, and it is a deliberate trade of
volume for recall. Remote assay filters are unreliable in a specific, testable way: GEO's
`disease_x_singlecell` query returns 135 hits, while `disease_broad` returns 720 — and
after local classification, the broad query contributed **every** accepted GEO record and
the intersection query contributed **zero new ones**. That is not because the narrow query
is wrong; it is because the studies it finds are a strict subset. Studies whose abstract
says only "transcriptional profiling of 8 skin biopsies" and whose GSM sample titles say
`psoriasis1 10x scRNA-seq` are invisible to the narrow query and visible to the broad one.

The cost is that most of what is retrieved is discarded: **3,636 records harvested, 382
accepted.** That ratio is the method working, not failing. Every discard is written to
`screened_out` with a reason, so the ratio is auditable rather than a matter of trust.

Where a repository is too large for a bare disease term, the disease term is ANDed with
assay wording — but that decision is made per repository, recorded in `config/queries.yaml`
next to the query, and justified in [REPOSITORY_NOTES.md](REPOSITORY_NOTES.md). The
all-collections BioStudies endpoint is the clearest case: `"psoriasis"` alone returns
~8,800 submissions, mostly paper supplements.

### 1.2 The ten repositories, and how each is reached

| # | Repository | Discovery route | Coverage |
|---|---|---|---|
| 1 | GEO | Entrez `esearch`/`esummary` on `gds`, `"gse"[Entry Type]` | complete |
| 1a | SRA | Entrez on `sra`, rolled up to study | bounded by `retmax` |
| 1b | BioProject | Entrez on `bioproject` | bounded |
| 2 | ArrayExpress | BioStudies REST, `collection=arrayexpress` | bounded |
| 2a | BioStudies (all) | BioStudies REST, no collection | bounded |
| 3 | Single Cell Portal | `/api/v1/search`, 4 term queries | complete |
| 4 | Zenodo | `/api/records`, 2 queries × 20 pages | bounded |
| 4a | Figshare | `POST /v2/articles/search`, 2 queries | bounded |
| 5 | Synapse | `POST /repo/v1/search` | bounded |
| 6 | dbGaP | **derived** from cross-references + manual browse | partial |
| 6a | EGA | full catalogue scan, filtered locally | bounded |
| 7 | ImmPort | undocumented portal search index | bounded |
| 8 | Single Cell Expression Atlas | full catalogue JSON, filtered locally | complete |
| 9 | Human Cell Atlas | Azul facet query **+** full 532-project scan | complete |

Thirteen connectors for ten named repositories: SRA and BioProject are split out from
GEO because they are separate Entrez databases with different record grains, and
ArrayExpress is split from BioStudies because one REST endpoint serves two very different
corpora.

Three discovery patterns are used, in decreasing order of preference:

- **Remote free-text search** — where the API can be trusted (GEO, SRA, BioProject,
  BioStudies, SCP, Zenodo, Figshare, Synapse, ImmPort).
- **Full catalogue scan** — download everything, filter locally. Used where the
  catalogue is small enough (SCEA: 384 experiments; HCA: 532 projects) or where the
  remote search is *actively misleading*. EGA is the latter: its metadata API accepts
  `?query=psoriasis`, returns HTTP 200, and ignores the parameter entirely — so a naive
  query looks successful while returning bipolar-disorder studies. Verified 2026-08-26.
- **Derivation from cross-references** — only for dbGaP, which has no public search API
  at all. `phs\d{6}` accessions named by harvested GEO / SRA / BioProject / HCA records
  become candidate records, flagged `review_required`.

### 1.3 Where automated discovery is knowingly incomplete

Stating this precisely matters more than maximising the headline count.

- **dbGaP** — no search API. The derived route found 17 candidates and **none of them is
  a psoriasis or HS single-cell study**; all 17 were screened out. A dbGaP study that no
  public record cites by accession is invisible to this pipeline. The manual browse step
  is documented in [REPOSITORY_NOTES.md](REPOSITORY_NOTES.md#dbgap) and is **not
  optional**.
- **ImmPort** — 8 psoriasis studies found, all microarray/ELISA/flow. Zero single-cell.
  That is a genuine statement about ImmPort's holdings.
- **Truncation at caps** — both SRA queries hit their 3,000-record `retmax`, and
  `Figshare/psoriasis_sc` hit its 500-record page ceiling. The `provenance` table records
  `n_hits` alongside `n_records`, so truncation is visible as a mismatch rather than
  hidden. Raise `retmax` / `max_pages` in `config/queries.yaml` to extend coverage;
  do not assume the current numbers are exhaustive.
- **Facet vocabularies** — HCA's `sampleDisease` facet has no `hidradenitis` term at all,
  which is why the facet query is paired with a full catalogue scan rather than trusted
  alone.
- **Language and indexing** — everything here depends on the disease being named in
  English in indexed metadata.

### 1.4 Reproducibility of a run

Each query writes a `provenance` row: `run_id`, repository, query name, **the exact query
string sent**, endpoint, hit count, records kept, start/finish timestamps, tool version,
git commit, and a SHA-256 of the config files. Two runs of the same commit against the
same config are comparable; a run whose config hash differs is not, and says so.

All HTTP responses are cached on disk under `data/raw/_cache/`. A re-run with the cache
warm makes **zero** network requests, which is what makes the classification rules
practical to iterate on: change a rule, re-run `classify`, and the harvest is untouched.

The cache is too large to commit (28 MB), so the **harvest snapshot** is committed
instead: `data/interim/records.jsonl` (every harvested record, unclassified),
`links.json` (cross-references) and `provenance.json`. Together those let a bare clone run
`classify → load → curate → export → report` with no network access, which is the
difference between "the code is reproducible" and "the *result* is reproducible" — a
re-harvest a year from now will legitimately return different records, and there would
otherwise be no way to tell that apart from a regression.

---

## 2. Filtering rules

Three sequential gates, all defined in `config/filters.yaml`. **No record is discarded
silently at any gate** — anything that passes gate A and fails a later one is written to
`screened_out` with a machine-readable reason.

### Gate A — disease relevance

A record must match one of four disease pattern groups: `psoriasis`,
`hidradenitis_suppurativa`, `psoriatic_arthritis`, or `psoriasis_model`. The last group
exists because animal-model studies frequently never use the word "psoriasis" —
`imiquimod`, `IL36RN`, `CARD14`, `K14-VEGF`, `K5.Stat3C` are the study's only disease
signal.

A record matching both psoriasis and HS gets the combined label
`psoriasis+hidradenitis_suppurativa`, in that fixed order, so comparative studies are
findable from either side without being double-counted.

**Comparative asides are demoted, not accepted.** A mention like "compared with other
inflammatory skin diseases such as psoriasis" is a citation, not a subject. Matching one
of the `disease_context_demote` patterns costs −0.35 confidence, which usually pushes the
record below threshold.

Two hard-won details in those rules:

- They use a `{DISEASE}` placeholder, expanded at load time into an alternation over
  *every* disease pattern. An earlier version hardcoded the word "psoriasis", which
  silently exempted HS: GSE141814, a mouse wound-healing study whose abstract says "In
  the human skin condition Hidradenitis suppurativa, phagocytosis of SFRP4…", was
  accepted as an HS single-cell dataset.
- The definitional opener — "Psoriasis is a chronic inflammatory skin disease" — is
  **not** a demote pattern, because it begins the abstract of nearly every genuine
  psoriasis paper. A disease hit in the *title* never demotes.

Species is **not** a gate. Human and animal data are both in scope; `species` and
`is_animal_model` are recorded, never filtered. There is a test asserting no acceptance
criterion mentions species, so this cannot regress silently.

### Gate B — single-cell evidence, tiered

| Tier | Meaning | Accepted? |
|---|---|---|
| `high` | Unambiguous single-cell/nucleus resolution: `scRNA-seq`, `snATAC-seq`, multiome, CITE-seq, CyTOF/IMC, Xenium/MERFISH/CosMx | yes |
| `medium` | Bare "single cell" wording, no named chemistry | yes, flagged for review |
| `spatial` | Spot/region-resolved: Visium, GeoMx, Slide-seq, Stereo-seq | no — `spatial_not_single_cell` |
| `none` | No single-cell evidence | no — `no_single_cell_evidence` |

The `spatial` / `high` split is a real distinction, not pedantry: Visium spots contain
1–10 cells, so a Visium study is not a single-cell dataset, whereas Xenium and MERFISH
are imaging-based and genuinely single-cell resolved. Both are recorded (`is_spatial=1`)
either way, and a study doing Visium *and* scRNA-seq is accepted on the scRNA-seq
evidence. Set `acceptance.include_spot_spatial: true` to include spot-based spatial in
`datasets`; the 22 records currently in `screened_out` under
`spatial_not_single_cell` are exactly what that flag governs.

### Gate C — confidence threshold

Additive score, weights in `config/filters.yaml`, clamped to [0, 1]:

| Signal | Weight |
|---|---|
| Disease term in title | +0.30 |
| Disease term in summary | +0.15 |
| `high`-tier single-cell evidence | +0.40 |
| `medium`-tier single-cell evidence | +0.15 |
| Named chemistry (specific kit/version) | +0.15 |
| Sample count known | +0.05 |
| Publication linked | +0.05 |
| Disease only in comparative context | **−0.35** |

Below `min_confidence` (0.40) → `screened_out`, reason `below_min_confidence:<score>`
with the score inlined so the margin is visible. Below 0.60 → accepted with
`review_required = 1`.

**This is a triage ranking, not a probability.** Its only job is ordering a review queue:
sort ascending and the questionable records are on top.

### Anti-pattern gate: publication artefacts

Zenodo and Figshare host journal supplements next to real data, so titles like
`Data Sheet 1_Single-Cell RNA Sequencing Reveals…` and `Details of GEO datasets used in
the study` are common. These are **flagged, not dropped** — the file behind such a title
is frequently the actual processed matrix. Matched against the title only, never the
summary.

### Auditing the rules

`evidence` on every row names the pattern that fired and the substring it matched. Read
it before editing a rule. `disease_terms_matched` does the same for gate A.

```sql
-- What did the spatial rule exclude, and was it right?
SELECT accession, title FROM screened_out
WHERE screened_out_reason = 'spatial_not_single_cell';

-- Records that only just cleared the bar
SELECT record_id, confidence, evidence, title FROM datasets
WHERE confidence < 0.55 ORDER BY confidence;
```

---

## 3. Metadata extraction

### 3.1 Target fields

Every record carries the twelve fields required for a database entry, plus the
provenance and audit columns needed to defend them:

| Required field | Column(s) |
|---|---|
| Repository name | `repository` |
| Accession ID | `accession`, `secondary_accessions` |
| Title | `title` |
| Disease | `disease`, `disease_terms_matched` |
| Species | `species`, `is_animal_model` |
| Sample information | `n_samples`, `sample_info`, `tissue` |
| Cell type | `cell_types` |
| Single-cell technology | `sc_technology`, `platform` |
| Data modality | `data_modality`, `other_modalities`, `is_spatial` |
| Publication / DOI | `publication_doi`, `publication_pmid`, `publication_title` |
| Download / access links | `data_url`, `download_url`, `access_type` |
| Notes | `notes`, `evidence`, `screened_out_reason` |

### 3.2 Extraction is per-repository, normalization is shared

Each connector's only job is mapping one API's payload onto `DatasetRecord`. All
interpretation — disease label, assay tier, technology name, tissue, species, confidence
— happens once, in `normalize.py`, against the shared rules. A new repository therefore
needs a connector and a `config/queries.yaml` block, and inherits every classification
rule and every regression test.

Where a repository's payload contains signal the shared classifier would otherwise
miss, the connector adds it to a `searchable_extra` field rather than pre-judging it. Two
examples: SCP and HCA host single-cell data exclusively, so their connectors add the
literal string `single cell` to the searchable text instead of hoping the abstract says
it; and GEO's per-sample GSM titles are concatenated in, because
`psoriasis1 10x scRNA-seq` in a sample title is often the only place the chemistry
appears.

### 3.3 The fields worth knowing about

- **`n_samples` is TEXT, deliberately.** GEO reports GSM count, SRA reports matched
  experiments, HCA reports donors, ImmPort reports enrolment. Casting these to one
  integer column would invent a comparability that does not exist. Compare within a
  repository, not across.
- **`species` is sorted alphabetically.** Connectors report it in submission order, so
  the same human+mouse pair arrived as both `Homo sapiens; Mus musculus` and the reverse
  — two strings for one set, splitting every `GROUP BY species` in half.
- **`publication_pmid` is not always a PMID.** BioStudies `S-EPMC*` accessions are data
  attached to a Europe PMC article, so those rows carry a `PMC`-prefixed id.
- **Free text is truncated to 4,000 characters** (`summary`), which is ample for
  classification and keeps the SQLite file small enough to commit.

### 3.4 Cross-repository grouping

One study is routinely five records: GEO series → ArrayExpress `E-GEOD-*` mirror → SCEA
reprocessing → BioProject → SRA study. Counting those as five datasets would inflate the
database threefold.

Grouping is a transitive closure (union-find) over **accession evidence only** — GSE,
`E-GEOD-12345` → `GSE12345`, SRP/ERP/DRP, PRJ*, `E-MTAB-*`, `phs*` — drawn both from
record fields and from the `accession_links` table. The group's primary record is elected
by repository rank (raw-data holders over mirrors and re-analyses), then by descending
confidence.

**Count studies with `is_group_primary = 1`, never `COUNT(*)`.**

Titles are not used across repositories: a study and an independent re-analysis often
share a near-identical title, and mirrors frequently retitle. The one exception is
intra-repository grouping for Zenodo and Figshare, which mint a record per *file* and
provide no accession tying siblings together — see
[SCHEMA.md](SCHEMA.md#cross-repository-grouping).

### 3.5 The manual layer

`manual/manual_curation.csv` is the only human-writable input, and it is a first-class
part of the pipeline rather than a patch applied afterwards. It can:

- **confirm** an automated record (`curation_status=confirmed`), clearing the review flag;
- **reject** one (`rejected`) — it disappears from `v_datasets_curated` and from every
  export and count, while staying in `datasets` with its reason on record;
- **correct** any field (`corrected`) — supply the column and the new value;
- **add** a record the APIs cannot reach (`manual`) — dbGaP, EGA, or ImmPort studies
  found by hand. Supplying a `record_id` that does not exist yet, plus `repository`,
  creates the row.
- **group** records the automated rules cannot link, by setting `study_group` and
  `is_group_primary` by hand — used for EGA study/dataset containment and for sibling
  submissions that share no accession.

The shipped file contains six worked examples on real harvested records, and commented
templates for the dbGaP and ImmPort manual routes. Rows whose `record_id` starts with `#`
are comments.

---

## 4. Database schema

Fully specified in **[SCHEMA.md](SCHEMA.md)**. In brief: SQLite at
`data/processed/psohs_omics.sqlite`, six objects.

| Object | Grain | Purpose |
|---|---|---|
| `datasets` | one repository record | Accepted: disease-relevant **and** single-cell |
| `screened_out` | one repository record | Disease-relevant, rejected, with the reason |
| `provenance` | one (repository, query, run) | Exact query strings, counts, config hash |
| `accession_links` | one cross-reference | GEO ↔ SRA ↔ BioProject ↔ ArrayExpress ↔ dbGaP ↔ EGA |
| `curation` | one record | Human confirmations, rejections, field overrides |
| `v_datasets_curated` | view | `datasets` with curation applied, rejections removed |

Two structural guarantees, both enforced in code rather than assumed:

- `datasets` and `screened_out` are a **strict partition** of the harvest. `load`
  upserts both, then deletes any row stranded on the wrong side, because upsert alone
  cannot express "this record moved". Without it, a tightened rule left a record counted
  as accepted *and* rejected.
- `record_id` is **unique at harvest time**, checked and logged at ERROR level before
  anything reaches the database — `load`'s upsert would otherwise collapse duplicates
  silently.

Query `v_datasets_curated` for anything that will be reported. Query `datasets` only when
auditing the automated classifier in isolation.

---

## 5. Pipeline structure

### 5.1 Six stages, communicating through files

```
                config/queries.yaml            config/filters.yaml
                        │                              │
        ┌───────────────▼──────────────┐               │
        │ 1. harvest                   │               │
        │   13 connectors              │               │
        │   disk-cached HTTP           │               │
        └───────────────┬──────────────┘               │
                        │  data/interim/records.jsonl   │
                        │  data/interim/links.json      │
                        │  data/interim/provenance.json │
        ┌───────────────▼──────────────┐                │
        │ 2. classify                  │◄───────────────┘
        │   gates A/B/C + grouping     │
        └───────────────┬──────────────┘
                        │  classified.jsonl + screened_out.jsonl
        ┌───────────────▼──────────────┐
        │ 3. load                      │   upsert + partition reconcile
        └───────────────┬──────────────┘
                        │  data/processed/psohs_omics.sqlite
        ┌───────────────▼──────────────┐
        │ 4. curate                    │◄── manual/manual_curation.csv
        └───────────────┬──────────────┘
        ┌───────────────▼──────────────┐
        │ 5. export                    │──► CSV / TSV / JSONL / XLSX
        └───────────────┬──────────────┘
        ┌───────────────▼──────────────┐
        │ 6. report                    │──► data/processed/SUMMARY.md
        └──────────────────────────────┘
```

```bash
psohs run
```

…or any single stage:

```bash
psohs harvest --repos geo,hca
```

### 5.2 Why file-based stages

Each stage reads files and writes files, so **any stage can be re-run alone**, and that
property is what makes the rules maintainable in practice:

- Iterating on a classification rule costs one `psohs classify` (seconds, zero network),
  not a re-harvest (minutes, thousands of requests).
- A single dead repository cannot kill a run — connector exceptions are caught, logged
  with a traceback, and the remaining twelve proceed.
- `data/interim/*.jsonl` are inspectable with `grep` or `jq` between stages, so
  "why did this record get that label" is answerable without a debugger.
- Re-running `load` is idempotent: upsert plus partition reconciliation converges to the
  same database whether it is run once or five times.

`dbgap` is forced to run **last**, regardless of `--repos` order, because it consumes the
other connectors' cross-references.

### 5.3 The HTTP layer

One shared client handles what would otherwise be repeated in thirteen connectors:

- **Disk cache**, keyed on the full request. A warm re-run makes zero requests.
- **Per-host rate limits**, configured per API. `api.figshare.com` is 1.2 s/request.
- **Retry with backoff** on `{403, 429, 500, 502, 503, 504}`. `403` is in that set
  because **Figshare throttles with 403, not 429**, and holds an IP cooldown window;
  treating it as a permanent client error silently lost 69 records in one run. Raising
  the request rate does not help — the window is time-based, not throughput-based.
- **Non-throttle 4xx returns `None`** immediately rather than retrying, so a genuinely
  bad request fails fast and visibly.

Every per-API quirk found during development is documented in
[REPOSITORY_NOTES.md](REPOSITORY_NOTES.md), with the endpoint behaviour dated. Those are
the notes that would otherwise have to be rediscovered.

### 5.4 Extending it

To add a repository: write a `Connector` subclass with a `harvest()` returning
`HarvestResult`, register it in `connectors/__init__.py:REGISTRY`, and add a block to
`config/queries.yaml`. Classification, grouping, confidence, dedup, export, and the
regression suite all come for free. `tests/test_config_http.py` asserts that all ten
named repositories are present in the registry, so removing one fails the suite.

---

## 6. Tools and scripts

### 6.1 Dependencies

Python 3.10+, four runtime dependencies:

| Package | Used for |
|---|---|
| `requests` | HTTP |
| `pandas` | Export shaping |
| `pyyaml` | Config |
| `openpyxl` | XLSX export (degrades gracefully if absent) |

Everything else is standard library: `sqlite3`, `csv`, `json`, `re`, `argparse`,
`dataclasses`, `xml.etree`. No workflow engine, no ORM, no scraping framework. The
pipeline is small enough that adding one would cost more than it saves, and the file-based
stage boundaries already give the re-runnability a workflow engine is usually brought in
for.

Development: `pytest` for the suite, `ruff` for lint.

```bash
python -m pip install -e ".[dev]"
```

### 6.2 Layout

```
config/           queries.yaml, filters.yaml   — every search term and rule
src/psohs/
  cli.py          stage functions + argparse entry point
  config.py       YAML loading, paths, config hashing
  http.py         cached, rate-limited, retrying client
  schema.py       DatasetRecord dataclass + SCHEMA_SQL
  normalize.py    the classification rules engine
  linking.py      union-find study grouping
  db.py           SQLite persistence + exports
  connectors/     ncbi, ebi, scp_hca, generic, controlled
manual/           manual_curation.csv          — the only human-writable input
data/raw/_cache/  cached API responses (gitignored)
data/interim/     stage outputs, JSONL
data/processed/   SQLite + CSV/TSV/JSONL/XLSX + SUMMARY.md
docs/             WORKFLOW.md, SCHEMA.md, REPOSITORY_NOTES.md
tests/            regression suite
```

Connectors are grouped by API family, not one file per repository: `ncbi.py` covers GEO /
SRA / BioProject / dbGaP because they share Entrez plumbing, `ebi.py` covers BioStudies /
ArrayExpress / SCEA, `controlled.py` covers EGA / ImmPort, `generic.py` covers Zenodo /
Figshare / Synapse.

### 6.3 Tests

```bash
python -m pytest
```

106 tests, no network. Two properties worth noting:

- They run against the **shipped** `config/*.yaml`, not fixtures. Editing a rule that
  breaks a known case fails the suite. A typo in YAML is otherwise a silent coverage
  loss: a query that no longer runs produces no error, just fewer rows.
- Every case marked `Regression:` in the suite is a bug that actually reached the
  database during development — the HS comparative aside, the `psoria(sis|tic)` capture
  group returning `"sis"`, the `10x.{0,20}ATAC` window bridging unrelated words, the
  species-order split, the duplicate `dbGaP:phs001539` records. Each is pinned so it
  cannot come back.

### 6.4 Suggested downstream tooling

Out of scope for this repository, but this is what the exports are shaped for:
`scanpy` / `anndata` (Python) or `Seurat` (R) for the matrices themselves,
`sra-tools` (`prefetch`, `fasterq-dump`) for SRA runs, `ffq` for resolving accessions to
download URLs, and `synapseclient` for Synapse. The `download_url` column is the entry
point for each.
