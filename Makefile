STATE ?= TN
HOST  ?= 127.0.0.1
PORT  ?= 8090
UV    := uv run

.DEFAULT_GOAL := help

.PHONY: help setup build-nc fetch test lint validate verify serve mcp clean-cache

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

setup: ## Install the dev environment (uv sync)
	uv sync --all-extras

build-nc: ## Build national I-O core + North Carolina SAM
	$(UV) opensam build --state NC

fetch: ## Fetch & build a state (STATE=TN by default)
	$(UV) opensam fetch --state $(STATE)

test: ## Run the test suite
	$(UV) --extra dev pytest -q

lint: ## Lint with ruff
	$(UV) --extra dev ruff check src/ tests/ scripts/ examples/

validate: ## Run the 3-gate scientific validation suite
	$(UV) opensam validate --report VALIDATION_REPORT.md

verify: ## Run local CI parity checks
	bash scripts/verify.sh

serve: ## Start FastAPI + Web Studio
	$(UV) opensam serve --host $(HOST) --port $(PORT)

mcp: ## Start the MCP 2024-11-05 stdio server
	$(UV) python -m opensam.ai.mcp_server

clean-cache: ## Remove caches & build artifacts
	rm -rf .pytest_cache .ruff_cache
	rm -rf src/*.egg-info
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
