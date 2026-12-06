.DEFAULT_GOAL := help
.PHONY: help install test test-integration lint format typecheck check clean run

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-18s %s\n", $$1, $$2}'

install: ## Create .venv and install deps
	uv sync

test: ## Unit tests
	uv run pytest

test-integration: ## Tests marked integration (needs system tools)
	uv run pytest -m integration || [ $$? -eq 5 ]

lint: ## ruff check + ruff format --check
	uv run ruff check . && uv run ruff format --check .

format: ## ruff format + ruff check --fix
	uv run ruff format . && uv run ruff check --fix .

typecheck: ## mypy (strict)
	uv run mypy

check: lint typecheck test ## lint + typecheck + test

clean: ## Remove caches and build artifacts (keeps .venv and .development)
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov dist build
	find . -path ./.venv -prune -o -path ./.development -prune -o \
		\( -name '__pycache__' -o -name '*.egg-info' \) -type d -print -exec rm -rf {} +

run: ## Run the daemon in the foreground with your config (ARGS="--once" for one cycle)
	uv run claudechestra run $(ARGS)
