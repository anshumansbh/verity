from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ApprovalStatus = Literal["pending", "approved", "denied", "expired", "cancelled"]


class Approval(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    run_id: UUID
    tool_name: str
    risk: str
    summary: str
    arguments_preview: dict[str, Any]
    status: ApprovalStatus
    remember: bool
    expires_at: datetime
    decided_at: datetime | None
    created_at: datetime


class RuleMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: str | None = Field(default=None, max_length=200, description="Glob, e.g. 'email.*'")
    risk: list[str] | None = None
    trigger_kind: str | None = Field(default=None, max_length=30)
    tainted: bool | None = None


class PolicyRule(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    priority: int
    match: dict[str, Any]
    effect: Literal["allow", "require_approval", "deny"]
    source: str
    description: str | None
    expires_at: datetime | None
    created_at: datetime
