# Verity — working notes for Claude

Self-hosted personal AI agent platform. **Read `docs/README.md` first**; architecture,
ADRs and milestone plans live in `docs/`. Don't change an architectural decision
silently — propose an ADR (`docs/adr/0000-template.md`).

## Commands

- `uv sync` — install (Python 3.12 via uv; system Python is not used)
- `./scripts/check.sh` — all gates: ruff format/check, mypy --strict, import-linter, pytest + coverage
- `./scripts/check.sh --unit` — same without Docker-backed integration tests
- `uv run pytest -m integration` — PostgreSQL+pgvector via testcontainers (needs Docker)
- `ANTHROPIC_API_KEY=… uv run pytest -m live` — real Anthropic API (opt-in, costs cents)
- `uv run alembic revision -m "…"` / `uv run alembic upgrade head` — migrations
  (env lives in `src/verity/db/migrations`; DB URL from `VERITY_DATABASE__URL`)
- `scripts/init-secrets.sh && docker compose up -d --build` — local stack on 127.0.0.1:8000
- `docker compose exec api verity-admin --help` — owner account, devices, audit-verify, KEK rotation, API key
- `uv run verity --help` — CLI client (`login`, `chat`, `conversations`, …)

## Rules

- Module boundaries are enforced by `.importlinter`; add new modules to the layer
  contract. Lower layers never import higher ones; `kernel` is stdlib-only.
- Plugins (`skills/*`, `integrations/*`, from M6) import only `verity.sdk`.
- No business logic in `verity.api`; routers translate HTTP ↔ services.
- All config through `verity.config.Settings` (env `VERITY_SECTION__KEY`, TOML file,
  or secret files). Secrets are `SecretStr`, never logged, never in TOML.
- Errors: raise `verity.kernel.errors.*`; the API maps them to RFC 9457 problem details.
- IDs: `verity.kernel.new_id()` (UUIDv7).
- Async everywhere for I/O. Database access via `Database.transaction()` (unit of work).
- Every change ships with tests; integration tests use real PostgreSQL, not mocks.
- Never present placeholder code as finished functionality; say what is not done.
- Personal data (resume etc.) lives in git-ignored `data/private/`, never in `docs/`.

## Current state

M1–M5 done (foundation; identity/vault/audit/events; model gateway; conversations,
SSE chat, `verity` CLI; worker, tools, policy/approvals) — see `docs/roadmap.md`.
Runs execute in `verity-worker` (or `execution.embedded_worker` in dev/tests); the runs
table is the queue (ADR-0022). Tools run only via `ToolExecutor.invoke`; every tool has a
risk class, and non-idempotent tools set `idempotent = False`.
`verity_cli` is an HTTP client and must not import `verity`.
Model calls go only through `container.llm` (`ModelGateway`); provider SDKs only in
`verity.llm.providers` / `verity.llm.embeddings` (import contract).
Auth: every `/v1` route needs a device token except `/v1/auth/login` (`verity.api.v1.PUBLIC_PATHS`).
