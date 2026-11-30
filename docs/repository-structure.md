# Repository Structure

Status: **Draft for review**

A single repository managed as a **uv workspace**. The core platform is one package;
each skill and each integration is its own small distribution so that it is versioned,
tested and dependency-checked independently, while still developed in one place.

```
verity/
├── pyproject.toml                 # workspace root + core package `verity`
├── uv.lock
├── docker-compose.yml             # caddy, postgres(pgvector), redis, api, worker
├── docker-compose.override.yml    # dev: bind mounts, reload, otel-collector + jaeger
├── Dockerfile                     # one image, process chosen by command
├── alembic.ini
├── .importlinter                  # module boundary contracts (ADR-0002)
├── .env.example                   # bootstrap settings only — no provider secrets
├── config/
│   └── verity.example.toml        # non-secret settings (model preferences, limits…)
├── src/verity/
│   ├── __init__.py
│   ├── app/                       # composition root
│   │   └── main.py                # FastAPI app factory, lifespan, `verity-api` entry point
│   ├── container.py               # builds services once at startup (API resolves them from it)
│   │
│   ├── kernel/                    # foundation: ids (UUIDv7), errors, clock, Result, paging
│   ├── config/                    # pydantic-settings models + loader
│   ├── db/                        # engine, async session, Base, UnitOfWork, health checks
│   │   └── migrations/            # Alembic env + versions (inside the package so it ships
│   │                              # with the image; single linear history)
│   ├── events/                    # EventBus, event base class, outbox relay
│   ├── observability/             # logging, tracing, metrics, audit
│   │
│   ├── identity/                  # users, sessions, API tokens, password hashing
│   ├── credentials/               # CredentialVault, envelope encryption, key rotation
│   ├── llm/                       # ModelGateway, ModelRouter, catalog, usage
│   │   └── providers/             # anthropic.py, openai.py, google.py, ollama.py
│   ├── integrations/              # IntegrationManager, connections, OAuth, health
│   ├── permissions/               # PolicyEngine, policies, approvals, grants
│   ├── tools/                     # ToolRegistry, ToolExecutor, builtin tools
│   ├── skills/                    # SkillRegistry, loader, manifest validation, runtime
│   ├── conversations/             # conversations, messages, context window
│   ├── memory/                    # memory items, extraction, consolidation
│   ├── knowledge/                 # sources, documents, chunks, retriever, indexer
│   ├── execution/                 # runs, steps, engine, budgets, cancellation
│   ├── orchestration/             # orchestrator, intent, planning
│   ├── workflows/                 # workflow definitions, automations, scheduler
│   ├── notifications/             # push (FCM) + in-app inbox
│   ├── voice/                     # (M10+) voice sessions, STT/TTS provider ports
│   │
│   ├── sdk/                       # PUBLIC plugin contract — the only import for plugins
│   │   ├── skill.py               # Skill base, SkillContext, SkillManifest
│   │   ├── tool.py                # ToolDefinition, RiskClass, ToolResult
│   │   ├── capabilities/          # EmailCapability, CalendarCapability, TasksCapability…
│   │   ├── integration.py         # Integration base, IntegrationManifest, error taxonomy
│   │   └── content.py             # TrustedText / UntrustedContent wrappers
│   │
│   ├── api/                       # FastAPI edge
│   │   ├── deps.py                # auth, db session, pagination
│   │   ├── problems.py            # RFC 9457 error mapping
│   │   ├── streaming.py           # SSE helpers
│   │   └── v1/                    # one router module per resource
│   └── workers/                   # Procrastinate app (ADR-0007) + job entrypoints + scheduler tick
│
├── skills/                        # workspace members: one distribution per skill
│   └── job_search/                # design: docs/skills/job-search/design.md
│       ├── migrations/            # skill-owned schema (ADR-0018)
│       ├── pyproject.toml         # name = verity-skill-job-search, entry point
│       ├── skill.yaml
│       ├── src/verity_skill_job_search/
│       └── tests/
├── integrations/                  # workspace members: one distribution per integration
│   ├── job_sources/               # job_listings capability: ATS adapters + JSON-LD career pages
│   ├── web_search/                # web_search capability (provider TBD)
│   └── microsoft_graph/           # M7 (personal account, /consumers authority)
│
├── clients/
│   └── cli/                       # `verity` CLI (Typer), talks to the HTTP API only
│                                  # Android app lives in its own repository (ADR-0016)
├── deploy/
│   ├── Caddyfile                  # TLS reverse proxy for the VPS
│   └── backup/                    # pg_dump + offsite upload scripts
├── tests/                         # core platform tests
│   ├── unit/                      # no I/O
│   ├── integration/               # real Postgres/Redis via testcontainers
│   ├── contract/                  # SDK contract tests every plugin must pass
│   └── conftest.py
├── docs/
│   ├── architecture.md … (this package)
│   └── adr/
└── scripts/                       # dev helpers (seed, key generation)
```

## Conventions

- **Module layout.** Each platform package follows the same internal shape, created
  only when needed:
  `models.py` (ORM), `schemas.py` (Pydantic domain/DTO), `repository.py`,
  `service.py` (use cases), `__init__.py` (public exports). Other modules import from
  the package root only, never from `models.py`.
- **Plugins** (`skills/*`, `integrations/*`) import `verity.sdk` and nothing else from
  `verity`. Enforced by `import-linter`, plus a contract-test suite in
  `tests/contract/` that each plugin runs against itself.
- **Shared skill logic** (e.g. scoring, de-duplication helpers) goes into the SDK or a
  dedicated `skills/_common` library — never copied between skills.
- **Tooling**: `uv`, `ruff` (lint + format), `mypy --strict` on `src/`, `pytest`
  (+ `pytest-asyncio`, `testcontainers`), `import-linter`, `pre-commit`.
- **Python**: `requires-python = ">=3.12"`; container image pinned to 3.12 until all
  dependencies (notably Procrastinate, psycopg and provider SDKs) are verified on newer versions.
- **IDs**: UUIDv7 everywhere (time-ordered, index-friendly, safe to expose).
