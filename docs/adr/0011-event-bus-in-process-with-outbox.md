# ADR-0011: In-process event bus with transactional outbox; Redis holds no source of truth

- Status: Proposed
- Date: 2026-12-01

## Context
Modules need to react to each other's changes (approval decided → resume run;
connection expired → mark skills unavailable) without direct coupling. A broker
(Kafka, RabbitMQ) is unjustified at this scale.

## Decision
- Typed domain events published through `verity.events.EventBus`.
- Synchronous in-process handlers for same-transaction reactions; durable handlers fed
  from an `outbox_events` table written in the same transaction and relayed by the
  worker.
- Redis is used for cache, rate limits, queue transport and pub/sub of live run events;
  everything in Redis must be reconstructible from PostgreSQL.

## Consequences
At-least-once delivery for durable handlers; handlers must be idempotent.
