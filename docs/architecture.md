# Verity Architecture

Status: **Draft for review** · Version 0.1 · 2026-12-01

## 1. Purpose and scope

Verity is a self-hosted, extensible, multimodal personal agent platform. It executes
user requests by composing **skills**, which act on the world only through
**tools**, which reach external systems only through **integrations**. Every external
effect passes through one authorization point.

This document describes the target architecture. The roadmap explains the order it is
built in; most of it does not exist in the first milestones.

### 1.1 Quality goals (in priority order)

1. **Safety of external actions.** No email is sent, file deleted or event created
   without passing policy, and where required, explicit approval.
2. **Extensibility.** A new skill, integration or model provider can be added without
   changing the core.
3. **Degraded operation.** Losing one provider, integration or skill does not take
   down the platform.
4. **Recoverability.** Long-running work survives restarts, can be retried and cancelled.
5. **Operability by one person.** One `docker compose up`, few moving parts.

### 1.2 Non-goals (for now)

- Multi-tenant SaaS hosting.
- Running untrusted third-party Python code in-process (see ADR-0004).
- Microservices, a service mesh or Kafka-class infrastructure.
- Fine-tuning or hosting models (Ollama covers local inference).

## 2. Core vocabulary

These terms are used precisely throughout the design. Most boundary problems in agent
platforms come from blurring them.

| Term | Definition | Example |
|------|-----------|---------|
| **Integration** | A connector to an external provider. It owns authentication, the API client, rate limits and error mapping. It knows nothing about intent. | `microsoft_graph`, `google_maps`, `brave_search` |
| **Connection** | A user's authenticated instance of an integration (account, granted scopes, status). | "me@example.com via microsoft_graph" |
| **Capability** | A provider-neutral interface that integrations implement. | `email`, `calendar`, `tasks`, `files`, `geo`, `web_search` |
| **Tool** | A single typed action exposed to the agent and executed by the Tool Executor. It has a JSON schema, a risk class and an idempotency rule. Tools are written against capabilities, not providers. | `email.search`, `email.send`, `calendar.create_event` |
| **Skill** | A versioned unit of behaviour: instructions, procedures and optional code that solve a class of user goals using declared tools. Skills never call providers directly. | `task_manager`, `job_search`, `research` |
| **Run** | One execution of the agent in response to a trigger (a message, an automation, a webhook). It contains steps. | "reply to user message #42" |
| **Step** | One unit of a run: a model call, a tool invocation, a skill invocation, an approval wait. | `tool:email.search` |
| **Workflow** | A saved, parameterized step graph. | "Weekly job digest" |
| **Automation** | A trigger (schedule or event) bound to a workflow or prompt. | "Every Monday 08:00, run Weekly job digest" |

Layering rule: **Skill → Tool → Capability → Integration → Provider API.** Arrows
never point backwards and never skip a layer.

## 3. System context

```mermaid
flowchart LR
  user([User]) -- text / voice --> clients
  subgraph clients [Clients — independent of backend]
    web[Web UI]
    cli[CLI]
    mobile[Mobile / voice client]
  end
  clients -- HTTPS REST + SSE / WebSocket --> verity[(Verity)]
  verity --> llm[AI providers<br/>Anthropic · OpenAI · Gemini · Ollama]
  verity --> ms[Microsoft Graph<br/>Mail · Calendar · To Do · OneNote · OneDrive]
  verity --> ext[Other providers<br/>maps · web search · GitHub · job boards]
  verity --> mcp[MCP servers<br/>out-of-process tools]
  verity --> audio[STT / TTS providers]
```

## 4. Runtime topology

A modular monolith deployed as a small set of processes from **one codebase and one
image**:

```mermaid
flowchart TB
  subgraph compose [docker compose]
    api[api<br/>FastAPI · uvicorn]
    caddy[caddy<br/>TLS reverse proxy]
    worker[worker<br/>Procrastinate jobs + scheduler tick]
    pg[(PostgreSQL + pgvector<br/>+ job queue)]
    redis[(Redis)]
    otel[otel-collector<br/>optional]
  end
  caddy --> api
  api --> pg
  api --> redis
  worker --> pg
  worker --> redis
  api -. OTLP .-> otel
  worker -. OTLP .-> otel
```

- **api** — HTTP, streaming, OAuth callbacks. Short interactive runs execute here
  (in-process async task) so chat latency doesn't depend on queue latency.
- **worker** — runs jobs from the PostgreSQL queue (Procrastinate, ADR-0007):
  long-running runs, resumed runs (after approval), indexing, memory consolidation,
  retries. A once-a-minute periodic job evaluates automation triggers (single instance
  via queueing lock), so there is no separate scheduler process.
- **PostgreSQL** is the system of record, including run state and the job queue.
  **Redis** holds only reconstructible data: cache, rate-limit counters, pub/sub
  fan-out of run events. Losing Redis loses no committed work (ADR-0011).

## 5. Module dependency diagram

Each box is a Python package under `src/verity/` with a public interface
(`__init__.py` exports, typed protocols) and private internals. Arrows mean
"may import / call". The graph is acyclic and enforced in CI with `import-linter`
(ADR-0002).

```mermaid
flowchart TB
  classDef edge fill:#eef,stroke:#88a
  classDef app fill:#efe,stroke:#8a8
  classDef plat fill:#fff,stroke:#999
  classDef found fill:#f5f5f5,stroke:#bbb

  api[api<br/>HTTP / SSE / WS]:::edge
  voice[voice]:::edge
  workers[workers<br/>job entrypoints]:::edge

  orchestration[orchestration<br/>Orchestrator · Planner · Intent]:::app
  execution[execution<br/>Execution Engine · Runs]:::app
  workflows[workflows<br/>Workflows · Automation Scheduler]:::app

  conversations[conversations]:::plat
  memory[memory]:::plat
  knowledge[knowledge<br/>Context Retrieval]:::plat
  skills[skills<br/>Registry · Loader · Runtime]:::plat
  tools[tools<br/>Registry · Executor]:::plat
  permissions[permissions<br/>Policy · Approvals]:::plat
  integrations[integrations<br/>Manager · OAuth · Capabilities]:::plat
  llm[llm<br/>Model Gateway · Router]:::plat
  identity[identity<br/>Users · Auth]:::plat
  credentials[credentials<br/>Vault]:::plat

  sdk[sdk<br/>public plugin contracts]:::found
  events[events<br/>Event Bus · Outbox]:::found
  observability[observability<br/>Logs · Traces · Audit]:::found
  db[db]:::found
  kernel[kernel<br/>ids · errors · clock · types]:::found
  config[config]:::found

  api --> orchestration & conversations & workflows & memory & knowledge & skills & tools & permissions & integrations & identity & llm
  voice --> orchestration & conversations
  workers --> execution & workflows & knowledge & memory

  orchestration --> execution & conversations & memory & knowledge & skills & llm
  workflows --> execution
  execution --> tools & skills & llm & permissions
  skills --> tools & sdk
  tools --> permissions & integrations & sdk
  memory --> llm
  knowledge --> llm & integrations
  integrations --> credentials & sdk
  permissions --> identity
  credentials --> kernel

  plugins[[skill & integration packages<br/>skills/* · integrations/*]] --> sdk
```

Not drawn for readability: every package may depend on the foundation layer
(`kernel`, `config`, `db`, `events`, `observability`). Foundation packages depend on
nothing above them.

### 5.1 Boundary rules (enforced)

1. Plugin packages (`skills/*`, `integrations/*`) may import **only** `verity.sdk`.
   They get everything else through injected context objects.
2. Only `integrations` may touch `credentials`. Skills and tools never see a token.
3. Only `tools` (Tool Executor) may invoke a capability implementation, and it does so
   only after `permissions` has authorized the call.
4. Only `llm` may import provider SDKs (`anthropic`, `openai`, `google-genai`, `ollama`).
5. `api` holds transport DTOs and HTTP concerns only; no business rules.
6. Cross-module communication happens through public interfaces or domain events,
   never another module's ORM models or tables.

## 6. Module responsibilities

The 17 modules in the master instructions map to packages as follows. Several are
deliberately **components inside one package** rather than separate subsystems; see
[design-review.md §2](design-review.md#2-unnecessary-complexity-and-how-it-is-contained).

| Module (spec) | Package | Responsibility | Key interface |
|---|---|---|---|
| Agent Orchestrator | `orchestration` | Turns a trigger into a run: assembles context, picks skill(s), delegates to the Execution Engine, streams output. | `Orchestrator.handle(trigger) -> RunHandle` |
| Intent Classifier | `orchestration.intent` | Cheap first-pass routing: which skills are candidates, whether the request is conversational, operational or ambiguous. Rules + embeddings first; an LLM call only when needed. | `IntentClassifier.classify(msg, ctx) -> IntentResult` |
| Planning Engine | `orchestration.planning` | Produces a `Plan` (step graph) for multi-step goals; most turns use the trivial plan "single agent loop". | `Planner.plan(goal, ctx) -> Plan` |
| Execution Engine | `execution` | Durable state machine over runs and steps: persistence, retries, timeouts, cancellation, approval pauses, budget enforcement. | `ExecutionEngine.start/resume/cancel` |
| Conversation Manager | `conversations` | Conversations, messages (multipart: text, audio, attachments, tool calls), context-window assembly and summarization. Same path for text and voice. | `ConversationService` |
| Model Gateway & Router | `llm` | Provider-neutral API for chat, streaming, structured output, embeddings; capability discovery; routing by requirements, cost, latency, health; fallback; usage tracking. | `ModelGateway`, `ModelRouter` |
| Skills Registry & Loader | `skills` | Discover skill packages (entry points), validate manifests, check declared dependencies, manage lifecycle, expose skills to the orchestrator. | `SkillRegistry`, `SkillRuntime` |
| Tool Registry & Executor | `tools` | Register tool definitions, validate arguments, authorize, enforce idempotency, timeouts and rate limits, bind to capability implementations, record invocations. | `ToolExecutor.invoke(call, ctx)` |
| Permission & Approval Manager | `permissions` | Policy evaluation (allow / require approval / deny), approval requests and decisions, grants with scope and expiry. | `PolicyEngine.evaluate`, `ApprovalService` |
| Memory Manager | `memory` | Profile, episodic, semantic, procedural memory: write, consolidate, edit, delete. Working memory is run-scoped and lives in `execution`. | `MemoryService` |
| Context Retrieval Engine | `knowledge` | Hybrid retrieval (vector + full-text + metadata + recency/importance) over memory and external knowledge; indexing of external sources. | `Retriever.retrieve(query, scope)` |
| Workflow Engine | `workflows` | Store and version workflow definitions; compile them to plans for the Execution Engine. | `WorkflowService` |
| Automation Scheduler | `workflows.scheduler` | Cron, interval and event triggers; misfire handling; enqueue runs. | `Scheduler` |
| Event Bus | `events` | Typed domain events; in-process dispatch plus transactional outbox for durable consumers. | `EventBus.publish`, `@subscribe` |
| Integration Manager | `integrations` | Integration catalogue, connections, OAuth flows, token refresh, health and connection status, capability binding. | `IntegrationManager` |
| Authentication & Credential Manager | `identity` + `credentials` | User auth (sessions, API tokens) is `identity`; secret storage with envelope encryption is `credentials`. Split because they have different callers and threat models. | `AuthService`, `CredentialVault` |
| Notifications *(added)* | `notifications` | Push to the Android app (FCM) and CLI-visible inbox: approval requests, automation results, job digests. A tool (`notify.send`) for skills; a channel for the platform. | `Notifier.send(user, notification)` |
| Observability & Audit | `observability` | Structured logging, OpenTelemetry traces and metrics, append-only audit log. | `get_logger`, `tracer`, `AuditLog.record` |

## 7. Key flows

### 7.1 Text message → response (interactive)

```mermaid
sequenceDiagram
  participant C as Client
  participant A as api
  participant O as Orchestrator
  participant E as Execution Engine
  participant G as Model Gateway
  participant T as Tool Executor
  participant P as Policy Engine
  participant I as Integration

  C->>A: POST /v1/conversations/{id}/messages
  A->>O: handle(MessageTrigger)
  O->>O: classify intent, retrieve context, select skills
  O->>E: start(run)
  A-->>C: 202 {run_id} (client opens SSE stream)
  loop agent loop (bounded by budget)
    E->>G: chat(stream=true, tools=allowed tools)
    G-->>E: deltas / tool calls
    E-->>C: run events via SSE
    E->>T: invoke(tool_call)
    T->>P: evaluate(subject, tool, args, taint)
    alt allow
      T->>I: capability call (credentials injected by integration)
      I-->>T: result (marked untrusted)
    else require approval
      T-->>E: suspend (step = waiting_approval)
      E-->>C: approval.requested event
    else deny
      T-->>E: error result returned to model
    end
  end
  E->>O: completed
  O->>O: persist assistant message, emit events (memory extraction is async)
```

### 7.2 Approval and resume

1. The step is persisted with status `waiting_approval`; the run becomes `suspended`
   and releases its worker/task. Nothing is held in memory.
2. The user approves or rejects (API, or later a push notification).
3. `ApprovalDecided` event → the Execution Engine enqueues `resume(run_id)` on a worker.
4. On resume the executor re-validates (the policy may have changed, the args are
   checked against the approved args hash) and executes with the step's idempotency key.

### 7.3 Automation

Periodic scheduler job (worker) → trigger due → creates a run with `trigger_kind = automation` → worker
executes the workflow's plan. Automations run under the owning user's identity with the
**automation's** policy profile, which by default requires approval for any write tool
(an unattended run cannot have been "seen" by the user).

### 7.4 Voice

Voice is a transport, not a separate agent. Clients are a CLI and an **Android app**
(chat + voice). Phase 1 uses Android's on-device speech recognition and text-to-speech,
so the app sends text and receives streamed text — no server-side audio provider needed
and the backend voice path is identical to chat. Server-side STT/TTS and realtime audio
come later behind the `VoiceSession` port.

 The voice gateway converts audio to
transcript segments (STT), feeds them to the same `Orchestrator.handle`, and converts
streamed text deltas to audio (TTS). Barge-in cancels the current run's output stream
(and optionally the run). Phase 1 is turn-based transcription; phase 2 adds realtime
provider sessions behind the same `VoiceSession` interface.

## 8. Skills architecture

Skills are Python distributions in a uv workspace (`skills/<name>/`), discovered via the
`verity.skills` entry-point group. Each ships a manifest:

```yaml
# skills/job_search/skill.yaml
id: job_search
version: 0.1.0               # semver; the registry records installed versions
sdk: ">=0.1,<0.2"            # compatible SDK range
name: Job Search
description: Find, de-duplicate, score and track job postings against the user's preferences.
entrypoint: verity_skill_job_search:JobSearchSkill
config:  { $ref: schemas/config.json }   # target roles, locations, remote, seniority, exclusions
inputs:  { $ref: schemas/input.json }
outputs: { $ref: schemas/output.json }
tools:                        # tools the skill may request; anything else is refused
  required: [jobs.search, jobs.get]
  optional: [web.search, web.fetch, tasks.create, notify.send]
capabilities: [job_listings]  # must be provided by at least one active connection
storage: [saved_jobs, seen_jobs, applications]   # skill-scoped collections (see below)
permissions:                  # requested defaults; user policy can tighten
  jobs.search: allow
  tasks.create: allow
limits:
  max_steps: 30
  max_tool_calls: 40
  timeout_s: 300
  max_cost_usd: 0.50
models:
  requires: [tool_use, structured_output]   # router constraints, not a provider name
```

Lifecycle: `discovered → validated → installed → enabled ⇄ disabled → (upgraded) →
uninstalled`. A skill whose required capabilities have no healthy connection is
`enabled` but **unavailable**; the orchestrator excludes it and can tell the user why.

Two implementation styles, same contract:

- **Declarative skill** — instructions + tool allow-list; executed by the generic agent
  loop. Most skills start here.
- **Programmatic skill** — implements `Skill.run(ctx, input)`, using
  `ctx.tools.invoke(...)`, `ctx.llm.chat(...)`, `ctx.memory`, `ctx.events`. Used for
  deterministic pipelines (e.g. job search de-duplication and scoring).

`SkillContext` is the only object a skill receives. It is scoped: the tool client
exposes only the manifest's tools, and every call carries the run/step identity for
auditing.

**Skill-owned data.** Skills often need their own durable state (Job Search: postings
already seen, saved jobs, application status). Skills get `ctx.storage`, a
skill-scoped document store (collections declared in the manifest, JSON documents with
schema validation and indexed keys) backed by a platform table. Skills never create
their own tables or migrations; dropping a skill can drop its data cleanly.

## 9. Integration architecture

```
integrations/microsoft_graph/
  integration.yaml     # id, auth type (oauth2), scopes per capability, rate limits
  auth.py              # OAuth config (authority, scopes) — uses the platform OAuth flow
  client.py            # Graph HTTP client (httpx), retries, throttling (429/Retry-After)
  capabilities/
    email.py           # implements sdk.capabilities.EmailCapability
    calendar.py        # CalendarCapability
    tasks.py           # TasksCapability (To Do)
    notes.py           # NotesCapability (OneNote)
    files.py           # FilesCapability (OneDrive)
```

- The platform owns the OAuth 2.0 authorization-code + PKCE flow, state/nonce
  handling, token storage and refresh (with a per-connection lock so concurrent runs
  don't race refreshes). The integration supplies endpoints, scopes and client
  construction.
- **Incremental consent**: scopes are requested per capability when first enabled,
  not all up front.
- Microsoft Graph targets a **personal Microsoft account**: Entra app registered for
  "personal Microsoft accounts only", authority `https://login.microsoftonline.com/consumers`.
- Connection status: `pending | active | degraded | expired | revoked | error`, with
  last error and last successful call. Status changes emit events.
- Errors are mapped to a small SDK taxonomy (`AuthExpired`, `PermissionDenied`,
  `NotFound`, `RateLimited(retry_after)`, `Transient`, `Permanent`) so the Execution
  Engine can decide retry vs. fail without provider knowledge.
- **MCP**: an `mcp` integration hosts MCP client sessions (stdio or streamable HTTP).
  MCP tools are registered into the Tool Registry under a namespace
  (`mcp.<server>.<tool>`) with a conservative default risk class (`external_write`)
  unless the user reclassifies them. They go through the same executor and policy.

## 10. AI provider architecture

- `llm.gateway.ModelGateway` exposes `chat`, `stream`, `structured`, `embed`.
- `llm.providers.{anthropic,openai,google,ollama}` are thin adapters to a canonical
  message format (multipart content, tool calls, tool results, reasoning blocks where
  supported). Provider SDKs are imported only there.
- `llm.catalog` holds a model capability record per model: context window, tool use,
  vision, audio, structured output mode, embeddings dimension, prices, typical latency.
  Seeded from config and refreshed from provider listing APIs where available.
- `llm.router` picks a model from a **requirement profile**
  (`{capabilities, min_context, max_cost, latency_class, privacy: local_only?}`) and an
  ordered preference list in config. It skips providers whose circuit breaker is open
  and falls back down the list. Fallback across providers is allowed only between
  models that satisfy the same profile.
- Every call records a `model_usage` row (tokens, cost, latency, provider, run/step).
- API keys are stored in the credential vault (`verity-admin set-api-key anthropic`), not
  in environment variables. A daily cost limit (`llm.daily_cost_limit_usd`) is checked
  before every call. Consumer subscriptions (Claude.ai, ChatGPT Plus) are not API
  access and are not supported.
- **Initial provider: Anthropic Claude only** (ADR-0015). The gateway interface stays
  provider-neutral; OpenAI, Gemini and Ollama adapters are deferred, not designed out.
  "Fallback" initially means falling back between Claude models (e.g. a larger model →
  a smaller one on overload); a full Anthropic outage degrades the platform to
  non-model features (task lists, approvals, browsing history and memory).
- **Embeddings**: Anthropic offers no embeddings API. Embeddings are produced by a
  small local model running on the VPS CPU (ADR-0015), behind the same `embed()` call.

## 11. Memory and knowledge

| Category | What it holds | Written by | Lifetime |
|---|---|---|---|
| Profile | Stable structured facts and preferences ("home city", "preferred job titles") | Explicit user statements, confirmed extractions | Until edited |
| Episodic | What happened: conversation and run summaries, with time and participants | Post-run consolidation job | Decays in ranking, retained |
| Semantic | Distilled facts and knowledge about the user's world | Consolidation (dedupe/merge with episodic) | Until contradicted/edited |
| Procedural | How the user likes things done: learned procedures, corrections, skill preferences | Consolidation of feedback and corrections | Until edited |
| Working | Scratch state of the current run: plan, intermediate results | Execution Engine | Run lifetime (persisted with the run for recovery) |

- External knowledge (OneNote, OneDrive documents, web pages) is indexed into
  `knowledge` tables, **not** memory. It is retrievable, attributable to its source,
  re-synced or dropped with its source, and never promoted to memory without an explicit
  user action or a confirmed extraction.
- Retrieval = vector similarity (pgvector HNSW) ∪ full-text (`tsvector`) → reciprocal
  rank fusion → re-weighting by recency, importance and source trust → metadata filters
  applied in SQL before ranking.
- Memory writes from extraction carry `confidence` and `source` (message/run ids). Low
  confidence items are held as `proposed` until confirmed or reinforced.
- Users can list, edit, delete and export every memory item; deletion is hard delete of
  content and embeddings with an audit entry that records the fact of deletion only.

## 12. Execution model

All work is a **run** composed of **steps**, persisted in PostgreSQL:

```
run:   queued → running ⇄ suspended → completed | failed | cancelled
step:  pending → running → succeeded | failed | skipped | cancelled
                     ↘ waiting_approval → (approved) running | (rejected) failed
```

- Skill-owned data: simple skills use `ctx.storage`; skills with relational needs may
  own a schema (ADR-0018, proposed). Skills expose typed actions registered as tools
  (ADR-0019, proposed).
- Plans, workflows and automations all compile to the same step graph — there is one
  engine (ADR-0006).
- Each step has `attempt`, `max_attempts`, backoff policy, timeout and an
  `idempotency_key = hash(run_id, step_key, args)`. Side-effecting tools must accept
  and honour the key (stored in `tool_invocations` with a unique constraint, plus the
  provider's own idempotency mechanism when it has one).
- Cancellation is cooperative: a cancel flag in Postgres (and a Redis pub/sub nudge);
  steps check it between awaits and model streams are closed.
- Budgets (steps, tool calls, tokens, cost, wall time) are enforced by the engine, not
  by prompts.
- Run events (`run.started`, `message.delta`, `tool.called`, `approval.requested`, …)
  are published to Redis pub/sub for live streaming and a compact subset persisted in
  `run_events` for replay after reconnect.

## 13. Cross-cutting concerns

- **Configuration**: `pydantic-settings`, layered `defaults → config file (TOML) →
  environment`. Secrets are never in config files; bootstrap secrets (DB URL, vault KEK)
  come from env or Docker secrets files.
- **Dependency injection**: an explicit composition root (`verity.app.container`)
  builds services at startup; FastAPI `Depends` resolves request-scoped pieces (DB
  session, current user). No global singletons in module code; no DI framework
  initially.
- **Persistence**: SQLAlchemy 2 async (psycopg 3, shared with the job queue), one Unit of Work per request/step,
  repositories per aggregate inside each module. Alembic migrations (in
  `verity/db/migrations`, shipped with the package) in one linear history; module tables are prefixed only by convention, not schema, to keep
  migrations simple.
- **Logging**: `structlog` JSON with `trace_id`, `span_id`, `run_id`, `user_id`
  bound via contextvars. Secrets and message content are redacted by processor allow-list.
- **Tracing**: OpenTelemetry for FastAPI, SQLAlchemy, httpx, Redis, Procrastinate jobs; manual
  spans for model calls and tool invocations following GenAI semantic conventions.
- **Audit**: separate append-only table (no UPDATE/DELETE grant for the app role),
  hash-chained rows for tamper evidence. Covers auth events, credential use, policy
  decisions, approvals, external side effects, memory deletion, config changes.
- **Errors**: domain errors in `kernel.errors` mapped to RFC 9457 problem details at
  the API edge.

## 14. Availability and degradation

| Failure | Behaviour |
|---|---|
| A model provider down | Circuit breaker opens; router falls back to the next model meeting the profile; if none, the run fails with a clear message. Local Ollama can be configured as last resort. |
| An integration down / token expired | Connection marked `degraded`/`expired`; dependent skills become unavailable with a reason; other skills unaffected. |
| A skill fails to load | Logged and marked `error` in the registry; platform starts without it. |
| Redis down | Jobs keep running (queue is in PostgreSQL); live streaming falls back to polling `run_events`; rate limiting falls back to conservative in-process limits. |
| Worker crash mid-step | Heartbeat timeout → step re-queued; idempotency key prevents duplicate side effects. |
| PostgreSQL down | Platform is unavailable (it is the system of record); health reports it. |

## 15. Related documents

- [repository-structure.md](repository-structure.md) · [domain-model.md](domain-model.md) ·
  [database-schema.md](database-schema.md) · [api-contracts.md](api-contracts.md) ·
  [security-model.md](security-model.md) · [roadmap.md](roadmap.md) ·
  [design-review.md](design-review.md) · [adr/](adr/)
