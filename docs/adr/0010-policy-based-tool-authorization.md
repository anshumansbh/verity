# ADR-0010: Policy-based tool authorization with approvals and taint tracking

- Status: Accepted (implemented in M5, 2026-12-01)
- Date: 2026-12-01

## Context
All external actions must pass through central authorization; sending email or
deleting data needs explicit policies; prompt injection is the dominant threat.

## Decision
- Every tool has a risk class. The Tool Executor is the only path to capabilities and
  always calls the Policy Engine.
- Policies are ordered rules matching tool, risk, skill, trigger kind, connection and
  argument conditions, producing allow / require_approval / deny; built-in defaults are
  in security-model.md §5.
- Runs carry a **taint** flag once untrusted content is ingested; tainted and unattended
  runs escalate write actions to approval.
- Approvals bind to the exact argument hash, expire, and can optionally create a scoped,
  time-limited grant.

## Consequences
More approval prompts than a naive agent; mitigated by user-defined allow rules for
low-risk patterns. Authorization never depends on model judgement.
