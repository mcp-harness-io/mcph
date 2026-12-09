.DEFAULT_GOAL := help
.PHONY: help setup test coverage build docs docs-build clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-10s %s\n", $$1, $$2}'

setup: ## Install dependencies (including the dev and docs groups)
	uv sync --group docs

test: ## Run the test suite in parallel (no coverage) and build docs with strict validation
	uv run pytest --no-cov
	uv run --group docs mkdocs build --strict

# The options (parallel workers, coverage, the threshold) live in pyproject.toml (pytest addopts).
# `uv run pytest -n0 ...` runs in one process: for --pdb, or for a single test.
coverage: ## Run tests in parallel and print coverage (the threshold is set in pyproject.toml)
	uv run pytest

build: ## Build sdist and wheel into dist/
	uv build

docs: ## Serve the documentation at http://127.0.0.1:8000/mcph/ and rebuild it on every change
	uv run --group docs mkdocs serve

docs-build: ## Build the documentation site with strict validation
	uv run --group docs mkdocs build --strict

clean: ## Remove build artifacts and caches
	rm -rf dist site .pytest_cache .coverage
	find . -type d -name __pycache__ -not -path "./.venv/*" -prune -exec rm -rf {} +
