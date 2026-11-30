"""Per-call usage and cost records, daily budget enforcement and reporting."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import CheckConstraint, Index, Integer, Numeric, String, func, select
from sqlalchemy.orm import Mapped, mapped_column

from verity.db import Base, Database, utc_timestamp
from verity.kernel.ids import new_id
from verity.llm.errors import BudgetExceededError
from verity.llm.types import Usage

Outcome = Literal["success", "error", "refusal"]


class ModelUsageRow(Base):
    __tablename__ = "model_usage"
    __table_args__ = (
        CheckConstraint("outcome IN ('success', 'error', 'refusal')", name="outcome"),
        Index("ix_model_usage_created_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    purpose: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(100))
    profile: Mapped[str | None] = mapped_column(String(50))
    run_id: Mapped[UUID | None] = mapped_column(index=True)
    step_id: Mapped[UUID | None]
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    cache_read_tokens: Mapped[int] = mapped_column(Integer)
    cache_write_tokens: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(20))
    error_code: Mapped[str | None] = mapped_column(String(50))
    request_id: Mapped[str | None] = mapped_column(String(100))


@dataclass(frozen=True)
class UsageLine:
    day: date
    model: str
    purpose: str
    calls: int
    errors: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


@dataclass(frozen=True)
class UsageSummary:
    since: date
    total_cost_usd: Decimal
    today_cost_usd: Decimal
    daily_limit_usd: Decimal
    lines: list[UsageLine]


def _start_of_today() -> datetime:
    return datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)


class UsageRecorder:
    """Writes in its own transaction: usage is kept even if the caller rolls back."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def record(
        self,
        *,
        purpose: str,
        provider: str,
        model: str,
        usage: Usage,
        cost_usd: Decimal,
        latency_ms: int,
        outcome: Outcome,
        profile: str | None = None,
        run_id: UUID | None = None,
        step_id: UUID | None = None,
        error_code: str | None = None,
        request_id: str | None = None,
    ) -> None:
        async with self._db.transaction() as session:
            session.add(
                ModelUsageRow(
                    id=new_id(),
                    purpose=purpose,
                    provider=provider,
                    model=model,
                    profile=profile,
                    run_id=run_id,
                    step_id=step_id,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    cost_usd=cost_usd,
                    latency_ms=latency_ms,
                    outcome=outcome,
                    error_code=error_code,
                    request_id=request_id,
                )
            )

    async def spent_today(self) -> Decimal:
        async with self._db.sessions() as session:
            total = (
                await session.execute(
                    select(func.coalesce(func.sum(ModelUsageRow.cost_usd), 0)).where(
                        ModelUsageRow.created_at >= _start_of_today()
                    )
                )
            ).scalar_one()
        return Decimal(total)

    async def check_budget(self, limit_usd: Decimal) -> None:
        """Refuse new calls once today's spend reaches the limit. A call already in
        flight can overshoot it by its own cost."""
        spent = await self.spent_today()
        if spent >= limit_usd:
            raise BudgetExceededError(
                f"Daily model budget reached (${spent:.4f} of ${limit_usd:.2f}, UTC day). "
                "Raise llm.daily_cost_limit_usd or wait until tomorrow.",
                spent_usd=str(spent),
                limit_usd=str(limit_usd),
            )

    async def summary(self, *, days: int, daily_limit_usd: Decimal) -> UsageSummary:
        since = _start_of_today() - timedelta(days=days - 1)
        day = func.date(func.timezone("UTC", ModelUsageRow.created_at))
        stmt = (
            select(
                day,
                ModelUsageRow.model,
                ModelUsageRow.purpose,
                func.count(),
                func.count().filter(ModelUsageRow.outcome == "error"),
                func.sum(
                    ModelUsageRow.input_tokens
                    + ModelUsageRow.cache_read_tokens
                    + ModelUsageRow.cache_write_tokens
                ),
                func.sum(ModelUsageRow.output_tokens),
                func.sum(ModelUsageRow.cost_usd),
            )
            .where(ModelUsageRow.created_at >= since)
            .group_by(day, ModelUsageRow.model, ModelUsageRow.purpose)
            .order_by(day.desc(), ModelUsageRow.model, ModelUsageRow.purpose)
        )
        async with self._db.sessions() as session:
            rows = (await session.execute(stmt)).all()
        lines = [
            UsageLine(d, m, p, int(c), int(e), int(i or 0), int(o or 0), Decimal(cost or 0))
            for d, m, p, c, e, i, o, cost in rows
        ]
        today = datetime.now(UTC).date()
        return UsageSummary(
            since=since.date(),
            total_cost_usd=sum((ln.cost_usd for ln in lines), Decimal(0)),
            today_cost_usd=sum((ln.cost_usd for ln in lines if ln.day == today), Decimal(0)),
            daily_limit_usd=daily_limit_usd,
            lines=lines,
        )
