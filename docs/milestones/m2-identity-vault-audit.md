# M2 — Identity, credential vault, audit, events

Status: **Done** · 2026-12-01 (results in roadmap.md)

## Scope
1. `identity`: single owner account, argon2id passwords, device login with persistent
   bearer tokens (ADR-0021), authentication on every `/v1` route, progressive login
   delay, device listing and revocation.
2. `credentials`: `CredentialVault` with AES-256-GCM envelope encryption (ADR-0009),
   KEK from settings/secret file, key rotation.
3. `audit`: append-only, hash-chained audit log; database trigger blocks UPDATE/DELETE;
   chain verification.
4. `events`: typed domain events, in-process subscribers, transactional outbox and an
   outbox relay (runs in the API process until the worker exists in M5).
5. `verity-admin` CLI: `create-owner`, `set-password`, `devices`, `revoke-device`,
   `audit-verify`, `generate-kek`, `rotate-kek`.

Out of scope (moved): pairing codes and browser sessions (dropped, ADR-0021); Redis rate
limiting (per-account delay in PostgreSQL is enough for one user; per-IP limiting can be
added at Caddy or in M5).

## Dependencies
M1 foundation. New libraries: `argon2-cffi`, `cryptography`.

## Database changes (migration `0002_identity_vault_audit`)
`users`, `devices`, `credentials`, `audit_log` (+ `audit_log_append_only` trigger),
`outbox_events`. Schema per `docs/database-schema.md` §M2 with these changes: `api_tokens`
and `auth_sessions` are replaced by `devices`; `users` gains `failed_login_count`,
`last_failed_login_at`.

## Interfaces
```python
class AuthService:
    async def login(email, password, device: DeviceInfo, ip) -> DeviceLogin   # token shown once
    async def authenticate(token, ip) -> Principal                             # user + device
    async def revoke_device(user_id, device_id) -> None
class CredentialVault:
    async def store(session, owner_ref, kind, secret: bytes, *, user_id=None, expires_at=None) -> Id
    def use(session, owner_ref, kind) -> AsyncContextManager[bytes]            # audited
    async def delete(session, owner_ref, kind) -> bool
    async def rotate_kek(session) -> int                                        # re-wraps DEKs
class AuditLog:
    async def record(session, *, actor, action, outcome, target=None, details=None) -> None
    async def verify(session) -> AuditVerification
class EventBus:
    def subscribe(event_type, handler, *, durable=False) -> None
    async def publish(session, event) -> None      # outbox row + in-process handlers
```

API: `POST /v1/auth/login`, `POST /v1/auth/logout`, `GET /v1/me`, `GET /v1/devices`,
`DELETE /v1/devices/{id}`. `/v1/meta` now requires authentication.

## Security
- Owner creation only via server-side CLI. Unknown-email logins run a dummy hash
  (no timing-based account discovery). After 5 consecutive failures, each attempt waits
  2^(n-5) s (cap 15 min) — rejected with 429 *before* the password is checked.
- Tokens: 256-bit, `vrt_` prefix (secret scanners can spot leaks), SHA-256 at rest.
- Vault: per-record DEK, AAD binds ciphertext to its row, KEK never stored in the DB,
  plaintext only inside `use()`, every access audited without content.
- Audit rows are written in the same transaction as the action; a trigger rejects
  UPDATE/DELETE; a per-row hash chain (serialized by an advisory lock) detects tampering
  by anyone who bypasses the trigger.

## Acceptance criteria
1. `verity-admin create-owner` creates the single owner; a second owner is refused.
2. Login returns a device token; that token authenticates `/v1/me` indefinitely until
   revoked; a revoked token gets 401. Changing the password leaves devices signed in.
3. Every `/v1` route except `/v1/auth/login` returns 401 without a valid token (checked
   by a test that walks the route table).
4. Repeated wrong passwords produce 429 with `Retry-After`; existing devices still work.
5. Credentials round-trip through the vault; ciphertext in the DB never contains the
   plaintext; swapping ciphertext between rows fails to decrypt; KEK rotation re-wraps
   every DEK and old data stays readable.
6. Audit entries are written for logins, failures, device revocation and credential
   access; `verity-admin audit-verify` passes on an intact log and reports the first bad
   row after tampering; UPDATE/DELETE on `audit_log` fail.
7. An event published inside a rolled-back transaction is neither delivered durably nor
   left in the outbox; a committed one is relayed exactly once to durable subscribers.
8. All quality gates pass; migration up/down tested; ORM models match the migrated
   schema (drift test).
