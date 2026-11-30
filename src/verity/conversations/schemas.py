from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from verity.llm import Message

Channel = Literal["cli", "android", "api"]


class Conversation(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    title: str | None
    channel: Channel
    status: Literal["active", "archived"]
    created_at: datetime
    updated_at: datetime


class StoredMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    conversation_id: UUID
    run_id: UUID | None
    message: Message
    model: str | None
    stop_reason: str | None
    created_at: datetime
