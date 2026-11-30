# Security Model

Status: **Draft for review**

## 1. Assets and threat model

| Asset | Why it matters |
|---|---|
| OAuth tokens (Microsoft Graph etc.) | Full access to mail, calendar, files |
| Model provider API keys | Direct cost exposure |
| Personal data: messages, memory, indexed documents | Privacy |
| Ability to act: send email, create/delete data | Real-world harm, reputational harm |
| Audit log | Accountability |

| Threat actor / vector | Primary concern |
|---|---|
| **Prompt injection via content** (emails, web pages, documents, calendar invites, MCP results) | The model is steered into exfiltrating data or taking actions. **This is the top risk for this system.** |
| Network attacker reaching the self-hosted instance | Account takeover, token theft |
| Compromised or malicious plugin / MCP server | Code execution, data exfiltration |
| Model error (hallucinated arguments, wrong recipient) | Unintended actions |
| Stolen backup / DB dump | Credential exposure |
| Runaway automation | Cost, spam, repeated side effects |

## 2. Trust boundaries

```mermaid
flowchart LR
  subgraph trusted [Trusted]
    U[User input via authenticated client]
    CORE[Verity core + first-party plugins]
  end
  subgraph semi [Semi-trusted]
    LLM[Model outputs]
  end
  subgraph untrusted [Untrusted]
    EXT[Tool / integration results<br/>email bodies · web · documents · MCP]
  end
  U --> CORE
  CORE <--> LLM
  EXT --> CORE
```

Model output is never trusted as authorization. **Authorization decisions are made in
code from the policy, the tool's risk class, the run's provenance and taint — never by
the model.**

## 3. Authentication

- One owner account, created on the server with `verity-admin create-owner` (no HTTP
  setup endpoint, so a fresh deployment can't be claimed remotely). argon2id hashes.
- Clients (Android, CLI, scripts) log in once and receive a **persistent device token**
  (`vrt_` + 256 random bits, SHA-256 at rest, never expires, revocable) — ADR-0021.
  No browser sessions or cookies.
- Login throttling: after 5 consecutive failures each attempt waits 2^(n-5) s (max
  15 min), enforced in PostgreSQL before the password is checked; existing device tokens
  are unaffected. Unknown emails take the same time as wrong passwords.
- Lost device: `verity-admin revoke-device <id>` (or `--all`) on the server, or
  `DELETE /v1/devices/{id}` from another device. Android stores its token with the
  Android Keystore.
- Deployment is an internet-facing VPS (ADR-0017): only Caddy (TLS) is exposed;
  Postgres, Redis and app ports are bound to the internal Docker network. Optional
  further restriction via Tailscale/WireGuard. Login and pairing endpoints are rate
  limited and lock out on repeated failure.

## 4. Credentials

- **Envelope encryption** with AES-256-GCM (`cryptography`): each credential has a
  random DEK; the DEK is wrapped by a **KEK** that is never stored in the database or
  in config files. The KEK is provided via a Docker secret file / env var at startup
  (pluggable `KeyProvider`: file now; OS keyring, Vault or cloud KMS later).
- Associated data binds ciphertext to `credential_id + owner_ref` so rows can't be
  swapped.
- `kek_id` per row enables rotation: a CLI command re-wraps DEKs under a new KEK
  without decrypting payloads into logs.
- The Anthropic API key is stored with `verity-admin set-api-key anthropic` and read by
  `llm` once per process (re-read after a 401).
- Only `integrations` (and `llm` for provider keys) can request decryption, through a
  `CredentialVault.use(owner_ref)` context manager. Plaintext lives only in memory for
  the call. Every decryption is audited (`credential.accessed`, without content).
- Log redaction: a structlog processor drops known secret keys and token-shaped strings;
  tests assert that no fixture secret ever appears in captured logs.
- OAuth: authorization code + PKCE, `state` bound to the user session, exact redirect
  URI matching, minimal scopes per capability (incremental consent), refresh token
  rotation handled, revoke on disconnect.

## 5. Tool authorization (the central control)

Every tool call — from the agent loop, a programmatic skill, a workflow or an MCP
server — goes through `ToolExecutor.invoke`, which performs, in order:

1. **Resolve**: the tool exists, is in the active skill's manifest allow-list, and a
   healthy connection provides its capability.
2. **Validate**: arguments against the input schema (Pydantic, strict).
3. **Evaluate policy**: `PolicyEngine.evaluate(subject, tool, args, context)` →
   `allow | require_approval | deny`.
4. **Approval** if required (suspends the run; approval binds to the exact args hash).
5. **Idempotency**: claim the idempotency key (unique constraint); if already
   succeeded, return the stored result.
6. **Execute** with timeout and rate limit; capability implementation obtains its
   credential from the integration.
7. **Record** invocation + audit entry; mark the result `untrusted`; set `run.tainted`.

### Default policy

| Risk class | Interactive run (user present) | Tainted interactive run | Unattended (automation) |
|---|---|---|---|
| read | allow | allow | allow |
| write | allow | **require approval** | require approval |
| external_communication | require approval | require approval | require approval |
| destructive | require approval | require approval | **deny** |
| financial | deny | deny | deny |

Users can tighten anything and loosen with explicit rules (e.g. "allow `tasks.create`
in automations", "allow `email.send` to `@mycompany.com` without approval"). Loosening
rules are audited and shown in the UI. A skill's manifest can only *request* defaults;
it cannot grant itself more than the user's policy permits.

## 6. Prompt injection defenses

No single defense is sufficient; these layer:

1. **Provenance and taint tracking.** Every content part carries `Provenance`. Once a
   run ingests untrusted content, `run.tainted = true` and the policy escalates writes
   to approval (table above). This is deterministic and doesn't depend on detecting the
   attack.
2. **Content isolation in prompts.** Untrusted content is inserted only as tool results
   or inside clearly delimited, labelled blocks; system instructions state that such
   content is data. Content is never concatenated into the system prompt.
3. **Least-privilege tool sets.** Each run exposes only the tools of the selected
   skills, not every registered tool. A research run over web pages has no `email.send`.
4. **Approval UI shows platform-rendered summaries**, generated from the validated
   arguments by code — not model-written descriptions that an attacker could shape.
5. **Exfiltration controls.** Outbound URLs in tool arguments (fetch, browser) checked
   against allow/deny lists when the run is tainted; markdown image/link rendering in
   clients doesn't auto-load remote resources.
6. **Quarantined processing (optional per skill).** Bulk untrusted content (e.g. 50
   emails) is processed by a tool-less model call that returns structured data under a
   strict schema; only that structured output enters the planner context.
7. **Memory hygiene.** Facts extracted from untrusted content are stored as `proposed`
   with source attribution and are never auto-promoted to procedural memory
   (instructions).

## 7. Plugin and MCP isolation

- First-party skills/integrations run in-process and are **trusted code** (reviewed,
  in this repository). The `sdk` boundary limits accidental coupling, not malice.
- Third-party or untrusted extensions run **out of process** via MCP (stdio in a
  separate container, or remote HTTP). Their tools are registered with conservative
  risk classes and pass through the same executor. MCP servers get no credentials
  other than those the user configures for that server.
- See ADR-0004.

## 8. Execution controls

- Budgets per run (steps, tool calls, tokens, cost, wall time) and per day per user
  (cost ceiling) enforced by the Execution Engine.
- Cancellation endpoint for any run; kill switch to disable all automations or all
  write-class tools globally.
- Rate limits per tool and per integration (Redis token buckets) plus provider
  throttling honoured (`Retry-After`).
- Idempotency keys on every side-effecting tool call.

## 9. Data protection

- PostgreSQL not exposed outside the compose network; app uses a non-superuser role;
  audit table is insert-only for that role.
- Backups: documented `pg_dump` procedure; credentials remain encrypted in dumps
  (KEK stored separately).
- Hard deletion for memory and conversations on user request (including embeddings).
- Logs exclude message content by default (`log_content=false`), traces record sizes
  and ids, not text.

## 10. Audit events (minimum set)

`auth.login`, `auth.failed`, `token.created/revoked`, `credential.stored/accessed/deleted`,
`connection.created/revoked`, `policy.changed`, `approval.requested/decided`,
`tool.executed` (side-effecting only, plus denied attempts), `skill.enabled/disabled`,
`memory.deleted`, `automation.changed`, `kill_switch.toggled`.
