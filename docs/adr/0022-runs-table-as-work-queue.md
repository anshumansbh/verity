# ADR-0022: The runs table is the work queue (amends ADR-0007)

- Status: Accepted (M5, 2026-12-01) — owner may revisit
- Date: 2026-12-01
- Amends: ADR-0007 (keeps "PostgreSQL queue, no broker"; drops Procrastinate for runs)

## Context
ADR-0007 chose Procrastinate (a PostgreSQL task queue) to wake workers for run ids.
M5 makes runs durable with leases and heartbeats (ADR-0006): a run row already carries
its state, owner and lease expiry. A second queue holding "please work on run X" would
duplicate that state and could disagree with it (job done, run still queued; run
re-queued by lease expiry, no job).

## Decision
- Workers claim runs directly:
  `UPDATE runs … WHERE id = (SELECT id FROM runs WHERE status='queued' OR (status='running'
  AND lease_expires_at < now()) … FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING …`.
- Wake-ups use `NOTIFY verity_runs` in the transaction that queues a run; workers also
  poll every few seconds, so a lost notification only delays work.
- Heartbeats extend `lease_expires_at`; a worker that loses its lease stops the run
  locally. Expired leases are reclaimed by the same claim query (crash recovery).
- Live run events reach API processes through `NOTIFY verity_run_events`; SSE readers
  also re-check every 5 s, since notifications are only hints.
- Cancellation reaches a worker in another process through its heartbeat (every
  min(lease/3, 2 s)); in the same process it is immediate.
- Procrastinate (or similar) is reconsidered in M8 if periodic jobs need more than a
  simple scheduler loop in the worker.

## Consequences
One source of truth for run state; no extra library or schema. Throughput is bounded by
PostgreSQL row locking — orders of magnitude above a single user's needs.
