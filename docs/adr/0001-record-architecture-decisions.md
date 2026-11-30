# ADR-0001: Record architecture decisions

- Status: Proposed
- Date: 2026-12-01

## Context
Verity is a long-lived platform; the master instructions forbid silent architectural
changes and require ADRs.

## Decision
Use lightweight ADRs (this format) in `docs/adr/`, numbered sequentially. Any change to
module boundaries, the SDK contract, persistence technology, the security model or a
previously accepted ADR requires a new ADR. Accepted ADRs are never edited except to
mark them superseded.

## Consequences
A small amount of writing per significant change; a reviewable history of why the
system looks the way it does.
