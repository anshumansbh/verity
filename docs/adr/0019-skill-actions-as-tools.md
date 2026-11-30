# ADR-0019: Skills expose typed actions, registered as tools

- Status: Proposed
- Date: 2026-12-01

## Context
Interactive requests and scheduled workflows must use the same code path. The
architecture let skills call tools but gave the orchestrator and workflows no typed way
to invoke specific skill operations.

## Decision
A skill manifest declares `actions` (name, description, input/output schema, risk
class). The platform registers each as tool `skill.<skill_id>.<action>`; it goes
through the Tool Executor, policy, audit and idempotency like any tool. Chat (agent
loop), workflows and the CLI all invoke actions this way.

## Consequences
One authorization path for everything; skill operations show up in the tool catalogue
and audit log. Actions must be designed as stable, versioned contracts.
