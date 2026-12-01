# Architecture Decision Records

| ADR | Title | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Proposed |
| [0002](0002-modular-monolith-with-enforced-boundaries.md) | Modular monolith with enforced boundaries | Proposed |
| [0003](0003-skill-tool-capability-integration-layering.md) | Skill → Tool → Capability → Integration layering and public SDK | Proposed |
| [0004](0004-plugin-trust-model.md) | Plugin trust model | Proposed |
| [0005](0005-model-gateway-with-thin-adapters.md) | Own model gateway with thin adapters | Accepted |
| [0006](0006-unified-run-step-execution-model.md) | One execution engine over a unified run/step model | Accepted |
| [0007](0007-background-execution.md) | Background execution on a PostgreSQL queue (Procrastinate) | Accepted |
| [0008](0008-postgresql-pgvector-and-embedding-spaces.md) | PostgreSQL + pgvector with embedding spaces | Proposed |
| [0009](0009-credential-envelope-encryption.md) | Credential envelope encryption | Proposed |
| [0010](0010-policy-based-tool-authorization.md) | Policy-based tool authorization | Accepted |
| [0011](0011-event-bus-in-process-with-outbox.md) | In-process event bus with outbox | Proposed |
| [0012](0012-single-user-deployment.md) | Single-user deployment | Accepted |
| [0013](0013-streaming-transport.md) | SSE for runs, WebSocket for voice | Accepted |
| [0014](0014-tooling-and-quality-gates.md) | Tooling and quality gates | Proposed |
| [0015](0015-claude-only-provider-and-local-embeddings.md) | Claude only; local embeddings | Accepted |
| [0016](0016-clients-cli-and-android.md) | Clients: CLI and Android app | Accepted |
| [0017](0017-vps-deployment.md) | Deployment on a VPS behind Caddy | Accepted |
| [0018](0018-skill-owned-relational-schema.md) | Skills may own a PostgreSQL schema | Accepted |
| [0019](0019-skill-actions-as-tools.md) | Skill actions registered as tools | Proposed |
| [0020](0020-web-fetch-tool.md) | Platform web fetch tool with compliance and SSRF controls | Proposed |
| [0021](0021-persistent-device-sessions.md) | Persistent device sessions; no browser sessions | Accepted |
| [0022](0022-runs-table-as-work-queue.md) | The runs table is the work queue (amends 0007) | Accepted |

New ADRs: copy [0000-template.md](0000-template.md).
