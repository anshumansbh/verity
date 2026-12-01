# Development Roadmap

Status: **Draft for review**

Each milestone goes through the design checklist in Master Instructions §12 (design
note, DB changes, contracts, security, acceptance criteria) before implementation, and
ends with tests, static checks, docs and ADR updates. Milestones are ordered so every
one ends with something **running and tested**, and so the riskiest
contracts (execution, tool authorization, skill SDK) are proven before many skills
depend on them.

```mermaid
flowchart LR
  M0[M0 Design] --> M1[M1 Foundation] --> M2[M2 Identity · Vault · Audit]
  M2 --> M3[M3 Model Gateway]
  M3 --> M4[M4 Conversations + basic chat]
  M4 --> M5[M5 Execution · Tools · Permissions]
  M5 --> M6[M6 Skill framework + Job Search JS-1/JS-2]
  M6 --> M7[M7 Integrations + Microsoft Graph · JS-3 email]
  M7 --> M8[M8 Workflows · Automations · JS-4 daily run]
  M8 --> M9[M9 Memory + Knowledge]
  M8 --> M10[M10 Android app — chat + voice]
  M9 --> M11[M11 More skills · MCP]
  M10 --> M12[M12 Realtime voice]
```

## M0 — Design (this package)
Deliverables in `docs/`. **Exit:** reviewed, open questions resolved, ADRs accepted or
amended.

## M1 — Foundation  ✅ completed 2026-12-01
- uv workspace, `pyproject.toml`, ruff, mypy (strict), pytest, import-linter,
  pre-commit.
- `config` (pydantic-settings, TOML + env), `kernel` (ids, errors), `observability`
  (structlog JSON, OTel tracing wired but exporter optional), `db` (async SQLAlchemy
  engine/session, UoW), Alembic baseline with `vector` + `pg_trgm` extensions.
- FastAPI app factory, lifespan, problem-details error handling, request-id/trace
  middleware, `/health/live`, `/health/ready`, `/v1/meta`.
- Dockerfile + compose (postgres/pgvector, redis, api; caddy profile for the VPS).
- Tests: unit (config, errors, logging redaction), integration (Postgres via
  testcontainers: readiness, migrations up/down).

**Acceptance criteria**
1. `docker compose up` starts api + postgres + redis; `/health/ready` returns 200.
2. Stopping Postgres makes `/health/ready` return 503 with the failing check; `/health/live` stays 200.
3. `alembic upgrade head` and `downgrade base` both succeed in CI.
4. Logs are JSON with `request_id`/`trace_id`; a test proves configured secrets are redacted.
5. `ruff`, `mypy --strict`, `import-linter`, `pytest` all pass; coverage reported.
6. Invalid configuration fails fast at startup with a readable error.

**Result (2026-12-01):** all six criteria verified — 29 tests (25 unit, 4 integration on
PostgreSQL 17 + pgvector), 85% coverage, ruff/mypy --strict/import-linter clean; Compose
stack verified live (ready 200 → Postgres stopped → 503 with live 200 → recovered 200;
logs JSON with request/trace ids; database password absent from logs; API runs as
non-root). CI (criterion 3 "in CI") runs once the repository is on GitHub.
Deviations: migrations live in `src/verity/db/migrations`; Docker secrets are one file per
setting named like the env variable; `/health/ready` reports status only in production.

## M2 — Identity, credential vault, audit  ✅ completed 2026-12-01
Owner account (server-side CLI), device login with persistent tokens (ADR-0021),
`CredentialVault` with envelope encryption and KEK rotation, hash-chained append-only
audit log, outbox + event bus, `verity-admin`. Design and acceptance criteria:
[milestones/m2-identity-vault-audit.md](milestones/m2-identity-vault-audit.md).
**Result:** all eight acceptance criteria verified (68 tests, 88% coverage; end-to-end on
the Compose stack). Changes from plan: no browser sessions or pairing codes (ADR-0021);
login throttling is per-account in PostgreSQL rather than Redis.

## M3 — Model gateway  ✅ completed 2026-12-01
Canonical message format; **Anthropic adapter** (streaming, tool use, structured
output, prompt caching); local CPU embedding model behind `embed()`; catalog, router
with Claude-model fallback, circuit breaker; `model_usage` and cost reporting. Other
providers deferred (ADR-0015).
**Exit:** adapter contract tests pass (recorded fixtures + opt-in live tests); overload
on the primary model falls back to the secondary model.
**Result:** done — see [milestones/m3-model-gateway.md](milestones/m3-model-gateway.md).
Contract fixtures are hand-written from the documented wire format; the live tests exist
but haven't run yet (no API key). Embedding model: bge-small-en-v1.5 (ADR-0015
amendment). Batches API deferred to JS-1.

## M4 — Conversations and basic chat  ✅ completed 2026-12-01
Conversations/messages, context window assembly, SSE streaming, a minimal orchestrator
with no tools, and the **`verity` CLI** (login/pair, chat with streaming, list
conversations). **Exit:** chat with Claude from the CLI against the VPS, history
persisted, cancel works.
**Result:** done locally — see [milestones/m4-conversations-chat.md](milestones/m4-conversations-chat.md).
Runs execute in the API process until M5. A real Claude answer and the VPS run are pending
the owner's API key; there is no pairing step (ADR-0021: `verity login`).

## M5 — Execution engine, tools, permissions  ✅ completed 2026-12-01
Runs/steps state machine, worker process, leases/heartbeats, retries, budgets,
cancellation; tool registry + executor; policy engine, approvals, resume; taint
tracking; a couple of built-in harmless tools (time, calculator) and a test-only
side-effecting tool. **Exit:** approval suspend/resume survives a worker restart;
duplicate execution prevented by idempotency key (tested by killing a worker mid-step).
**Result:** done — see [milestones/m5-execution-tools-permissions.md](milestones/m5-execution-tools-permissions.md).
The runs table is the queue (ADR-0022); worker kills are emulated in-process.

## M6 — Skill framework + Job Search (JS-1, JS-2)
Platform: `verity.sdk` v0.1, manifest schema, loader via entry points, lifecycle,
contract tests, `ctx.storage`, skill-owned schemas (ADR-0018), skill actions
(ADR-0019), minimal versioned **candidate profile** store (first slice of profile
memory), `web.fetch` tool (ADR-0020), `web_search` integration, intent classifier v1.
Job Search JS-1 and JS-2 as defined in
[skills/job-search/design.md §13](skills/job-search/design.md#13-build-plan-milestones):
ATS adapters, company registry, extraction, date verification, dedupe, evaluation,
storage, interactive actions and CLI; then JSON-LD career pages and search-engine
discovery. **Exit:** see JS-1/JS-2 exit criteria; every adapter verified live.

## M7 — Integration framework + Microsoft Graph
OAuth framework, token refresh with locking, connection status/health, error taxonomy;
Microsoft Graph: To Do → Calendar → Mail (read) → Mail (send, with approval) →
OneDrive → OneNote, using a personal Microsoft account (`/consumers`). Job Search
gains optional "add follow-up to To Do" via the `tasks` capability **without changes to
the skill's provider code** (proves the capability boundary). Job Search **JS-3**:
HTML report and idempotent Outlook delivery. **Exit:** revoked/expired tokens degrade
gracefully; scopes requested incrementally.

## M8 — Workflows and automations
Moved ahead of Memory so the daily job email arrives sooner. Workflow definitions
compiled to plans; scheduler as a periodic job on the PostgreSQL queue (ADR-0007) with
misfire handling; unattended policy profile; kill switch; `notifications` module with
an in-app inbox (push arrives with M10). Job Search **JS-4**: `Daily Job Discovery` at
08:00 Asia/Kolkata. **Exit:** seven consecutive daily runs produce correct reports (or
correctly send nothing); a failed email step retries without repeating discovery.

## M9 — Memory and knowledge
Embedding spaces, full memory model (the M6 profile store becomes profile memory),
extraction + consolidation jobs, hybrid retrieval, OneNote/OneDrive indexing as
knowledge sources, user memory endpoints.
**Exit:** retrieval evaluation set with measured recall@k; delete removes embeddings.

## M10 — Android app (chat + voice)
Separate repository (ADR-0016). Kotlin + Jetpack Compose; device pairing; chat with
SSE streaming; approvals inbox with FCM push; turn-based voice using Android on-device
speech recognition and TTS (backend sees text), with interruption cancelling the
output stream. **Exit:** spoken question on the phone → spoken answer with a tool call
in between; an approval push can be approved from the lock-screen notification flow.

## M11 — Skill expansion and MCP
Research Assistant (reusing `web_search` + `web.fetch`), Calendar Assistant,
Email Assistant, Knowledge Manager, Maps Assistant, Task Manager, Document Assistant —
each with its own design note; MCP client integration.

## M12 — Server-side and realtime voice
Server STT/TTS providers and realtime audio over WebSocket behind `VoiceSession`,
barge-in, tool calls mid-session. Requires choosing an audio provider (Claude does not
provide speech APIs) — separate ADR.

## Continuous throughout
Docs and ADRs updated per milestone; evaluation harness for agent behaviour (fixed
prompts → expected tool calls) introduced in M5 and grown with each skill.
