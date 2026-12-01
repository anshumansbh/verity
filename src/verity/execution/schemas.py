from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

RunStatus = Literal["queued", "running", "suspended", "completed", "failed", "cancelled"]


class Run(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    conversation_id: UUID | None
    trigger_kind: str
    status: RunStatus
    usage: dict[str, Any]
    error: dict[str, Any] | None
    cancel_requested: bool
    tainted: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: int
    run_id: UUID
    type: str
    data: dict[str, Any]
    created_at: datetime

    @property
    def terminal(self) -> bool:
        return self.type in ("run.completed", "run.failed", "run.cancelled")
