"""Wakes SSE readers when a run gets new events.

Events are always read from ``run_events`` (one path for replay and live); the hub only
says "look again". Take ``listener()`` *before* querying, then wait on it: a notify that
lands between the query and the wait still wakes the reader.

In-process only — the API process runs chat turns itself until the M5 worker exists;
then this becomes PostgreSQL LISTEN/NOTIFY.
"""

import asyncio
from uuid import UUID


class RunEventHub:
    def __init__(self) -> None:
        self._waiters: dict[UUID, asyncio.Event] = {}

    def listener(self, run_id: UUID) -> asyncio.Event:
        return self._waiters.setdefault(run_id, asyncio.Event())

    def notify(self, run_id: UUID) -> None:
        event = self._waiters.pop(run_id, None)
        if event is not None:
            event.set()
