from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verity.db import Base, TimestampMixin, utc_timestamp

RUN_STATUSES = ("queued", "running", "suspended", "completed", "failed", "cancelled")
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})


class RunRow(TimestampMixin, Base):
    """A unit of work (ADR-0006). Workers claim queued runs and expired leases (ADR-0022)."""

    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'suspended', 'completed', 'failed', 'cancelled')",
            name="status",
        ),
        Index("ix_runs_user_id_created_at", "user_id", text("created_at DESC")),
        Index(
            "ix_runs_active",
            "status",
            postgresql_where=text("status IN ('queued', 'running', 'suspended')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    conversation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL")
    )
    trigger_kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    cancel_requested: Mapped[bool] = mapped_column(server_default=text("false"))
    tainted: Mapped[bool] = mapped_column(server_default=text("false"))
    lease_owner: Mapped[str | None] = mapped_column(String(100))
    lease_expires_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    active_s: Mapped[float] = mapped_column(server_default=text("0"))
    started_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    finished_at: Mapped[datetime | None] = utc_timestamp(nullable=True)


class RunEventRow(Base):
    """Ordered events of a run; the SSE stream replays from here (ADR-0013)."""

    __tablename__ = "run_events"
    __table_args__ = (Index("ix_run_events_run_id_id", "run_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(50))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)


class StepRow(TimestampMixin, Base):
    """A persisted step of a run (context, one model call). Completed steps are replayed
    on resume instead of being executed again. Tool calls are recorded in
    ``tool_invocations`` (idempotency)."""

    __tablename__ = "steps"
    __table_args__ = (
        UniqueConstraint("run_id", "key", name="uq_steps_run_id_key"),
        CheckConstraint("status IN ('running', 'completed')", name="status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
