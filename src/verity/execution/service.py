"""Runs: creation, events, steps, cancellation, and the lease-guarded state changes the
worker makes (ADR-0006, ADR-0022). Execution itself lives in ``worker.py``."""

import asyncio
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from verity.db import Database, notify
from verity.execution.hub import RunEventHub
from verity.execution.models import RunEventRow, RunRow, StepRow
from verity.execution.schemas import Run, RunEvent
from verity.kernel.errors import NotFoundError
from verity.kernel.ids import new_id

RUNS_CHANNEL = "verity_runs"  # payload: '' (work available)
EVENTS_CHANNEL = "verity_run_events"  # payload: run id
ACTIVE = ("queued", "running", "suspended")
Interruption = Literal["cancel", "requeue", "lease_lost"]


class RunSuspended(Exception):  # noqa: N818 - control flow, not an error
    """Raised inside a run to park it (e.g. waiting for an approval). The worker releases
    the lease; whoever resolves the wait re-queues the run."""

    def __init__(self, reason: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.data = data or {}


class LeaseLostError(Exception):
    """This worker no longer owns the run; another one may be executing it."""


@dataclass
class RunContext:
    """Handed to the function a run executes. All writes go through the lease guard."""

    run_id: UUID
    user_id: UUID
    conversation_id: UUID | None
    trigger_kind: str
    options: dict[str, Any]
    attempt: int
    tainted: bool
    worker_id: str
    _service: "RunService"
    _active_base_s: float = 0.0
    _claimed_at: float = field(default_factory=time.monotonic)
    usage: dict[str, Any] = field(default_factory=dict)
    interruption: Interruption | None = None

    @property
    def active_s(self) -> float:
        return self._active_base_s + (time.monotonic() - self._claimed_at)

    async def guard(self, session: AsyncSession) -> None:
        """Lock the run row and check this worker still holds the lease."""
        owner = (
            await session.execute(
                select(RunRow.lease_owner).where(RunRow.id == self.run_id).with_for_update()
            )
        ).scalar_one_or_none()
        if owner != self.worker_id:
            raise LeaseLostError(str(self.run_id))

    async def emit(self, type_: str, data: dict[str, Any]) -> None:
        async with self._service.db.transaction() as session:
            await self.add_event(session, type_, data)
        self.notify()

    async def add_event(self, session: AsyncSession, type_: str, data: dict[str, Any]) -> None:
        """Add an event inside the caller's transaction; call ``notify`` after commit."""
        await self._service.add_event(session, self.run_id, type_, data)

    def notify(self) -> None:
        self._service.hub.notify(self.run_id)

    async def step(self, key: str) -> dict[str, Any] | None:
        """Output of a completed step, or None."""
        async with self._service.db.sessions() as session:
            row = (
                await session.execute(
                    select(StepRow).where(
                        StepRow.run_id == self.run_id,
                        StepRow.key == key,
                        StepRow.status == "completed",
                    )
                )
            ).scalar_one_or_none()
            return dict(row.data) if row is not None else None

    async def complete_step(
        self, key: str, kind: str, data: dict[str, Any], *, session: AsyncSession | None = None
    ) -> None:
        if session is None:
            async with self._service.db.transaction() as own:
                await self.complete_step(key, kind, data, session=own)
            return
        await self.guard(session)
        await session.execute(
            text(
                "INSERT INTO steps (id, run_id, key, kind, status, data) "
                "VALUES (:id, :run, :key, :kind, 'completed', CAST(:data AS jsonb)) "
                "ON CONFLICT (run_id, key) DO UPDATE SET status = 'completed', "
                "data = EXCLUDED.data, updated_at = now()"
            ),
            {
                "id": new_id(),
                "run": self.run_id,
                "key": key,
                "kind": kind,
                "data": _json(data),
            },
        )

    async def count_steps(self, kind: str) -> int:
        async with self._service.db.sessions() as session:
            return int(
                (
                    await session.execute(
                        text("SELECT count(*) FROM steps WHERE run_id = :r AND kind = :k"),
                        {"r": self.run_id, "k": kind},
                    )
                ).scalar_one()
            )

    async def mark_tainted(self, session: AsyncSession) -> None:
        if not self.tainted:
            await session.execute(
                update(RunRow).where(RunRow.id == self.run_id).values(tainted=True)
            )
            self.tainted = True


def _json(data: dict[str, Any]) -> str:
    import json

    return json.dumps(data, default=str)


class RunService:
    def __init__(self, db: Database, hub: RunEventHub) -> None:
        self.db = db
        self.hub = hub
        # Runs executing in this process (embedded worker), for immediate cancellation.
        self.local: dict[UUID, tuple[asyncio.Task[None], RunContext]] = {}

    # ------------------------------------------------------------------ creation
    async def create(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        trigger_kind: str,
        conversation_id: UUID | None = None,
        options: dict[str, Any] | None = None,
    ) -> RunRow:
        """Add a queued run in the caller's transaction; workers are woken on commit."""
        row = RunRow(
            id=new_id(),
            user_id=user_id,
            conversation_id=conversation_id,
            trigger_kind=trigger_kind,
            status="queued",
            options=options or {},
            usage={},
        )
        session.add(row)
        await notify(session, RUNS_CHANNEL)
        return row

    async def add_event(
        self, session: AsyncSession, run_id: UUID, type_: str, data: dict[str, Any]
    ) -> None:
        session.add(RunEventRow(run_id=run_id, type=type_, data=data))
        await notify(session, EVENTS_CHANNEL, str(run_id))

    async def requeue(self, session: AsyncSession, run_id: UUID) -> bool:
        """Put a suspended run back in the queue (e.g. after an approval decision)."""
        result = await session.execute(
            update(RunRow)
            .where(RunRow.id == run_id, RunRow.status == "suspended")
            .values(status="queued", updated_at=datetime.now(UTC))
            .returning(RunRow.id)
        )
        if result.scalar_one_or_none() is None:
            return False
        await notify(session, RUNS_CHANNEL)
        return True

    # ------------------------------------------------------------------ worker side
    async def claim(self, worker_id: str, lease_s: float) -> RunRow | None:
        """Claim the oldest queued run, or a running one whose lease expired."""
        async with self.db.transaction() as session:
            run_id = (
                await session.execute(
                    text(
                        "UPDATE runs SET status = 'running', lease_owner = :owner, "
                        "lease_expires_at = now() + make_interval(secs => :lease), "
                        "attempts = attempts + 1, started_at = coalesce(started_at, now()), "
                        "updated_at = now() "
                        "WHERE id = (SELECT id FROM runs WHERE status = 'queued' "
                        "OR (status = 'running' AND lease_expires_at < now()) "
                        "ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id"
                    ),
                    {"owner": worker_id, "lease": lease_s},
                )
            ).scalar_one_or_none()
            if run_id is None:
                return None
            row = await session.get(RunRow, run_id, populate_existing=True)
            assert row is not None
            return row

    async def heartbeat(self, run_id: UUID, worker_id: str, lease_s: float) -> bool | None:
        """Extend the lease. Returns cancel_requested, or None if the lease was lost."""
        async with self.db.transaction() as session:
            result = await session.execute(
                text(
                    "UPDATE runs SET lease_expires_at = now() + make_interval(secs => :lease) "
                    "WHERE id = :id AND lease_owner = :owner AND status = 'running' "
                    "RETURNING cancel_requested"
                ),
                {"id": run_id, "owner": worker_id, "lease": lease_s},
            )
            value = result.scalar_one_or_none()
            return None if value is None else bool(value)

    async def release(
        self,
        ctx: RunContext,
        status: Literal["queued", "suspended", "completed", "failed", "cancelled"],
        event: str,
        data: dict[str, Any],
        *,
        error: dict[str, Any] | None = None,
    ) -> bool:
        """Leave ``running`` (lease-guarded). False if another worker owns the run."""
        now = datetime.now(UTC)
        values: dict[str, Any] = {
            "status": status,
            "lease_owner": None,
            "lease_expires_at": None,
            "active_s": ctx.active_s,
            "updated_at": now,
        }
        if status in ("completed", "failed", "cancelled"):
            values.update(finished_at=now, error=error, usage=ctx.usage)
        async with self.db.transaction() as session:
            result = await session.execute(
                update(RunRow)
                .where(RunRow.id == ctx.run_id, RunRow.lease_owner == ctx.worker_id)
                .values(**values)
                .returning(RunRow.id)
            )
            if result.scalar_one_or_none() is None:
                return False
            await self.add_event(session, ctx.run_id, event, data)
            if status == "queued":
                await notify(session, RUNS_CHANNEL)
        self.hub.notify(ctx.run_id)
        return True

    # ------------------------------------------------------------------ owner actions
    async def cancel(self, user_id: UUID, run_id: UUID) -> Run:
        async with self.db.transaction() as session:
            row = await self._row(session, user_id, run_id, for_update=True)
            if row.status not in ACTIVE:
                return Run.model_validate(row)
            row.cancel_requested = True
            if row.status in ("queued", "suspended"):  # nobody executing: finish it here
                now = datetime.now(UTC)
                row.status, row.finished_at, row.updated_at = "cancelled", now, now
                await self.add_event(session, run_id, "run.cancelled", {})
            await session.flush()
            await session.refresh(row)
            result = Run.model_validate(row)
        local = self.local.get(run_id)
        if local is not None and result.status == "running":  # executing here: stop now
            task, ctx = local
            ctx.interruption = "cancel"
            task.cancel()
        self.hub.notify(run_id)
        return result

    # ------------------------------------------------------------------ reads
    async def get(self, user_id: UUID, run_id: UUID) -> Run:
        async with self.db.sessions() as session:
            return Run.model_validate(await self._row(session, user_id, run_id))

    async def list_runs(
        self, user_id: UUID, *, status: str | None = None, limit: int = 50
    ) -> list[Run]:
        stmt = select(RunRow).where(RunRow.user_id == user_id)
        if status is not None:
            stmt = stmt.where(RunRow.status == status)
        stmt = stmt.order_by(RunRow.created_at.desc()).limit(limit)
        async with self.db.sessions() as session:
            return [Run.model_validate(r) for r in (await session.execute(stmt)).scalars()]

    async def events_after(self, run_id: UUID, after_id: int, limit: int = 500) -> list[RunEvent]:
        async with self.db.sessions() as session:
            rows = await session.execute(
                select(RunEventRow)
                .where(RunEventRow.run_id == run_id, RunEventRow.id > after_id)
                .order_by(RunEventRow.id)
                .limit(limit)
            )
            return [RunEvent.model_validate(r) for r in rows.scalars()]

    async def _row(
        self, session: AsyncSession, user_id: UUID, run_id: UUID, *, for_update: bool = False
    ) -> RunRow:
        stmt = select(RunRow).where(RunRow.id == run_id, RunRow.user_id == user_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise NotFoundError("No such run.")
        return row


def error_data(code: str, detail: str) -> dict[str, Any]:
    return {"code": code, "detail": detail}
