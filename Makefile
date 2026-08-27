# One-command entry points for the pipeline. Every target is a thin wrapper around
# `psohs <stage>`; nothing here does work the CLI cannot do on its own, so a user
# without make loses no capability.
#
# PY is overridable for the common case of a non-default interpreter:
#   make run PY=python3.11
PY ?= python
PSOHS = PYTHONIOENCODING=utf-8 PYTHONPATH=src $(PY) -m psohs.cli

.DEFAULT_GOAL := help
.PHONY: help install run harvest classify load curate export report test lint clean distclean

help:  ## Show this help
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN{FS=":.*?## "}{printf "  \033[1m%-12s\033[0m %s\n", $$1, $$2}'

install:  ## Install the package and dev dependencies
	$(PY) -m pip install -e ".[dev]"

run:  ## Full pipeline: harvest -> classify -> load -> curate -> export -> report
	$(PSOHS) run

harvest:  ## Query every repository (cached; REPOS=geo,hca to restrict)
	$(PSOHS) harvest $(if $(REPOS),--repos $(REPOS),)

classify:  ## Re-apply config/filters.yaml to the existing harvest (no network)
	$(PSOHS) classify

load:  ## Load classified records into SQLite
	$(PSOHS) load

curate:  ## Apply manual/manual_curation.csv
	$(PSOHS) curate

export:  ## Write CSV / TSV / JSONL / XLSX
	$(PSOHS) export

report:  ## Regenerate data/processed/SUMMARY.md
	$(PSOHS) report

# The common inner loop: edit a rule in config/filters.yaml, then re-run everything
# downstream of the harvest. Seconds, and no requests.
reclassify: classify load curate export report  ## classify -> ... -> report, skipping harvest
.PHONY: reclassify

test:  ## Run the test suite (no network)
	$(PY) -m pytest

lint:  ## Lint with ruff
	$(PY) -m ruff check src tests

clean:  ## Remove derived outputs, keeping the harvest snapshot and HTTP cache
	rm -f data/interim/classified.jsonl data/interim/screened_out.jsonl harvest.log
	rm -rf data/processed
	find . -name __pycache__ -type d -prune -exec rm -rf {} +

# Deliberately does NOT touch data/interim/records.jsonl, links.json or provenance.json.
# Those are the committed harvest snapshot: delete them and `make reclassify` can no
# longer rebuild the database without going back to the live APIs.

# Deletes the HTTP cache too, so the next harvest hits every API for real. Slow, and
# subject to whatever the upstream APIs return that day; `clean` is almost always what
# you want instead.
distclean: clean  ## Also drop the HTTP cache (forces a full re-harvest)
	rm -rf data/raw/_cache
.PHONY: distclean
