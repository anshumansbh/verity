# ADR-0006: One execution engine over a unified run/step model

- Status: Accepted (agent-loop runs and steps implemented in M5, 2026-12-01; plans/DAGs later)
- Date: 2026-12-01

## Context
The brief lists a Planning Engine, Execution Engine, Workflow Engine and Automation
Scheduler. All of them ultimately execute a graph of steps that may call models and
tools, need retries, approvals, cancellation and persistence.

## Decision
- A **Run** is the unit of work for every trigger (message, automation, event, API).
- A **Plan** is a DAG of steps. The planner produces plans (usually the single-node
  "agent loop" plan); workflows are stored, parameterized plans; automations are
  triggers that start runs of workflows or prompts.
- A single **Execution Engine** persists runs/steps in PostgreSQL and drives the state
  machine (architecture.md §12). Workers claim runs with leases; crash recovery
  re-queues expired leases.
- The scheduler runs as a periodic job on the PostgreSQL queue (ADR-0007), not a separate process.
- The module boundaries remain (`orchestration.planning`, `workflows`,
  `workflows.scheduler`, `execution`) but share this model.

## Alternatives considered
- Separate engines per concept — duplicated retry/approval/cancellation logic.
- External workflow engine (Temporal, Prefect) — strong guarantees but heavy to
  self-host and operate for a personal platform; revisit if durable-execution needs
  outgrow the Postgres state machine.

## Consequences
The step model must be general enough for both free-form agent loops and fixed
workflows; the agent loop is modelled as one step that records child steps for each
model/tool call.
