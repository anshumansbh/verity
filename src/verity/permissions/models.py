from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, LargeBinary, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verity.db import Base, TimestampMixin, utc_timestamp


class PolicyRuleRow(TimestampMixin, Base):
    __tablename__ = "policy_rules"
    __table_args__ = (
        CheckConstraint("effect IN ('allow', 'require_approval', 'deny')", name="effect"),
        CheckConstraint("source IN ('user', 'skill_default', 'approval_grant')", name="source"),
        Index("ix_policy_rules_user_id_priority", "user_id", "priority"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    priority: Mapped[int]
    match: Mapped[dict[str, Any]] = mapped_column(JSONB)
    effect: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(20))
    description: Mapped[str | None] = mapped_column(String(500))
    expires_at: Mapped[datetime | None] = utc_timestamp(nullable=True)


class ApprovalRow(TimestampMixin, Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'denied', 'expired', 'cancelled')", name="status"
        ),
        Index("ix_approval_requests_user_id_status", "user_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    tool_invocation_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_invocations.id", ondelete="CASCADE"), unique=True
    )
    tool_name: Mapped[str] = mapped_column(String(200))
    risk: Mapped[str] = mapped_column(String(30))
    summary: Mapped[str] = mapped_column(String(1000))
    arguments_preview: Mapped[dict[str, Any]] = mapped_column(JSONB)
    arguments_hash: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"))
    decided_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    remember: Mapped[bool] = mapped_column(server_default=text("false"))
    expires_at: Mapped[datetime] = utc_timestamp()
