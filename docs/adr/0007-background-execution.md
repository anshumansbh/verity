# ADR-0007: Background execution on a PostgreSQL queue (Procrastinate)

- Status: Accepted (owner decision 2026-12-01); amended by ADR-0022 (runs table is the queue)
- Date: 2026-12-01
- Deviation from master instructions: replaces **Celery**.

## Context
The master instructions specify Celery. The codebase is async-first (FastAPI, async
SQLAlchemy, httpx, the Anthropic async client). Celery executes synchronous functions;
async code inside a task needs a per-task or per-process event loop workaround, which
loses connection reuse, complicates cooperative cancellation and OpenTelemetry context.
Run state is already durable in PostgreSQL (ADR-0006), so the queue only needs to wake a
worker for a run id.

Options reviewed: Celery (blocking, mature), Taskiq (async, Redis-backed, younger),
PostgreSQL-backed queue (async, no extra infrastructure).

## Decision
- Use **Procrastinate**, an async-native PostgreSQL task queue (`SELECT … FOR UPDATE
  SKIP LOCKED` + `LISTEN/NOTIFY`), behind the `JobDispatcher` port.
- Database driver: **psycopg 3** for both SQLAlchemy (async) and Procrastinate, so the
  platform uses one driver.
- Jobs carry only ids (`run_id`, `step_id`); the Execution Engine re-reads state from
  PostgreSQL.
- Enqueueing a job happens in the **same transaction** as the state change that needs
  it (e.g. approval decided → resume job), so the two can't diverge.
- The **automation scheduler** becomes a Procrastinate periodic task (every minute,
  single-instance via queueing lock) that enqueues due automations from the
  `automations` table. The separate `scheduler` process is removed.
- Redis remains for cache, rate limiting and live run-event fan-out — not for jobs.

## Alternatives considered
- **Celery** — rejected: sync worker model, an extra broker on the critical path.
- **Taskiq** — viable; rejected in favour of fewer moving parts.

## Consequences
- One fewer process and no broker in the job path; a queued job cannot be lost while
  PostgreSQL is up.
- Job throughput is bounded by PostgreSQL (thousands/second), far beyond need.
- Procrastinate's schema is managed by its own migrations, applied by our Alembic
  baseline in a dedicated `procrastinate` schema.
