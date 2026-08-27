# Psoriasis & hidradenitis suppurativa single-cell omics database

A reproducible pipeline that searches the ten public omics repositories named below for
psoriasis and hidradenitis suppurativa (HS) datasets, keeps the single-cell ones, and
builds a curated, queryable database from them. Ten repositories means thirteen connectors
and fourteen source labels, because GEO / SRA / BioProject are three separate Entrez
databases and ArrayExpress / BioStudies are two very different corpora behind one endpoint.

Every accession in this database came out of a live API call recorded in the `provenance`
table. Nothing is hand-transcribed from a paper, and nothing is inferred.

## Current contents

From the run of **2026-08-26** (`data/processed/SUMMARY.md` is regenerated on every run):

| | |
|---|---|
| Records harvested | 3,636 |
| Auto-accepted (disease-relevant **and** single-cell) | 382 |
| Rejected by a curator | −1 |
| **Accepted records** | **381** |
| **Distinct studies** after cross-repository grouping | **255** |
| Screened out, with a recorded reason | 3,254 |
| Flagged for human review | 150 |

Those numbers reconcile exactly: 382 + 3,254 = 3,636, and the two tables share no
`record_id`. Both properties are enforced in `load`, not assumed.

By disease (distinct studies): psoriasis **216**, hidradenitis suppurativa **29**,
psoriasis animal models **7**, comparative psoriasis+HS **3**, psoriatic arthritis **1**.
That sums to 256 rather than 255 because one study group (`GSE228953`) contains both a
psoriasis and a psoriatic-arthritis record and is counted under each.

By species (records): *Homo sapiens* 217, *Mus musculus* 96, both 9, unstated 59.
**Species is never used as a filter** — animal data is in scope by design.

By repository (records / distinct studies contributed):

| Repository | Records | Primary | Repository | Records | Primary |
|---|---:|---:|---|---:|---:|
| BioProject | 116 | 23 | ArrayExpress | 5 | 3 |
| GEO | 113 | 112 | Figshare | 4 | 4 |
| BioStudies | 82 | 80 | Synapse | 3 | 3 |
| Zenodo | 22 | 9 | Single Cell Portal | 2 | 2 |
| SRA | 14 | 3 | Single Cell Expression Atlas | 1 | 1 |
| EGA | 13 | 11 | dbGaP | 0 | 0 |
| Human Cell Atlas | 6 | 4 | ImmPort | 0 | 0 |

dbGaP and ImmPort contributing zero is a **result, not a gap in the code**: ImmPort's 8
psoriasis studies are all microarray, ELISA or flow cytometry, and all 17 dbGaP studies
reachable by cross-reference are non-single-cell. Both are documented in
[docs/REPOSITORY_NOTES.md](docs/REPOSITORY_NOTES.md) along with the manual browse step
that dbGaP requires.

## Quickstart

```bash
python -m pip install -e ".[dev]"
```

```bash
psohs run
```

`run` executes all six stages: harvest → classify → load → curate → export → report. On a
cold cache the harvest takes a few minutes and makes a few thousand requests; every
response is cached to disk, so a re-run makes **zero** network calls.

Outputs land in `data/processed/`:

| File | Contents |
|---|---|
| `psohs_omics.sqlite` | The database — canonical, everything else is derived |
| `psohs_singlecell_datasets.csv` / `.tsv` / `.jsonl` | Accepted datasets, curation applied |
| `psohs_singlecell_datasets.xlsx` | Three sheets: datasets, screened out, provenance |
| `screened_out.csv` | Every exclusion with its reason — the audit trail |
| `SUMMARY.md` | Regenerated statistics |

Any stage can be run alone, which is the point of the file-based design — iterating on a
classification rule costs seconds, not a re-harvest:

```bash
psohs classify && psohs load && psohs export && psohs report
```

**That works from a bare clone, with no network access at all.** The harvest snapshot
(`data/interim/records.jsonl`, `links.json`, `provenance.json`) is committed, so the
classification of the 2026-08-26 run is reproducible even after the live APIs have moved
on. Only `psohs harvest` needs the internet.

Or restrict a harvest to specific repositories:

```bash
psohs harvest --repos geo,hca,scp
```

`make help` lists one-word targets for the same stages (`make reclassify` is the inner
loop above). They are thin wrappers around the CLI, so nothing is lost by skipping make
and calling `psohs` directly — which is the better path on Windows without WSL.

## Querying it

```sql
-- HS single-cell studies, best evidence first
SELECT accession, repository, title, sc_technology, n_samples, data_url
FROM v_datasets_curated
WHERE disease LIKE '%hidradenitis%' AND is_group_primary = 1
ORDER BY confidence DESC;
```

Two rules for getting correct numbers out of this database:

1. **Count studies with `is_group_primary = 1`, not `COUNT(*)`.** One study is routinely
   five records — a GEO series, its ArrayExpress mirror, its SCEA reprocessing, its
   BioProject, and its SRA study. `study_group` ties them together.
2. **Query `v_datasets_curated`, not `datasets`.** The view has curator corrections
   applied and rejected records removed; every export and every reported figure uses it.

More queries in [docs/SCHEMA.md](docs/SCHEMA.md#useful-queries).

## Documentation

| | |
|---|---|
| **[docs/WORKFLOW.md](docs/WORKFLOW.md)** | The method: discovery, filtering rules, metadata extraction, pipeline structure, tooling |
| **[docs/SCHEMA.md](docs/SCHEMA.md)** | Every table and column, the confidence model, grouping, example queries |
| **[docs/REPOSITORY_NOTES.md](docs/REPOSITORY_NOTES.md)** | What each API actually does, its quirks, and where coverage is incomplete |
| `config/queries.yaml` | Every search term sent to every repository |
| `config/filters.yaml` | Every rule that decides what enters the database |

A run is fully described by a git commit plus those two YAML files. Nothing affecting
which datasets are included lives in Python, and each `provenance` row records the SHA-256
of the config that produced it.

## How it decides

Repositories are searched on **disease terms**, and single-cell status is determined
afterwards from the retrieved metadata — not by asking the remote API for single-cell
studies. Remote assay filters miss too much: GEO's disease×single-cell query returns 135
hits and contributed **zero** records the broad 720-hit query did not already have, because
studies whose abstract says only "transcriptional profiling of 8 skin biopsies" hide their
chemistry in per-sample titles like `psoriasis1 10x scRNA-seq`.

The cost is a low keep rate — 3,636 harvested, 382 accepted. Every discard is written to
`screened_out` with a machine-readable reason, so that ratio is auditable rather than
something to take on trust:

| Reason | Records |
|---|---:|
| `no_single_cell_evidence` | 1,888 |
| `no_disease_match` | 1,307 |
| `spatial_not_single_cell` | 22 |
| `below_min_confidence:*` | 37 |

Spot-based spatial assays (Visium, GeoMx, Slide-seq) are **not** counted as single-cell —
a Visium spot holds 1–10 cells — while imaging-based platforms (Xenium, MERFISH, CosMx)
are. Both are recorded either way; flip `include_spot_spatial` in `config/filters.yaml`
to change the verdict.

Every accepted record carries `evidence`: the exact pattern that fired and the substring
it matched. When a record looks wrong, read that before touching a rule.

## Limits worth knowing

- **dbGaP has no public search API.** Discovery is derived from cross-references plus a
  documented manual browse. Not exhaustive.
- **Two queries truncated at their caps** (both SRA queries at `retmax=3000`, Figshare's
  psoriasis query at its page ceiling). `provenance` records `n_hits` next to `n_records`,
  so truncation shows up as a mismatch instead of hiding. Raise the caps in
  `config/queries.yaml` to extend coverage.
- **150 records are flagged for review**, mostly bare "single cell" wording with no named
  chemistry, and BioProject records that mirror something already counted. The flag means
  a human should confirm the record before it is relied on, not that it is wrong.
- **Endpoint behaviour was verified on 2026-08-26** and is dated throughout
  `REPOSITORY_NOTES.md`. Re-verify before trusting it in a later year.

## Manual curation

`manual/manual_curation.csv` is the only human-writable input. It can confirm, reject, or
correct any field of an automated record; add records the APIs cannot reach (dbGaP, EGA,
ImmPort); and group records the automated rules cannot link. Re-run `psohs curate &&
psohs export` to apply it. The shipped file has six worked examples on real records, plus
templates.

## Tests

```bash
python -m pytest
```

106 tests, no network required. They run against the shipped `config/*.yaml` rather than
fixtures, so editing a rule that breaks a known case fails the suite. Every case marked
`Regression:` is a bug that actually reached the database during development.

## License

MIT — see [LICENSE](LICENSE). Note that this covers the *pipeline*; the datasets it
indexes carry their own terms, and `access_type` records which barrier applies
(`open` / `registered` / `controlled` / `restricted`).
