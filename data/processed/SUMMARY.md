# Psoriasis / HS single-cell omics database — summary

generated: 2026-08-26 20:27:00Z  |  psohs 0.1.0

- accepted records: **381**
- distinct studies after cross-repository grouping: **255** (255 primary records)
- records still flagged for manual review: **150**
- disease-relevant records screened out (not single-cell): **3254**
- records rejected by a curator: **1**

## Records per repository

| repository | records | primary | flagged for review |
|---|---:|---:|---:|
| BioProject | 116 | 23 | 61 |
| GEO | 113 | 112 | 28 |
| BioStudies | 82 | 80 | 31 |
| Zenodo | 22 | 9 | 5 |
| SRA | 14 | 3 | 5 |
| EGA | 13 | 11 | 8 |
| Human Cell Atlas | 6 | 4 | 3 |
| ArrayExpress | 5 | 3 | 2 |
| Figshare | 4 | 4 | 4 |
| Synapse | 3 | 3 | 2 |
| Single Cell Portal | 2 | 2 | 1 |
| Single Cell Expression Atlas | 1 | 1 | 0 |

## Disease

| disease | records | studies |
|---|---:|---:|
| psoriasis | 321 | 216 |
| hidradenitis_suppurativa | 46 | 29 |
| psoriasis_model | 7 | 7 |
| psoriasis+hidradenitis_suppurativa | 6 | 3 |
| psoriatic_arthritis | 1 | 1 |

## Species

| species | records |
|---|---:|
| Homo sapiens | 217 |
| Mus musculus | 96 |
| (unstated) | 59 |
| Homo sapiens; Mus musculus | 9 |

## Data modality

| modality | records |
|---|---:|
| scRNA-seq; single-cell (unspecified) | 196 |
| single-cell (unspecified) | 82 |
| scRNA-seq | 24 |
| scRNA-seq; single-cell (unspecified); spatial transcriptomics (spot/region-resolved) | 18 |
| single-cell (unspecified); spatial transcriptomics (spot/region-resolved) | 13 |
| scRNA-seq; spatial transcriptomics (spot/region-resolved) | 6 |
| scRNA-seq; CITE-seq (scRNA + surface protein); single-cell (unspecified) | 4 |
| scRNA-seq; scATAC-seq; single-cell (unspecified) | 4 |
| CITE-seq (scRNA + surface protein); single-cell (unspecified) | 3 |
| scRNA-seq; single-cell (unspecified); spatial transcriptomics (single-cell resolved) | 3 |
| scRNA-seq; single-cell TCR/BCR repertoire; single-cell (unspecified) | 3 |
| scRNA-seq; single-cell proteomics (mass/imaging cytometry); single-cell (unspecified) | 3 |
| scRNA-seq; snRNA-seq; single-cell (unspecified) | 3 |
| snATAC-seq; single-cell (unspecified) | 3 |
| single-cell proteomics (mass/imaging cytometry) | 2 |
| snRNA-seq | 2 |
| spatial transcriptomics (single-cell resolved) | 2 |
| scATAC-seq | 1 |
| scATAC-seq; single-cell (unspecified) | 1 |
| scATAC-seq; single-cell multiome (RNA+ATAC); single-cell (unspecified) | 1 |

## Why records were screened out

| reason | records |
|---|---:|
| no_single_cell_evidence | 1888 |
| no_disease_match | 1307 |
| spatial_not_single_cell | 22 |
| below_min_confidence:0.3 | 16 |
| below_min_confidence:0.0 | 8 |
| below_min_confidence:0.35 | 5 |
| below_min_confidence:0.2 | 5 |
| below_min_confidence:0.25 | 2 |
| below_min_confidence:0.05 | 1 |

## Manual curation applied

| verdict | records |
|---|---:|
| corrected | 8 |
| confirmed | 2 |
| rejected | 1 |

## Query provenance (last run)

| repository | query | hits | records |
|---|---|---:|---:|
| BioProject | disease_broad | 945 | 945 |
| BioProject | disease_broad | 945 | 945 |
| BioStudies/ArrayExpress | ae_hidradenitis | 7 | 7 |
| BioStudies/ArrayExpress | ae_hidradenitis | 7 | 7 |
| BioStudies/ArrayExpress | ae_psoriasis | 157 | 157 |
| BioStudies/ArrayExpress | ae_psoriasis | 157 | 157 |
| BioStudies/ArrayExpress | all_hs_x_singlecell | 11 | 7 |
| BioStudies/ArrayExpress | all_hs_x_singlecell | 11 | 7 |
| BioStudies/ArrayExpress | all_psoriasis_x_singlecell | 240 | 194 |
| BioStudies/ArrayExpress | all_psoriasis_x_singlecell | 240 | 194 |
| EGA | datasets_catalogue_scan | 20000 | 17 |
| EGA | datasets_catalogue_scan | 20000 | 17 |
| EGA | studies_catalogue_scan | 10542 | 25 |
| EGA | studies_catalogue_scan | 10542 | 25 |
| Figshare | hs | 434 | 273 |
| Figshare | hs | 434 | 273 |
| Figshare | psoriasis_sc | 500 | 122 |
| Figshare | psoriasis_sc | 500 | 122 |
| GEO | disease_broad | 720 | 720 |
| GEO | disease_broad | 720 | 720 |
| GEO | disease_x_singlecell | 135 | 0 |
| GEO | disease_x_singlecell | 135 | 0 |
| GEO | model_x_singlecell | 52 | 18 |
| GEO | model_x_singlecell | 52 | 18 |
| Human Cell Atlas | disease_facet_psoriasis | 6 | 6 |
| Human Cell Atlas | disease_facet_psoriasis | 6 | 6 |
| Human Cell Atlas | full_catalogue_scan | 532 | 526 |
| Human Cell Atlas | full_catalogue_scan | 532 | 526 |
| ImmPort | hidradenitis | 0 | 0 |
| ImmPort | hidradenitis | 0 | 0 |
| ImmPort | psoriasis | 8 | 8 |
| ImmPort | psoriasis | 8 | 8 |
| SRA | disease_broad_transcriptomic | 16323 | 3000 |
| SRA | disease_broad_transcriptomic | 16323 | 3000 |
| SRA | disease_x_singlecell | 15045 | 3000 |
| SRA | disease_x_singlecell | 15045 | 3000 |
| Single Cell Expression Atlas | full_catalogue_scan | 384 | 384 |
| Single Cell Expression Atlas | full_catalogue_scan | 384 | 384 |
| Single Cell Portal | acne_inversa | 0 | 0 |
| Single Cell Portal | acne_inversa | 0 | 0 |
| Single Cell Portal | hidradenitis | 0 | 0 |
| Single Cell Portal | hidradenitis | 0 | 0 |
| Single Cell Portal | psoriasis | 3 | 3 |
| Single Cell Portal | psoriasis | 3 | 3 |
| Single Cell Portal | psoriatic | 1 | 0 |
| Single Cell Portal | psoriatic | 1 | 0 |
| Synapse | hidradenitis | 0 | 0 |
| Synapse | hidradenitis | 0 | 0 |
| Synapse | psoriasis | 89 | 89 |
| Synapse | psoriasis | 89 | 89 |
| Zenodo | hs_sc | 100 | 7 |
| Zenodo | hs_sc | 100 | 7 |
| Zenodo | psoriasis_sc | 36 | 23 |
| Zenodo | psoriasis_sc | 36 | 23 |
| dbGaP | derived_from_cross_references | 17 | 17 |
| dbGaP | derived_from_cross_references | 17 | 17 |
