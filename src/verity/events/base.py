from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from verity.kernel.ids import new_id


class DomainEvent(BaseModel):
    """Base class. Subclasses set ``event_type`` (e.g. ``"device.revoked"``) and add fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: ClassVar[str]

    id: UUID = Field(default_factory=new_id)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    user_id: UUID | None = None
