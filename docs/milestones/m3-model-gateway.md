# M3 — Model gateway

Status: **Done** · 2026-12-01 (results in roadmap.md)

## Scope

`verity.llm`: canonical message format, Anthropic adapter, routing with fallback and
circuit breakers, usage/cost records with a daily budget, local CPU embeddings. Only the
Anthropic provider is implemented (ADR-0015).

## Design

| Piece | Where | Notes |
|---|---|---|
| Canonical types | `llm/types.py` | `Message` of parts: text (optional cache breakpoint), image, tool call, tool result, `ProviderPart`. `ChatRequest` carries system, tools, effort, output schema, caching. |
| Adapter | `llm/providers/anthropic.py` | Official SDK, always streaming, `get_final_message()` for the result. Thinking / redacted thinking / server-tool blocks are kept as `ProviderPart` and replayed unchanged. No sampling parameters (current models reject them). |
| Structured output | `ModelGateway.structured()` | Pydantic schema → `output_config.format` (SDK `transform_schema`), then validated again locally. Refusal and truncation raise typed errors. |
| Prompt caching | request flag | Automatic top-level `cache_control` by default; per-part breakpoints for stable prefixes (e.g. profile + rubric). |
| Routing | `llm/router.py` | Named profiles → ordered model lists (`fast`: Haiku 5.5 → Sonnet 5.5; `balanced`; `deep`). An explicit model disables fallback. |
| Fallback | gateway | Only for unavailability (429/529/5xx/timeout/network) and unknown model ids; never for auth, billing or bad requests; never after text has been streamed. |
| Circuit breaker | per model, in process | Opens after 3 consecutive unavailability errors for 60 s, then half-open. |
| Usage | `model_usage` table | One row per attempt (including failures): tokens incl. cache read/write, cost, latency, outcome, request id, purpose, run/step ids (FKs in M5). Written in its own transaction. |
| Cost | `llm/catalog.py` | List prices; Haiku 5.5's long-prompt tier (>100K) and cache prices included. Estimates — the Console bill is authoritative. |
| Budget | gateway | `llm.daily_cost_limit_usd` (default $1.00, UTC day) checked before every call. |
| Embeddings | `llm/embeddings.py` | fastembed/ONNX, `BAAI/bge-small-en-v1.5` (384 dims), lazy load, serialised calls, model files on a volume. |
| Untrusted content | `llm/untrusted.py` | Nonce-delimited blocks + a standard notice for system prompts (security-model §6.2). |
| API key | credential vault | `verity-admin set-api-key anthropic`; read once per process (audited), re-read after a 401. |
| HTTP | `GET /v1/models`, `GET /v1/usage` | Read-only. Routing and keys are configured on the server, not over HTTP. |

## Decisions and deviations

- **Provider key and routing are not settable over HTTP** (api-contracts planned
  `PUT /v1/models/routing` and `PUT …/credentials`). Same reasoning as ADR-0021: secrets
  and spend-affecting settings are changed on the server. Routing lives in config.
- **Embedding model chosen**: bge-small-en-v1.5 — see the ADR-0015 amendment.
- **SQLAlchemy stays < 2.1** (from M2) so DB tracing works.

## Acceptance criteria → evidence

1. Adapter contract tests: `tests/llm/test_anthropic_adapter.py` — request translation,
   streaming, tool use + thinking replay, structured output, refusal, error mapping
   (8 statuses + mid-stream error), key reload. Fixtures are **hand-written from the
   documented wire format**, not captured traffic.
2. Opt-in live tests: `tests/live/` (`ANTHROPIC_API_KEY=… uv run pytest -m live`) —
   streaming, structured output, tool round trip, cache hit. **Not yet run** (no key).
3. Overload falls back: unit (`test_falls_back_when_primary_is_overloaded`) and
   integration through the real adapter + PostgreSQL (`test_fallback_and_usage_are_persisted`).
4. Breaker, budget, cost, structured-output failures: `tests/llm/test_gateway.py`,
   `tests/integration/test_llm.py`.
5. End to end on Compose: key stored via CLI, `llm-ping` reaches api.anthropic.com
   (invalid key → mapped 401, no fallback, key absent from logs), embeddings downloaded
   and computed in the container.

## Not done (later milestones)

- Message Batches API (50 % cheaper; needed by the Job Search cost plan) — JS-1.
- Catalog refresh from the Models API; token counting before calls.
- Persisting embeddings (`embedding_spaces`, `embeddings`) — M9 memory/knowledge.
- Streaming to clients (SSE, ADR-0013) — M4.
- Per-run budgets — M5 execution engine. The budget day is UTC, not IST.
