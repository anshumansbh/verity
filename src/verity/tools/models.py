from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, LargeBinary, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verity.db import Base, TimestampMixin, utc_timestamp

INVOCATION_STATUSES = (
    "awaiting_approval",  # policy asked for approval; run suspended
    "started",  # committed before execution: a crash leaves this (design-review R6)
    "succeeded",
    "failed",  # the tool ran and reported an error
    "denied",  # policy denied
    "declined",  # approval denied or expired
    "unknown",  # interrupted, non-idempotent: not retried
)


class ToolInvocationRow(TimestampMixin, Base):
    """One tool call. ``idempotency_key`` (run + step) makes a retried step return the
    recorded result instead of acting twice."""

    __tablename__ = "tool_invocations"
    __table_args__ = (
        CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in INVOCATION_STATUSES) + ")", name="status"
        ),
        Index("ix_tool_invocations_run_id", "run_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    idempotency_key: Mapped[str] = mapped_column(String(300), unique=True)
    tool_name: Mapped[str] = mapped_column(String(200))
    tool_version: Mapped[str] = mapped_column(String(50))
    risk: Mapped[str] = mapped_column(String(30))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    arguments_hash: Mapped[bytes] = mapped_column(LargeBinary)
    decision: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(30))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    duration_ms: Mapped[int | None]
    started_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
