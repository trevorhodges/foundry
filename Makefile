# Foundry: Extract, Normalize, Enrich, Publish. Host Python, not containerized.
SHELL := /bin/bash
PYTHON := .venv/bin/python
RUFF := $(firstword $(wildcard ../.tools/bin/ruff) $(shell command -v ruff 2>/dev/null))
VENDOR ?= costco

.PHONY: help build rebuild up down clean test lint format extract report eval normalize

help:
	@echo "make build                     - create .venv and install foundry (editable)"
	@echo "make test | lint | format      - tests need no network, services or bronze"
	@echo "make extract VENDOR=costco     - bronze pages -> silver vendor records"
	@echo "make report VENDOR=costco      - field coverage and warnings over silver"

build: .venv/.installed
.venv/.installed: pyproject.toml ../backend/furnish-common/setup.py
	python3.11 -m venv .venv
	.venv/bin/pip install -q -e ../backend/furnish-common
	.venv/bin/pip install -q -e '.[dev,golden]'
	touch $@

rebuild:
	rm -rf .venv && $(MAKE) build

# Not a container: up and down are no-ops so the root Makefile's loops work
up down:
	@true

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

test: build
	$(PYTHON) -m pytest -q

lint:
	@test -n "$(RUFF)" || (echo "ruff not found: run 'make tools' in the root repo" && exit 1)
	$(RUFF) check . && $(RUFF) format --check .

format:
	@test -n "$(RUFF)" || (echo "ruff not found: run 'make tools' in the root repo" && exit 1)
	$(RUFF) check --fix . && $(RUFF) format .

extract: build
	$(PYTHON) -m foundry extract --vendor $(VENDOR) $(ARGS)

report: build
	$(PYTHON) -m foundry report --vendor $(VENDOR) $(ARGS)

STEP ?= extract
eval: build
	$(PYTHON) -m foundry eval --vendor $(VENDOR) --step $(STEP) $(ARGS)

normalize: build
	$(PYTHON) -m foundry normalize --vendor $(VENDOR) $(ARGS)
