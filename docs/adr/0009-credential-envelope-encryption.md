# ADR-0009: Credential storage with envelope encryption

- Status: Proposed
- Date: 2026-12-01

## Context
OAuth tokens and API keys must be encrypted and kept outside ordinary configuration.

## Decision
AES-256-GCM per-record data keys wrapped by a key-encryption key supplied at runtime
by a pluggable `KeyProvider` (Docker secret file initially). Associated data binds
ciphertext to its row. `kek_id` supports rotation via a CLI command. Only the
`credentials` module performs crypto; only `integrations` and `llm` may request
plaintext, inside a scoped context manager; every access is audited.

## Alternatives considered
- `pgcrypto` — keys would pass through SQL and logs; rejected.
- HashiCorp Vault — strong but heavy for a single-user deployment; possible future
  `KeyProvider`.

## Consequences
Losing the KEK makes credentials unrecoverable (users must reconnect integrations) —
documented in backup instructions.
