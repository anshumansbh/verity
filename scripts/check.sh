#!/usr/bin/env bash
# All quality gates (ADR-0014). Integration tests need Docker; pass --unit to skip them.
set -euo pipefail
cd "$(dirname "$0")/.."

uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run lint-imports
if [[ "${1:-}" == "--unit" ]]; then
  uv run pytest -m "not integration" --cov --cov-report=term-missing:skip-covered
else
  uv run pytest --cov --cov-report=term-missing:skip-covered
fi
