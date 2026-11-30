"""Domain events: in-process subscribers plus a transactional outbox (ADR-0011)."""

from verity.events.base import DomainEvent
from verity.events.bus import EventBus, EventHandler
from verity.events.relay import OutboxRelay

__all__ = ["DomainEvent", "EventBus", "EventHandler", "OutboxRelay"]
