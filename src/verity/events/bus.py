"""Event bus.

``publish(session, event)``:
1. writes the event to ``outbox_events`` in the caller's transaction, and
2. awaits *in-process* handlers immediately, in the same transaction (they must be quick
   and may write to the database; if they raise, the whole transaction fails).

*Durable* handlers are invoked later by the OutboxRelay, only for committed events,
at-least-once, so they must be idempotent.
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from verity.events.base import DomainEvent
from verity.events.models import OutboxEventRow

EventHandler = Callable[[AsyncSession, Any], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._types: dict[str, type[DomainEvent]] = {}
        self._inline: defaultdict[str, list[EventHandler]] = defaultdict(list)
        self._durable: defaultdict[str, list[EventHandler]] = defaultdict(list)

    def register(self, event_cls: type[DomainEvent]) -> None:
        existing = self._types.get(event_cls.event_type)
        if existing is not None and existing is not event_cls:
            raise ValueError(f"event type {event_cls.event_type!r} registered twice")
        self._types[event_cls.event_type] = event_cls

    def subscribe(
        self, event_cls: type[DomainEvent], handler: EventHandler, *, durable: bool = False
    ) -> None:
        self.register(event_cls)
        (self._durable if durable else self._inline)[event_cls.event_type].append(handler)

    async def publish(self, session: AsyncSession, event: DomainEvent) -> None:
        self.register(type(event))
        session.add(
            OutboxEventRow(
                id=event.id,
                type=event.event_type,
                user_id=event.user_id,
                payload=event.model_dump(mode="json"),
                occurred_at=event.occurred_at,
            )
        )
        for handler in self._inline[event.event_type]:
            await handler(session, event)

    def durable_handlers(self, event_type: str) -> list[EventHandler]:
        return list(self._durable.get(event_type, ()))

    def decode(self, event_type: str, payload: dict[str, Any]) -> DomainEvent | None:
        event_cls = self._types.get(event_type)
        return None if event_cls is None else event_cls.model_validate(payload)
