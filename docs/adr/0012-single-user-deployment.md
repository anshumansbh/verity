# ADR-0012: Single-user deployment

- Status: Accepted (owner confirmed: "just for me")
- Date: 2026-12-01

## Context
Verity is a personal, self-hosted assistant. Retrofitting user scoping later is costly
and error-prone; full multi-tenancy (isolation, billing, admin) is unnecessary.

## Decision
One instance serves exactly one user (the owner). A `users` table with a single row
still exists because authentication, audit actors and OAuth connections need an
identity. User-owned rows keep a `user_id` column (cheap, and it keeps the audit trail
and ownership explicit), but there are no roles, sharing or per-user isolation features.

## Consequences
No multi-user UI, invitations or permission model between users. Adding users later
would need a new ADR.
