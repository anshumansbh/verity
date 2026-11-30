# Design Review: Risks, Complexity and Boundaries

Status: **Draft for review**

## 1. Architectural risks

| # | Risk | Impact | Mitigation in this design |
|---|---|---|---|
| R1 | **Prompt injection** through email, web, documents, MCP leading to unwanted actions or data exfiltration | High | Taint tracking + policy escalation, least-privilege tool sets, code-rendered approvals, quarantined processing (security-model §6). Residual risk accepted for *read* actions on tainted runs. |
| R2 | ~~**Celery with async code.**~~ Resolved: PostgreSQL queue (ADR-0007).  Celery tasks are synchronous; running asyncio inside them (`asyncio.run` per task) works but loses connection reuse, complicates cancellation and OTel context, and Celery's own async support is not mature. | Medium | Execution Engine depends on a `JobDispatcher` port; durable state is in Postgres, so the queue is only a wake-up mechanism and can be swapped. Decision requested — ADR-0007. |
| R3 | **Scope.** 17 modules × 8 skills × 5 integrations × 4 providers × voice is years of work for one developer. | High | Roadmap proves contracts with one skill and one integration before breadth; modules are introduced only in the milestone that first needs them. |
| R4 | **Provider API drift** (tool-calling formats, structured output modes, reasoning blocks differ and change) | Medium | Canonical message format, thin adapters, contract tests with recorded fixtures per provider. |
| R5 | **Embedding model changes** invalidate vectors; pgvector indexes need fixed dimensions | Medium | Embedding spaces + per-space partial expression indexes; background re-embed (database-schema §M9). |
| R6 | **Duplicate side effects** on retry/crash (double-sent email) | High | Idempotency keys with unique constraint, provider idempotency where available, step leases. Graph mail has no native idempotency key → record "sent" before ack and never auto-retry `external_communication` after an ambiguous failure; ask the user instead. |
| R7 | **Microsoft Graph OAuth setup** requires an Entra app registration; personal vs. work accounts differ (`/consumers` vs `/organizations`); some APIs (OneNote) have tighter throttling | Medium | Document the setup; make the authority configurable; per-integration rate limiter. |
| R8 | **Cost runaway** from loops or automations | Medium | Engine-enforced budgets, daily ceilings, kill switch. |
| R9 | **Memory quality** — wrong or stale facts degrade every interaction | Medium | `proposed` status, confidence, supersession, user editing, evaluation set. |
| R10 | **Plugin trust** — in-process skills can do anything Python can | Medium | Only first-party code in-process; third-party via MCP out-of-process (ADR-0004). |
| R11 | **Single point of failure: PostgreSQL** | Low (self-hosted, accepted) | Backups documented; health reporting. |
| R12 | **Single model provider.** With Claude only, an Anthropic outage stops all model-driven features; the spec's "usable when a provider is unavailable" holds only partly. | Medium | Model fallback within Claude; non-model features stay up; adding a second adapter is isolated work (ADR-0015). |
| R13 | **Internet-exposed VPS** holding tokens to the owner's mailbox and files | High | Only Caddy on 443, strong auth, rate limiting, fail-closed defaults, firewall, unattended upgrades, encrypted offsite backups (ADR-0017). |
| R14 | **Job board terms and fragility** — scraping breaks and may breach terms | Medium | Only official/public APIs; sources isolated behind `job_listings` capability. |

## 2. Unnecessary complexity and how it is contained

The master instructions list modules that, implemented literally as separate
subsystems, would add moving parts without proportional value. The design keeps them as
**separate interfaces** (so they can grow) but not separate infrastructure:

1. **Intent Classifier as a separate LLM call on every turn.** Adds latency and cost to
   every message. Proposed: a component of `orchestration` that uses rules and
   embedding similarity against skill descriptions first, and lets the main model pick
   among the candidate skills' tools; an extra LLM classification only when ambiguous.
2. **Planning Engine vs. Workflow Engine vs. Automation Scheduler vs. Execution Engine.**
   Four engines for "run a graph of steps". Proposed (ADR-0006): one Execution Engine
   over one step-graph model; the planner *produces* plans, workflows *store* plans,
   automations *trigger* plans. Most chat turns use a trivial one-node plan.
3. **Event Bus.** No broker. In-process dispatch plus a transactional outbox table for
   durable consumers (ADR-0011). Redis pub/sub only for live streaming fan-out.
4. **Five memory categories as five stores.** One `memory_items` table with a `kind`
   discriminator; working memory lives on the run. Retrieval logic is shared.
5. **Model routing.** Start with ordered preference lists per requirement profile plus
   circuit breakers. Cost/latency-optimizing routing only once usage data exists.
6. **Skills as separate distributions.** Adds packaging overhead, but it is the
   cheapest way to make "independently testable and versioned" and "skills only import
   the SDK" mechanically true. Contained by a uv workspace (one lock, one venv).
7. **DI framework.** Not needed; an explicit composition root is enough.

## 3. Missing boundaries in the original brief (now defined)

1. **Capability layer between tools and integrations.** Without it, "skills must not
   contain provider-specific code" just moves the provider code into tools. Capabilities
   (`email`, `calendar`, `tasks`, …) make To Do and a local task store interchangeable.
2. **Skill vs. tool vs. integration definitions** (architecture §2) — previously
   implicit.
3. **Trust/provenance boundary** for content — required for any injection defense.
4. **Knowledge vs. memory** — made concrete as separate tables and a promotion rule.
5. **Identity vs. credentials** — the spec's "Authentication and Credential Manager"
   mixes user authentication with third-party secret storage; split into two modules.
6. **Public SDK boundary** (`verity.sdk`) — the only surface plugins may depend on,
   versioned separately from internals.
7. **Run as the unit of work** — ties together conversations, tools, approvals, usage,
   audit and cancellation; missing from the module list.
8. **Unattended vs. interactive execution** — automations need a different policy
   profile from chat.
9. **Blob storage** for audio, images and uploads — not in the brief; local volume
   first behind a `BlobStore` port.

## 4. Open questions for the reviewer

**Resolved 2026-12-01:** single user (ADR-0012 accepted) · first skill Job Search ·
personal Microsoft account · clients CLI + Android with chat and voice (ADR-0016) ·
Claude as the only model provider (ADR-0015) · deployment on own VPS (ADR-0017).

Still open:

Background queue resolved: PostgreSQL queue (ADR-0007). Job Search decisions are in
[skills/job-search/design.md §14](skills/job-search/design.md#14-open-decisions-for-the-owner).

1. ~~VPS size~~ — resolved: Hostinger KVM VPS, 4 GB RAM.
