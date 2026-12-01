# M5 — Execution engine, tools, permissions

Status: **Done** · 2026-12-01

## Scope

Worker process; durable runs/steps with leases, heartbeats, retries, budgets and
cancellation (ADR-0006, ADR-0022); tool registry + executor; policy engine with
approvals and resume; taint tracking; built-in harmless tools; a test-only side-effecting
tool. Chat runs move from the API process to the worker.

## Design

**Runs and steps.** A run executes the *agent loop* as persisted steps:
`context` (system prompt, tool list and history frozen at run start, so resumption replays
byte-identical prompts) → `model:N` (one model call; output = assistant parts incl.
reasoning blocks, usage) → `tool:N:<call_id>` (one invocation, recorded in
`tool_invocations`, not `steps`) → … until a model turn ends without tool calls. On
(re)claim the transcript is rebuilt from completed steps; an unfinished model call is
simply made again (deltas of the lost attempt may show twice in a live client).

Run states: `queued → running → (suspended ⇄ queued) → completed | failed | cancelled`.

**Worker.** `verity-worker`: claims runs (ADR-0022), runs up to N concurrently,
heartbeats leases, listens for cancel notifications, expires approvals. Compose runs it
as its own service; tests can embed it.

**Budgets** (per run, config): model calls, tool calls, cost, active wall time. Exceeding
one fails the run with `budget_exceeded`. The daily gateway limit still applies.

**Retries.** Model unavailability after fallback: up to 2 retries with backoff inside the
step. Tool errors are returned to the model as error results, not retried.

**Tools.** `Tool`: name, version, description, pydantic input model, risk class
(`read`, `write`, `external_communication`, `destructive`, `financial`), `idempotent`,
`untrusted_output`, timeout, and a code-rendered `summarize(args)` for approvals.
Built-ins: `time_now`, `calculate` (safe AST evaluator). Test-only (config flag):
`test_record_side_effect` (write, non-idempotent: appends to a file),
`test_untrusted_text` (read, untrusted output).

**Executor** (only path to a tool; security-model §5): resolve (in the run's frozen tool
list) → validate → idempotency record (`tool_invocations`, key `run:step`) → policy →
approval → mark `started` and commit → execute with timeout → record result, audit,
taint. A record already `succeeded` returns the stored result; one left `started` by a
crash is re-executed only if the tool is idempotent — otherwise the model gets
"outcome unknown, not retried" (design-review R6).

**Policy.** Defaults = security-model §5 table (chat = interactive; automations =
unattended, M8). User rules (`policy_rules`: tool pattern, risk, trigger kind, tainted →
allow / require_approval / deny, priority, expiry) are evaluated first. Authorization
never asks the model.

**Approvals.** Bound to the invocation and its argument hash; expire (24 h default).
Approve → step and run re-queued; deny/expire → the model receives "declined".
"Remember" creates a 30-day allow grant for that tool in untainted chat runs.
Events: `approval.requested`, `run.suspended`, `approval.decided`.

**Taint.** A tool with untrusted output sets `run.tainted`; untrusted results are wrapped
in nonce-delimited blocks. Tainted runs escalate writes to approval.

**API.** `GET /v1/tools`, `GET /v1/approvals`, `POST /v1/approvals/{id}/decision`,
`GET/POST/DELETE /v1/policy/rules`, tool events on the run SSE stream. CLI: approval
prompts inline in `verity chat`, `verity approvals`.

## Acceptance criteria

1. Approval suspend/resume survives a worker restart.
2. A worker killed mid-tool doesn't cause a duplicate side effect (idempotency record).
3. Expired leases are reclaimed and the run completes on another worker.
4. Policy defaults and user rules; taint escalates writes; denied/declined calls reach
   the model as errors; audit entries for side effects, denials and decisions.
5. Budgets stop runaway loops; cancel works for queued, running and suspended runs.
6. Chat from the CLI uses tools (time/calculator) end to end.

## Result

All six criteria are covered by `tests/integration/test_execution.py`, `test_chat.py`,
`test_cli.py` and `tests/unit/test_policy_tools.py` (156 tests in total, 89 % coverage):

| Criterion | Evidence |
|---|---|
| 1 Approval survives restart | `test_approval_survives_worker_restart` (decision made in a new container/worker) |
| 2 No duplicate side effect | `test_crash_mid_tool_never_repeats_a_side_effect` (non-idempotent tool → `unknown`), `test_crash_after_tool_replays_recorded_result` |
| 3 Lease reclaim | both crash tests (worker B claims after lease expiry, `run.resumed` attempt 2); `test_graceful_worker_stop_requeues` |
| 4 Policy, taint, audit | `test_tainted_run_escalates_writes_and_denial_reaches_model`, `test_policy_rule_can_deny`, `test_remember_creates_a_grant`, policy-table unit tests |
| 5 Budgets, cancel | `test_budget_stops_a_runaway_loop`, `test_cancel_suspended_run_and_expiry`, `test_cancel_keeps_partial_answer` |
| 6 CLI with tools | `test_cli.py` (inline approval and `verity approvals`); real Claude on the Compose stack: calculator + time tools, $0.0002, 4.5 s; cross-process cancel in 1.6 s |

Crashes are emulated in-process (the dead worker's task is dropped without any write, then
its lease expires) — the database state is the same as after `kill -9`, but no test kills
a real OS process.

## Not done / deviations

- `tool_invocations` has no `step_id` (the idempotency key `run:tool:N:call` identifies the
  step); plans/DAGs, skills allow-lists and connections arrive with M6/M7.
- Tool-level rate limits and per-tool concurrency: with the first external tools (M6/M7).
- Approval *grants* are per tool for untainted chat runs only; argument-scoped grants
  (e.g. "email to @domain") come with the tools that need them.
- Approvals are decided via API/CLI; push notifications to Android are later (M10).
- `financial` actions are always denied, even by user rules.
