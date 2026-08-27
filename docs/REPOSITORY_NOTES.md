# Repository notes

What each repository actually supports, how this pipeline queries it, and where the
automated path is knowingly incomplete. All endpoint behaviour below was verified
against the live APIs on **2026-08-26**; re-verify before trusting it in a later year.

Legend for **Coverage**: `complete` = the API can enumerate all candidates;
`bounded` = complete within a configured cap; `partial` = automated discovery is
structurally incomplete and a manual step is required.

| Repository | Auth | Search API | Coverage | Notes |
|---|---|---|---|---|
| GEO | none | Entrez `gds` | complete | Highest yield. Restricted to `"gse"[Entry Type]`. |
| SRA | none | Entrez `sra` | bounded | Run/experiment-level; rolled up to study. |
| BioProject | none | Entrez `bioproject` | bounded | Surfaces consortium projects with no GEO series. |
| ArrayExpress | none | BioStudies REST | bounded | Quoted phrases mandatory. |
| BioStudies (all) | none | BioStudies REST | bounded | ~8.8k psoriasis hits; must AND with assay terms. |
| Single Cell Expression Atlas | none | full catalogue JSON | complete | Whole catalogue screened locally. |
| Single Cell Portal | none | `/api/v1/search` | complete | Requires an explicit `Accept` header. |
| Human Cell Atlas | none | Azul `/index/projects` | complete | Facet query + full 532-project scan. |
| Zenodo | none | `/api/records` | bounded | Filter to `resource_type` dataset/software. Page size ≤ 25 unauthenticated. |
| Figshare | none | `/v2/articles/search` | bounded | Rejects quoted phrases and `order=relevance` (HTTP 400); throttles with **403**. |
| Synapse | none for search | `/repo/v1/search` | bounded | Download needs an account, often a DUA. |
| ImmPort | none for search | undocumented portal index | bounded | Documented API needs a bearer token. |
| EGA | none for metadata | `metadata.ega-archive.org` | bounded | **Ignores all free-text params.** |
| dbGaP | none for browse | **none** | partial | **No public search API. Manual step required.** |

---

## GEO

Entrez `gds`, filtered to `"gse"[Entry Type]` so Series are returned rather than the
curated DataSet (GDS) subset.

`esummary` for `gds` is unusually rich, and two fields do disproportionate work:

- **`samples[]`** — each entry carries a GSM accession *and its title*. Sample titles
  are frequently the only place the chemistry is stated: `"psoriasis1 10x scRNA-seq"`
  in a series whose abstract says only "transcriptional profiling". These titles are
  concatenated into the classifier's searchable text.
- **`bioproject`** — gives the PRJNA link used for cross-repository grouping.

Three queries run: a broad disease sweep (single-cell decided afterwards from
metadata), a disease × single-cell intersection, and a model-organism query for mouse
studies that say "imiquimod" but never "psoriasis".

## SRA

`esummary` returns an `expxml` **fragment**, not a well-formed document — it must be
wrapped in a synthetic root element before parsing. It carries
`LIBRARY_CONSTRUCTION_PROTOCOL`, which often names the exact kit when the linked GEO
series does not.

SRA is experiment-level, so the connector rolls records up to study
(`SRP*`/`PRJ*`) level; `n_samples` becomes the number of matched experiments, not a
biological sample count. Treat it as a lower bound.

## BioProject

Included mainly for reach, not for its own metadata: it surfaces consortium and
controlled-access projects that never produced a GEO series. Its records are usually
grouped away as mirrors of a GEO or SRA record.

## ArrayExpress / BioStudies

One REST endpoint serves both. The distinction matters:

- `collection=arrayexpress` — curated functional-genomics studies (`E-MTAB-*`,
  `E-GEOD-*`). Small and precise: `"psoriasis"` returns ~157 hits.
- no `collection` parameter — every BioStudies submission, including paper
  supplements. `"psoriasis"` returns ~8,800. Disease terms **must** be ANDed with
  single-cell wording here or the result set is unusable.

Two behaviours to know:

1. **Quoted phrases are mandatory.** Unquoted `psoriasis single cell` is OR-ed and
   returns ~47,900 hits.
2. **Search returns only a snippet.** `content` is a fragment, not the abstract, so
   each hit needs a follow-up `/studies/{accno}` fetch for Organism, Study type,
   Description, and the sample subsection. That is one HTTP call per hit, which is why
   every query carries a `max_records` cap. When a query truncates at its cap, the
   provenance row says `TRUNCATED at cap` — raise the cap rather than assuming
   coverage.

Two parsing traps, both hit during development:

- **Absent fields come back as explicit JSON `null`, not as missing keys.** So
  `hit.get("content", "")` returns `None` rather than `""` and the next string
  operation raises `TypeError`. Every field is coalesced through a helper before use.
- **`S-EPMC<pmcid>` accessions are not primary submissions.** BioStudies mints them for
  data files attached to a Europe PMC article, so the accession itself carries the
  publication link (`S-EPMC10185821` → `europepmc.org/article/PMC/PMC10185821`) and no
  lookup is needed. The connector records that link and adds a note saying the record is
  article-attached data rather than a repository submission — often a supplementary
  table, occasionally the real processed matrix, so it is flagged, not dropped.

`E-GEOD-*` accessions are ArrayExpress mirrors of GEO series; `linking.py` maps
`E-GEOD-12345` → `GSE12345` so the pair collapses into one study.

## Single Cell Expression Atlas

`/gxa/sc/json/experiments` returns the entire catalogue in one call, so there is no
remote query to get wrong — the whole atlas is screened with the same rules as every
other repository. Every experiment is single-cell by construction, and
`technologyType` gives normalized chemistry strings (`10xv2`, `10xv3`, `10x5prime`)
directly, no regex inference needed.

SCEA re-processes ArrayExpress experiments and keeps the `E-*` accession, so its
records group with their ArrayExpress source. Its value is the **processed** layer:
normalized matrices plus author cell-type annotation, which raw repositories lack.

## Single Cell Portal

Returns HTTP **406 Not Acceptable** without an explicit `Accept` header — the one
endpoint here that requires it. Provides `cell_count` and `gene_count` per study.

## Human Cell Atlas

Azul at `service.azul.data.humancellatlas.org`. Two passes, because either alone
misses records:

- **Facet pass** — `filters={"sampleDisease":{"is":["psoriasis"]}}`. Precise, but only
  as good as the submitter's disease annotation. There is no `hidradenitis` term in
  the facet vocabulary at all.
- **Catalogue pass** — all 532 projects, filtered locally on title/description.
  Catches projects that name the disease in prose but not in metadata.

`size` is capped at **75**; anything larger is rejected with
`must not be greater than 75` (HTTP 400). Paging is by `search_after`, not by offset.

Richest metadata of any repository here: `selectedCellType`, `totalCells`,
`organPart`, `dataUseRestriction`, and an `accessions[]` array giving GEO /
ArrayExpress / INSDC cross-references directly.

The `accessions[]` namespaces are Azul's own strings and are **lowercase**:
`geo_series`, `array_express`, `insdc_project`, `insdc_study`, plus `dbgap`, `ega` and
`biostudies`. They are mapped onto this pipeline's repository labels at ingest. Skipping
that mapping for the last three left `accession_links` holding both `dbgap` and `dbGaP`,
and the dbGaP connector's exact-match filter then saw only half the cross-references.

## Zenodo and Figshare

General-purpose repositories, so record-type filtering does most of the work:

- Zenodo — keep `resource_type` in `{dataset, software, other}`; drop `publication`.
- Figshare — keep `defined_type_name` in `{dataset, software, collection, code}`.
  Without this, results are dominated by journal figures: a search for
  `"hidradenitis suppurativa"` returns items like `Image 1_Type 17 T-cell subset
  divergence...`, which are figure panels, not data.

**Zenodo caps unauthenticated page size at 25.** `size=100` returns HTTP 400 with
"Page size cannot be greater than 25. Please use authenticated requests to increase the
limit to 100." The config uses `page_size: 25` with `max_pages` raised to keep the same
record ceiling; supply a token and you can quadruple the page size.

**Figshare has three separate quirks**, all found the hard way:

1. Quoted phrases are rejected with HTTP 400; the connector strips quotes.
2. `order=relevance` is *also* rejected — the valid values are date/views/shares
   fields only. No `order` key is sent, because the default ordering is the relevance
   ranking anyway.
3. **It throttles with HTTP 403, not 429**, returning an HTML body, and holds a cooldown
   window against the client IP. Article IDs that 403 during a burst return 200 a few
   minutes later. Treating 403 as a permanent client error silently lost 69 records in
   one run; `403` is therefore in `http.RETRY_STATUS`, and the per-host rate limit for
   `api.figshare.com` is 1.2 s/request. Raising the request rate does not help — the
   window is time-based, not throughput-based. Do not lower that limit.

Figshare also omits `description` from search results, so kept articles need a detail
fetch — which is what generates the burst that trips the 403.

Both are where re-analysis products live — integrated Seurat objects, author-provided
count matrices — which is exactly what a database like this wants alongside raw data.
Both also deposit **one record per file**, so a single study becomes many sibling
records with near-identical titles; see `linking.py` for the narrow, intra-repository
title grouping that collapses them.

## Synapse

`POST /repo/v1/search` needs **no authentication**, which is not obvious from the
docs. Search is open; *download* requires an account and frequently an accepted data
use agreement, so records are marked `access_type=registered`.

Coverage is asymmetric: `psoriasis` returns 89 hits, `hidradenitis` returns 0.

## ImmPort

The documented Data Query API requires a bearer token from `auth.immport.org`. But the
portal's own search index at
`https://www.immport.org/shared/data/query/api/search/study?term=...` answers
unauthenticated and returns full study metadata — `condition_or_disease`,
`assay_method`, `species`, `doi`, `actual_enrollment`. That is what this pipeline uses.

**Expect zero single-cell hits.** All 8 psoriasis studies are microarray, ELISA, or
flow cytometry. That is a genuine result about ImmPort's holdings, not a pipeline
failure — the studies land in `screened_out` with reason `no_single_cell_evidence`.
If you need the token path for bulk export, set `IMMPORT_USERNAME` /
`IMMPORT_PASSWORD` in `.env`; the connector logs when credentials are present.

## EGA

The metadata API (`EGA-API-Version: 3`) honours `limit`/`offset` but **silently
ignores every free-text parameter tried** — `query`, `search`, and `title` all return
the same unfiltered list, led by a `DUMMY_STUDY` placeholder record. A naive
`?query=psoriasis` therefore looks like it worked and returns bipolar-disorder studies.

Workaround: page the `/studies` and `/datasets` catalogues at 500 per request and
filter locally. Bounded by `max_records` (default 20,000). The `DUMMY_STUDY` record is
skipped explicitly.

Everything found is `access_type=controlled` and needs Data Access Committee approval,
so all EGA records are written with `review_required=1`.

## dbGaP

**There is no public search API.** dbGaP is absent from the Entrez database list
(`einfo` returns no `gap` or `gapplus`), and the endpoints its own UI appears to use
return HTML or 404. Verified 2026-08-26.

Automated discovery is therefore *derived*: `phs\d{6}` accessions mentioned by
harvested GEO, SRA, BioProject or HCA records become dbGaP candidates, with the title and
metadata unresolved (they need a login). These records carry
`review_required=1` and `source_query=derived_from_cross_references`.

One subtlety worth knowing before reading that code: **the same study is cited under
several version strings.** HCA references `phs001539`, `phs001539.v1.p1` and
`phs001539.v4.p1` from three different projects. Candidates are keyed on the
version-stripped base (which is what `record_id` uses), the most specific version becomes
the `accession`, and the rest are kept in `secondary_accessions`. Keying on the versioned
string instead produced three records all claiming `dbGaP:phs001539`, and since `load`
upserts on `record_id`, two of the three referrers disappeared with no error.

**Result of the 2026-08-26 run: 17 dbGaP candidates, none of them a psoriasis or HS
single-cell study.** All 17 landed in `screened_out`. That is an honest coverage
statement about the derived route, not evidence that dbGaP holds nothing relevant.

**This is structurally incomplete and the manual step is not optional.** A dbGaP study
with no GEO/SRA/BioProject/HCA mention of its `phs` accession will not be found:

1. Browse <https://www.ncbi.nlm.nih.gov/gap/advanced_search/?TERM=psoriasis>, and
   again for `hidradenitis suppurativa`.
2. Filter to studies with molecular data (Study Content → molecular data).
3. For each relevant study, add a row to `manual/manual_curation.csv` with
   `record_id = dbGaP:phsNNNNNN`, plus `repository`, `accession`, the title, assay, and
   species. A commented template row is already in that file.
4. Re-run the curate and export stages:

   ```bash
   psohs curate && psohs export
   ```

Record the date you did this in `curation_notes`, so the next person knows how stale
the manual layer is relative to the automated one.
