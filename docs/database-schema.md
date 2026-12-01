# Database Schema Proposal

Status: **Draft for review** · PostgreSQL 16+ with `pgvector` ≥ 0.7

## 1. Conventions

- Primary keys: `uuid` (UUIDv7, generated in the application).
- Every table: `created_at timestamptz not null default now()`; mutable tables also
  `updated_at`.
- Every user-owned row carries `user_id` (FK `users.id`) even though the first
  deployment has a single owner (ADR-0012). Queries are always filtered by it in
  repositories.
- Enums as `text` + `CHECK` constraints (cheaper to migrate than PG enums).
- JSON payloads as `jsonb`; anything queried frequently is promoted to a column.
- Table names are prefixed by module only where ambiguity exists; ownership is
  documented below and enforced by code review + import rules (no module queries
  another module's tables).
- Migrations: Alembic, one linear history, every migration reversible where feasible,
  tested up/down in CI.

## 2. Tables by milestone

Only the **M1** tables are created in the first implementation milestone; the rest
are a proposal to validate the model and will be refined in each milestone's design.

### M1 — Foundation

```sql
-- No domain tables. Alembic baseline + extensions.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
```

### M2 — Identity, credentials, audit (implemented: migration 0002)

```sql
CREATE TABLE users (
  id uuid PRIMARY KEY,
  email citext UNIQUE NOT NULL,
  display_name text NOT NULL,
  role text NOT NULL DEFAULT 'owner' CHECK (role = 'owner'),   -- single user (ADR-0012)
  password_hash text,                       -- argon2id
  timezone text NOT NULL DEFAULT 'UTC',
  locale text NOT NULL DEFAULT 'en',
  status text NOT NULL DEFAULT 'active',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- Persistent device sessions (ADR-0021): tokens never expire, only revocation ends them.
CREATE TABLE devices (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  name text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('android','cli','script')),
  token_hash bytea UNIQUE NOT NULL,          -- SHA-256 of the vrt_ token
  token_prefix text NOT NULL,                -- first chars, for display
  user_agent text, last_ip inet, last_used_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz
);
-- users also has failed_login_count / last_failed_login_at (login throttling) and a
-- unique index on role (single owner). Push tokens are added to devices in M10.

-- Envelope encryption: ciphertext under a per-record DEK; DEK wrapped by the KEK
-- (KEK never stored in the DB). See security-model.md §4.
CREATE TABLE credentials (
  id uuid PRIMARY KEY,
  user_id uuid REFERENCES users ON DELETE CASCADE,   -- NULL for platform-level secrets (provider API keys)
  kind text NOT NULL,                                -- 'oauth_token','api_key','client_secret'
  owner_ref text NOT NULL,                           -- 'connection:<id>' | 'provider:anthropic'
  ciphertext bytea NOT NULL,
  nonce bytea NOT NULL,
  wrapped_dek bytea NOT NULL,
  kek_id text NOT NULL,                              -- supports rotation
  aad text NOT NULL,                                 -- bound associated data (id + owner_ref)
  expires_at timestamptz,
  rotated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (owner_ref, kind)
);

CREATE TABLE audit_log (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,  -- strict order for hash chain
  at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  action text NOT NULL,
  target text,
  outcome text NOT NULL CHECK (outcome IN ('success','failure','denied')),
  details jsonb NOT NULL DEFAULT '{}',
  trace_id text,
  prev_hash bytea NOT NULL,
  hash bytea NOT NULL
);
CREATE INDEX ON audit_log (action, at);
-- App role: INSERT + SELECT only. Retention handled by a separate maintenance role.

CREATE TABLE outbox_events (
  id uuid PRIMARY KEY,
  type text NOT NULL,
  user_id uuid,
  payload jsonb NOT NULL,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz,
  attempts int NOT NULL DEFAULT 0
);
CREATE INDEX ON outbox_events (occurred_at) WHERE published_at IS NULL;
```

### M3 — Model gateway (implemented: migration 0003)

```sql
-- One row per model call attempt, including failed attempts (cost 0).
CREATE TABLE model_usage (
  id uuid PRIMARY KEY,
  created_at timestamptz NOT NULL DEFAULT now(),
  purpose text NOT NULL,                     -- 'chat', 'job.evaluate', 'admin.ping', …
  provider text NOT NULL, model text NOT NULL, profile text,
  run_id uuid, step_id uuid,                 -- FKs added in M5
  input_tokens int NOT NULL, output_tokens int NOT NULL,
  cache_read_tokens int NOT NULL, cache_write_tokens int NOT NULL,
  cost_usd numeric(12,6) NOT NULL,           -- estimate from list prices
  latency_ms int NOT NULL,
  outcome text NOT NULL CHECK (outcome IN ('success','error','refusal')),
  error_code text, request_id text
);
CREATE INDEX ON model_usage (created_at);
CREATE INDEX ON model_usage (run_id);
-- The model catalog and routing profiles are code + config, not tables.
```

### M4 — Conversations (implemented: migration 0004)

```sql
CREATE TABLE conversations (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  title text,
  channel text NOT NULL CHECK (channel IN ('cli','android','api')),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON conversations (user_id, updated_at DESC);

CREATE TABLE messages (
  id uuid PRIMARY KEY,                      -- UUIDv7 gives chronological order
  conversation_id uuid NOT NULL REFERENCES conversations ON DELETE CASCADE,
  run_id uuid,
  role text NOT NULL CHECK (role IN ('user','assistant')),
  parts jsonb NOT NULL,                     -- canonical llm parts incl. provider blocks
  model text, stop_reason text,             -- 'end_turn', 'cancelled', 'error', …
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON messages (conversation_id, id);

-- runs and run_events were created in M4 as a subset of the M5 design below:
-- runs(id, user_id, conversation_id, trigger_kind, status, options, usage, error,
--      cancel_requested, started_at, finished_at, created_at, updated_at)
-- run_events(id bigint identity, run_id, type, data, created_at)
-- M5 adds skill_ids, plan, budget, tainted, working_memory, leases and steps.
-- Planned later: conversation summaries; blobs (attachments, audio).
```

### M5 — Execution, tools, permissions (implemented: migration 0005, simplified — see milestones/m5)

As built: `runs` gained `tainted`, `lease_owner`, `lease_expires_at`, `attempts`,
`active_s` and status `suspended`; `steps(id, run_id, key, kind, status, data)` unique on
(run_id, key); `tool_invocations` keyed by `idempotency_key` without `step_id`;
`policy_rules` with `description`; `approval_requests` with `tool_name`, `risk` and a
boolean `remember`. The original design follows for reference.

```sql
CREATE TABLE runs (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  conversation_id uuid REFERENCES conversations ON DELETE SET NULL,
  trigger_kind text NOT NULL, trigger_ref text,
  skill_ids text[] NOT NULL DEFAULT '{}',
  plan jsonb,
  status text NOT NULL,
  budget jsonb NOT NULL, usage jsonb NOT NULL DEFAULT '{}',
  tainted boolean NOT NULL DEFAULT false,
  working_memory jsonb NOT NULL DEFAULT '{}',
  cancel_requested boolean NOT NULL DEFAULT false,
  lease_owner text, lease_expires_at timestamptz,   -- worker heartbeat / crash recovery
  error jsonb,
  started_at timestamptz, finished_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON runs (user_id, created_at DESC);
CREATE INDEX ON runs (status, lease_expires_at) WHERE status IN ('queued','running');

CREATE TABLE steps (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES runs ON DELETE CASCADE,
  key text NOT NULL,
  parent_step_id uuid REFERENCES steps,
  kind text NOT NULL, status text NOT NULL,
  depends_on text[] NOT NULL DEFAULT '{}',
  input jsonb NOT NULL DEFAULT '{}', output jsonb,
  attempt int NOT NULL DEFAULT 0, max_attempts int NOT NULL DEFAULT 1,
  next_attempt_at timestamptz,
  error jsonb,
  started_at timestamptz, finished_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, key)
);

CREATE TABLE run_events (                    -- replay for reconnecting clients
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES runs ON DELETE CASCADE,
  type text NOT NULL, data jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON run_events (run_id, id);

CREATE TABLE tool_invocations (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES runs ON DELETE CASCADE,
  step_id uuid NOT NULL REFERENCES steps ON DELETE CASCADE,
  tool_name text NOT NULL, tool_version text NOT NULL,
  connection_id uuid,
  arguments jsonb NOT NULL, arguments_hash bytea NOT NULL,
  idempotency_key text NOT NULL UNIQUE,
  decision jsonb NOT NULL,
  status text NOT NULL,
  result jsonb, error jsonb, duration_ms int,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE policy_rules (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  priority int NOT NULL,
  match jsonb NOT NULL,
  effect text NOT NULL CHECK (effect IN ('allow','require_approval','deny')),
  source text NOT NULL,                     -- 'user','skill_default','approval_grant'
  expires_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE approval_requests (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  run_id uuid NOT NULL REFERENCES runs ON DELETE CASCADE,
  tool_invocation_id uuid NOT NULL UNIQUE REFERENCES tool_invocations,
  summary text NOT NULL, arguments_preview jsonb NOT NULL,
  arguments_hash bytea NOT NULL,
  status text NOT NULL DEFAULT 'pending',
  decided_by uuid REFERENCES users, decided_at timestamptz,
  remember jsonb,
  expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON approval_requests (user_id, status);
```

### M6 — Skills · M7 — Integrations

```sql
-- Skill-scoped document storage (ctx.storage). Skills never own tables.
CREATE TABLE skill_records (
  skill_id text NOT NULL,
  collection text NOT NULL,
  key text NOT NULL,                        -- e.g. job posting fingerprint
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  data jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (skill_id, collection, key)
);
CREATE INDEX ON skill_records USING gin (data jsonb_path_ops);

-- devices: created in M2; M10 adds push_token_enc for FCM.

CREATE TABLE skill_installations (
  skill_id text PRIMARY KEY,
  version text NOT NULL,
  manifest jsonb NOT NULL,                  -- snapshot of the validated manifest
  status text NOT NULL,
  config jsonb NOT NULL DEFAULT '{}',
  error text,
  installed_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE connections (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  integration_id text NOT NULL,
  account_label text NOT NULL,
  external_account_id text,
  granted_scopes text[] NOT NULL DEFAULT '{}',
  enabled_capabilities text[] NOT NULL DEFAULT '{}',
  status text NOT NULL,
  credential_id uuid REFERENCES credentials ON DELETE SET NULL,
  last_ok_at timestamptz, last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, integration_id, external_account_id)
);

CREATE TABLE oauth_states (                  -- short-lived; could live in Redis, kept in PG for auditability
  state text PRIMARY KEY,
  user_id uuid NOT NULL, integration_id text NOT NULL,
  code_verifier_enc bytea NOT NULL, requested_scopes text[] NOT NULL,
  redirect_after text, expires_at timestamptz NOT NULL
);
```

### M9 — Memory and knowledge

```sql
-- Embedding spaces make model changes explicit: vectors from different models are
-- never compared. Switching models = new space + background re-embed.
CREATE TABLE embedding_spaces (
  id smallint PRIMARY KEY,
  provider text NOT NULL, model text NOT NULL, dimensions int NOT NULL,
  status text NOT NULL,                     -- 'active','building','retired'
  UNIQUE (provider, model)
);

CREATE TABLE memory_items (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  kind text NOT NULL CHECK (kind IN ('profile','episodic','semantic','procedural')),
  key text,
  content text NOT NULL,
  data jsonb,
  status text NOT NULL DEFAULT 'active',
  importance real NOT NULL DEFAULT 0.5,
  confidence real NOT NULL DEFAULT 0.5,
  sources jsonb NOT NULL DEFAULT '[]',
  valid_from timestamptz, valid_to timestamptz,
  last_accessed_at timestamptz, access_count int NOT NULL DEFAULT 0,
  superseded_by uuid REFERENCES memory_items,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ON memory_items (user_id, key) WHERE kind = 'profile' AND status = 'active';
CREATE INDEX ON memory_items USING gin (tsv);
CREATE INDEX ON memory_items (user_id, kind, status);

CREATE TABLE knowledge_sources (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  kind text NOT NULL, connection_id uuid REFERENCES connections ON DELETE CASCADE,
  config jsonb NOT NULL, sync_status text NOT NULL DEFAULT 'idle',
  sync_cursor text, last_synced_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE documents (
  id uuid PRIMARY KEY,
  source_id uuid NOT NULL REFERENCES knowledge_sources ON DELETE CASCADE,
  external_id text NOT NULL, title text, uri text, mime text,
  content_hash bytea NOT NULL, metadata jsonb NOT NULL DEFAULT '{}',
  external_updated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_id, external_id)
);

CREATE TABLE chunks (
  id uuid PRIMARY KEY,
  document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
  ordinal int NOT NULL, text text NOT NULL, token_count int NOT NULL,
  metadata jsonb NOT NULL DEFAULT '{}',
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED,
  UNIQUE (document_id, ordinal)
);
CREATE INDEX ON chunks USING gin (tsv);

-- One embeddings table for memory items and chunks. The column is dimensionless;
-- each space gets its own partial HNSW expression index with a fixed dimension.
CREATE TABLE embeddings (
  space_id smallint NOT NULL REFERENCES embedding_spaces,
  owner_kind text NOT NULL CHECK (owner_kind IN ('memory','chunk')),
  owner_id uuid NOT NULL,
  user_id uuid NOT NULL,                    -- denormalized for filtering
  embedding vector NOT NULL,
  content_hash bytea NOT NULL,              -- skip re-embedding unchanged content
  PRIMARY KEY (space_id, owner_kind, owner_id)
);
-- created by the migration/command that activates a space, e.g. space 1 = 1024 dims:
-- CREATE INDEX embeddings_space_1_hnsw ON embeddings
--   USING hnsw ((embedding::vector(1024)) vector_cosine_ops) WHERE space_id = 1;
```

Deletion integrity: `embeddings` rows are removed by the owning service in the same
transaction as the memory item / chunk (no polymorphic FK). A periodic consistency job
reports orphans.

### M8 — Workflows and automations

```sql
CREATE TABLE workflows (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  name text NOT NULL, version int NOT NULL,
  parameters_schema jsonb NOT NULL, definition jsonb NOT NULL,
  policy_profile text NOT NULL DEFAULT 'unattended',
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, name, version)
);

CREATE TABLE automations (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  workflow_id uuid REFERENCES workflows, prompt text,
  trigger jsonb NOT NULL, parameters jsonb NOT NULL DEFAULT '{}',
  enabled boolean NOT NULL DEFAULT true,
  next_fire_at timestamptz, last_fired_at timestamptz,
  misfire_policy text NOT NULL DEFAULT 'run_once',
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((workflow_id IS NULL) <> (prompt IS NULL))
);
CREATE INDEX ON automations (next_fire_at) WHERE enabled;
```

## 3. Data retention

| Data | Default retention |
|---|---|
| messages, conversations | Until user deletes |
| runs, steps, tool_invocations | 180 days (results may be trimmed earlier; metadata kept) |
| run_events | 7 days |
| model_usage | 13 months |
| audit_log | 2 years, never edited |
| outbox_events | 7 days after publish |
| memory, knowledge | Until user deletes / source removed |
