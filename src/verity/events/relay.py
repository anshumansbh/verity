"""Delivers committed outbox events to durable handlers (at-least-once).

Rows are claimed with ``FOR UPDATE SKIP LOCKED`` so several relays can run safely.
Each event is handled in its own transaction: a failing handler leaves its event
pending (attempts and last error recorded) without blocking the others.
Runs inside the API process until the worker process exists (M5).
"""

import asyncio
import contextlib
from datetime import UTC, datetime

from sqlalchemy import select

from verity.db import Database
from verity.events.bus import EventBus
from verity.events.models import OutboxEventRow
from verity.observability import get_logger

log = get_logger("verity.events")
MAX_ATTEMPTS = 10


class OutboxRelay:
    def __init__(self, db: Database, bus: EventBus, *, batch_size: int = 100) -> None:
        self._db = db
        self._bus = bus
        self._batch_size = batch_size

    async def drain_once(self) -> int:
        """Process up to one batch. Returns the number of events marked published."""
        async with self._db.sessions() as session:
            ids = (
                (
                    await session.execute(
                        select(OutboxEventRow.id)
                        .where(
                            OutboxEventRow.published_at.is_(None),
                            OutboxEventRow.attempts < MAX_ATTEMPTS,
                        )
                        .order_by(OutboxEventRow.occurred_at)
                        .limit(self._batch_size)
                    )
                )
                .scalars()
                .all()
            )
        published = 0
        for event_id in ids:
            published += await self._deliver(event_id)
        return published

    async def _deliver(self, event_id: object) -> int:
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(OutboxEventRow)
                    .where(OutboxEventRow.id == event_id, OutboxEventRow.published_at.is_(None))
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if row is None:  # taken by another relay, or already published
                return 0
            handlers = self._bus.durable_handlers(row.type)
            event = self._bus.decode(row.type, row.payload) if handlers else None
            try:
                async with session.begin_nested():
                    for handler in handlers:
                        await handler(session, event)
            except Exception as exc:
                row.attempts += 1
                row.last_error = f"{type(exc).__name__}: {exc}"[:1000]
                log.warning(
                    "events.handler_failed",
                    event_type=row.type,
                    event_id=str(row.id),
                    attempts=row.attempts,
                    error_type=type(exc).__name__,
                )
                return 0
            row.published_at = datetime.now(UTC)
            return 1

    async def run(self, stop: asyncio.Event, interval_s: float) -> None:
        """Poll until ``stop`` is set. Errors are logged; the loop keeps going."""
        while not stop.is_set():
            try:
                while await self.drain_once() == self._batch_size:
                    pass
            except Exception:
                log.exception("events.relay_error")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=interval_s)
