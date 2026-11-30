.DEFAULT_GOAL := help
.PHONY: help setup test coverage build clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-10s %s\n", $$1, $$2}'

setup: ## Install dependencies (including dev group)
	uv sync

test: ## Run the test suite in parallel (no coverage)
	uv run pytest --no-cov

# The options (parallel workers, coverage, the threshold) live in pyproject.toml (pytest addopts).
# `uv run pytest -n0 ...` runs in one process: for --pdb, or for a single test.
coverage: ## Run tests in parallel and print coverage (the threshold is set in pyproject.toml)
	uv run pytest

build: ## Build sdist and wheel into dist/
	uv build

clean: ## Remove build artifacts and caches
	rm -rf dist .pytest_cache .coverage
	find . -type d -name __pycache__ -not -path "./.venv/*" -prune -exec rm -rf {} +
