# Database schema

SQLite at `data/processed/psohs_omics.sqlite`. Flat exports in the same directory are
generated from it and are never edited by hand — `manual/manual_curation.csv` is the
only human-writable input.

## Tables

| Table | Grain | Purpose |
|---|---|---|
| `datasets` | one repository record | Accepted: disease-relevant **and** single-cell |
| `screened_out` | one repository record | Disease-relevant but rejected, with the reason |
| `provenance` | one (repository, query, run) | Exact query strings, hit counts, config hash |
| `accession_links` | one cross-reference | GEO ↔ SRA ↔ BioProject ↔ ArrayExpress ↔ dbGaP |
| `curation` | one record | Human confirmations, rejections, field corrections |
| `v_datasets_curated` | view | `datasets` with curation applied, rejections removed |

`datasets` and `screened_out` share an identical column set, so re-filtering is a
`INSERT INTO ... SELECT` between them — no re-harvest needed when a rule changes.

**The two tables are a strict partition of the harvest**, and `load` enforces it rather
than assuming it. Both tables are upserted, then `reconcile_partition` deletes any
`record_id` present on the side it no longer belongs to. Without that step a rule change
that moved a record from accepted to rejected left the old row behind, and the record
appeared in *both* tables — inflating the headline count while also being listed as
excluded. So this holds after every `load`:

```sql
-- must return 0
SELECT COUNT(*) FROM datasets
WHERE record_id IN (SELECT record_id FROM screened_out);
```

`record_id` uniqueness is enforced one stage earlier still, at the end of `harvest`
(`cli._dedupe_records`), because `load`'s upsert would otherwise collapse duplicates
*silently* — which is how three separate `dbGaP:phs001539` records became one, dropping
two cross-references with no error. A duplicate `record_id` is always a connector bug, so
it is logged at ERROR level rather than tolerated.

## `datasets` / `screened_out` columns

### Identity

| Column | Type | Notes |
|---|---|---|
| `record_id` | TEXT PK | `<repository>:<accession>`, e.g. `GEO:GSE162183` |
| `repository` | TEXT | Source repository label |
| `accession` | TEXT | Native accession |
| `secondary_accessions` | TEXT | `; `-joined cross-refs, plus `mirrors: ...` |
| `study_group` | TEXT | Shared key for one study mirrored across repositories |
| `is_group_primary` | INT | `1` on the preferred record of each `study_group` |

**Count studies with `is_group_primary = 1`, not `COUNT(*)`.** One study routinely
appears as five records (GEO series → ArrayExpress mirror → SCEA reprocessing →
BioProject → SRA study). See [Cross-repository grouping](#cross-repository-grouping).

### Descriptive and disease

| Column | Type | Notes |
|---|---|---|
| `title` | TEXT | |
| `summary` | TEXT | Abstract/description, truncated to 4000 chars |
| `disease` | TEXT | Controlled — see below |
| `disease_terms_matched` | TEXT | Which terms fired; for auditing the classifier |

`disease` values: `psoriasis`, `hidradenitis_suppurativa`,
`psoriasis+hidradenitis_suppurativa` (comparative studies, findable from either side),
`psoriatic_arthritis`, `psoriasis_model` (animal model with no explicit disease term).

### Biology

| Column | Type | Notes |
|---|---|---|
| `species` | TEXT | `; `-joined scientific names, **sorted**; never filtered on |
| `is_animal_model` | INT | `1` if any non-human species |
| `n_samples` | TEXT | TEXT because repositories disagree on what a "sample" is |
| `sample_info` | TEXT | Conditions, groups, sample titles, lesional/non-lesional |
| `tissue` | TEXT | Normalized: `lesional skin`, `blood/PBMC`, `HS tunnel/sinus tract`… |
| `cell_types` | TEXT | Only where the repository annotates it (HCA, SCP, SCEA) |

`species` is **sorted alphabetically** so that it is safe to `GROUP BY`. Connectors report
species in submission order, so the same mouse-and-human pair arrived as both
`Homo sapiens; Mus musculus` and `Mus musculus; Homo sapiens` — two distinct strings for
one set, splitting the count in half. (`sc_technology` and `data_modality` are *not*
sorted: their order comes from the rule order in `config/filters.yaml`, which is already
stable and puts the more specific label first.)

`n_samples` is deliberately not an integer: GEO reports GSM count, SRA reports matched
experiments, HCA reports donors, ImmPort reports enrolment. Casting them to one integer
column would invent a comparability that does not exist. Compare within a repository,
not across.

### Assay

| Column | Type | Notes |
|---|---|---|
| `is_single_cell` | INT | `1` when `sc_tier` is `high` or `medium` |
| `sc_tier` | TEXT | `high` / `medium` / `spatial` / `none` |
| `sc_technology` | TEXT | Normalized chemistry, e.g. `10x Genomics Chromium 3' v3` |
| `platform` | TEXT | Sequencer / instrument, or GPL id for GEO |
| `data_modality` | TEXT | `scRNA-seq`, `snRNA-seq`, `scATAC-seq`, `CITE-seq`… |
| `other_modalities` | TEXT | Bulk assays in the same study (context, not exclusion) |
| `is_spatial` | INT | `1` for any spatial assay, single-cell resolved or not |

### Linkage, access, housekeeping

| Column | Type | Notes |
|---|---|---|
| `publication_pmid` / `publication_doi` / `publication_title` | TEXT | Usually a bare PMID; see below |
| `access_type` | TEXT | `open` / `controlled` / `registered` / `restricted` |
| `data_url` | TEXT | Landing page |
| `download_url` | TEXT | Bulk download entry point |
| `release_date` / `last_update_date` | TEXT | ISO-ish; repository-native format |
| `confidence` | REAL | 0–1, see [Confidence](#confidence) |
| `review_required` | INT | `1` = needs human confirmation |
| `curation_status` | TEXT | `auto` / `confirmed` / `rejected` / `corrected` / `manual` |
| `source_query` | TEXT | Which configured query surfaced it |
| `harvest_utc` | TEXT | |
| `raw_ref` | TEXT | Pointer into the raw cache |
| `evidence` | TEXT | Classifier trace: matched patterns and substrings |
| `notes` | TEXT | Repository-specific extras |
| `screened_out_reason` | TEXT | Populated in `screened_out` only |

`access_type` distinguishes three real barriers: `registered` = free account
(Synapse, ImmPort); `controlled` = committee approval (EGA, dbGaP); `open` = direct
download.

`publication_pmid` is **not always a bare PubMed id.** BioStudies `S-EPMC*` accessions
are data files attached to a Europe PMC article, and the accession itself encodes the
article, so those records carry a `PMC`-prefixed id (`PMC10185821`) rather than a PMID.
Match on the prefix instead of casting to an integer:

```sql
SELECT record_id, publication_pmid FROM datasets
WHERE publication_pmid LIKE 'PMC%';
```

`evidence` is the audit trail. When a record looks wrong, read `evidence` before
touching the rules — it names the exact pattern and matched substring.

## Confidence

Additive, clamped to [0, 1], weights in `config/filters.yaml`:

| Signal | Weight |
|---|---|
| Disease term in title | +0.30 |
| Disease term in summary | +0.15 |
| `high`-tier single-cell evidence | +0.40 |
| `medium`-tier single-cell evidence | +0.15 |
| Named technology (specific chemistry) | +0.15 |
| Sample count known | +0.05 |
| Publication linked | +0.05 |
| Disease only in comparative context | **−0.35** |

Records below `acceptance.min_confidence` (default 0.40) go to `screened_out` with
reason `below_min_confidence`. Records below 0.6 get `review_required = 1`.

This is a triage ranking, not a probability. Its purpose is ordering a review queue:
sort by `confidence` ascending and the questionable records are at the top.

## Cross-repository grouping

`study_group` is assigned by transitive closure (union-find) over accession evidence
only — GSE, `E-GEOD-*` → GSE mapping, SRP/ERP/DRP, PRJ*, `E-MTAB-*`, `phs*`.

**Titles are not used across repositories.** A study and an independent re-analysis of it
often share a near-identical title while being genuinely different database entries;
conversely, mirrors frequently retitle. Accessions are the only evidence reliable enough
to merge two repositories' records.

There is **one deliberate exception**, and it is confined to Zenodo and Figshare. Both
mint one record per *file*, so a single deposition arrives as a dozen sibling records
whose titles differ only by a suffix, and none of them carries an accession that could
link them. For those two repositories only, `linking.py` also groups on a normalized
title **within the same repository**. It is never applied across repositories, and never
to a repository that issues study-level accessions — the cross-repository failure mode
above is exactly what it would reintroduce.

The primary record of a group is elected by repository rank (`linking.PRIMARY_RANK`),
preferring repositories that hold raw data and canonical metadata over mirrors and
re-analyses, then by descending confidence:

    GEO > ArrayExpress > HCA > SCP > SCEA > EGA > dbGaP > SRA > BioProject
        > BioStudies > ImmPort > Synapse > Zenodo > Figshare

## Useful queries

```sql
-- Distinct single-cell studies by disease (the headline number)
SELECT disease, COUNT(*) AS studies
FROM v_datasets_curated WHERE is_group_primary = 1
GROUP BY disease ORDER BY studies DESC;

-- HS single-cell studies, best-evidence first
SELECT accession, repository, title, sc_technology, n_samples, data_url
FROM v_datasets_curated
WHERE disease LIKE '%hidradenitis%' AND is_group_primary = 1
ORDER BY confidence DESC;

-- Review queue: least certain first
SELECT record_id, confidence, sc_tier, evidence, title
FROM datasets WHERE review_required = 1 AND curation_status = 'auto'
ORDER BY confidence ASC LIMIT 40;

-- Every mirror of one study
SELECT repository, accession, is_group_primary, data_url
FROM datasets
WHERE study_group = (SELECT study_group FROM datasets WHERE accession = 'GSE162183');

-- Animal-model single-cell datasets
SELECT accession, species, title FROM datasets
WHERE is_animal_model = 1 AND is_group_primary = 1;

-- Audit: what the spatial rule excluded
SELECT accession, title FROM screened_out
WHERE screened_out_reason = 'spatial_not_single_cell';
```

Query `v_datasets_curated` rather than `datasets` for any headline number — it is
`datasets` with corrections applied and curator-rejected rows removed. `psohs report`
and every export read the view, so a query against the base table will disagree with
them by exactly the number of rejections. Use `datasets` only when auditing the
automated classifier in isolation, as the review-queue query above does.
