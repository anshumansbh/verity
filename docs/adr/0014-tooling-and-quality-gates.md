# ADR-0014: Tooling and quality gates

- Status: Proposed
- Date: 2026-12-01

## Decision
- `uv` workspace (core + one distribution per skill/integration), single lock file.
- Python `>=3.12`; container pinned to 3.12 until dependencies are verified on newer
  versions.
- `ruff` (lint + format), `mypy --strict` for `src/`, `import-linter`, `pytest` with
  `pytest-asyncio`, `testcontainers` for Postgres/Redis integration tests,
  `pre-commit`.
- CI gates: format, lint, types, import contracts, unit + integration tests, migration
  up/down, coverage report.
- Structured logging with `structlog`; tracing with OpenTelemetry SDK, exporter
  optional (console/OTLP).

## Consequences
Strict typing slows early prototyping slightly but pays off at plugin boundaries.
