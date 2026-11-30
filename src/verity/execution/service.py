"""Runs: creation, in-process execution as asyncio tasks, events, cancellation.

M4 executes runs inside the API process. On startup, runs left queued/running by a
previous process are marked failed ("interrupted"). M5 moves execution to the worker
with leases and resumable steps (ADR-0006, ADR-0007).
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verity.db import Database
from verity.execution.hub import RunEventHub
from verity.execution.models import RunEventRow, RunRow
from verity.execution.schemas import Run, RunEvent
from verity.kernel.errors import NotFoundError, VerityError
from verity.kernel.ids import new_id
from verity.observability import get_logger

log = get_logger(__name__)
ACTIVE = ("queued", "running")


@dataclass
class RunContext:
    """Handed to the function a run executes."""

    run_id: UUID
    user_id: UUID
    conversation_id: UUID | None
    options: dict[str, Any]
    _service: "RunService"
    usage: dict[str, Any] = field(default_factory=dict)

    async def emit(self, type_: str, data: dict[str, Any]) -> None:
        await self._service.emit(self.run_id, type_, data)

    def add_event(self, session: AsyncSession, type_: str, data: dict[str, Any]) -> None:
        """Add an event inside the caller's transaction; call ``notify`` after commit."""
        session.add(RunEventRow(run_id=self.run_id, type=type_, data=data))

    def notify(self) -> None:
        self._service.hub.notify(self.run_id)


RunFunction = Callable[[RunContext], Awaitable[None]]


class RunService:
    def __init__(self, db: Database, hub: RunEventHub) -> None:
        self._db = db
        self.hub = hub
        self._tasks: dict[UUID, asyncio.Task[None]] = {}
        self._shutting_down = False

    # ------------------------------------------------------------------ creation
    def create(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        trigger_kind: str,
        conversation_id: UUID | None = None,
        options: dict[str, Any] | None = None,
    ) -> RunRow:
        """Add a queued run in the caller's transaction."""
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
        return row

    def start(self, run: RunRow, fn: RunFunction) -> None:
        """Execute ``fn`` for a committed, queued run as a background task."""
        ctx = RunContext(run.id, run.user_id, run.conversation_id, dict(run.options), self)
        task = asyncio.create_task(self._execute(ctx, fn), name=f"run-{run.id}")
        self._tasks[run.id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(run.id, None))

    async def _execute(self, ctx: RunContext, fn: RunFunction) -> None:
        try:
            await self._transition(ctx.run_id, "running", "run.started", {}, started=True)
            await fn(ctx)
        except asyncio.CancelledError:
            if self._shutting_down:
                await self._finish(
                    ctx,
                    "failed",
                    "run.failed",
                    _error("interrupted", "The server stopped while this run was in progress."),
                )
            else:
                await self._finish(ctx, "cancelled", "run.cancelled", None)
            return
        except VerityError as exc:
            await self._finish(ctx, "failed", "run.failed", _error(exc.code, exc.detail))
            return
        except Exception:
            log.exception("run.crashed", run_id=str(ctx.run_id))
            await self._finish(
                ctx,
                "failed",
                "run.failed",
                _error("internal_error", "The run failed unexpectedly."),
            )
            return
        await self._finish(ctx, "completed", "run.completed", None)

    # ------------------------------------------------------------------ state changes
    async def emit(self, run_id: UUID, type_: str, data: dict[str, Any]) -> None:
        async with self._db.transaction() as session:
            session.add(RunEventRow(run_id=run_id, type=type_, data=data))
        self.hub.notify(run_id)

    async def _transition(
        self, run_id: UUID, status: str, event: str, data: dict[str, Any], *, started: bool = False
    ) -> None:
        values: dict[str, Any] = {"status": status, "updated_at": datetime.now(UTC)}
        if started:
            values["started_at"] = datetime.now(UTC)
        async with self._db.transaction() as session:
            await session.execute(update(RunRow).where(RunRow.id == run_id).values(**values))
            session.add(RunEventRow(run_id=run_id, type=event, data=data))
        self.hub.notify(run_id)

    async def _finish(
        self, ctx: RunContext, status: str, event: str, error: dict[str, Any] | None
    ) -> None:
        now = datetime.now(UTC)
        data: dict[str, Any] = {"usage": ctx.usage} if status == "completed" else {}
        if error is not None:
            data["error"] = error
        # Shielded: a cancellation must not stop the run from being marked finished.
        await asyncio.shield(self._write_finish(ctx.run_id, status, event, data, error, now))
        self.hub.notify(ctx.run_id)
        log.info(
            "run.finished",
            run_id=str(ctx.run_id),
            status=status,
            error=error["code"] if error else None,
        )

    async def _write_finish(
        self,
        run_id: UUID,
        status: str,
        event: str,
        data: dict[str, Any],
        error: dict[str, Any] | None,
        now: datetime,
    ) -> None:
        async with self._db.transaction() as session:
            await session.execute(
                update(RunRow)
                .where(RunRow.id == run_id)
                .values(
                    status=status,
                    error=error,
                    usage=data.get("usage", {}),
                    finished_at=now,
                    updated_at=now,
                )
            )
            session.add(RunEventRow(run_id=run_id, type=event, data=data))

    async def cancel(self, user_id: UUID, run_id: UUID) -> Run:
        async with self._db.transaction() as session:
            row = await self._row(session, user_id, run_id, for_update=True)
            if row.status not in ACTIVE:
                return Run.model_validate(row)
            row.cancel_requested = True
            task = self._tasks.get(run_id)
            orphan = task is None
            if orphan:  # not executing in this process: finish it here
                now = datetime.now(UTC)
                row.status, row.finished_at, row.updated_at = "cancelled", now, now
                session.add(RunEventRow(run_id=run_id, type="run.cancelled", data={}))
            await session.flush()
            await session.refresh(row)
            result = Run.model_validate(row)
        if task is not None:
            task.cancel()
        else:
            self.hub.notify(run_id)
        return result

    async def recover_interrupted(self) -> int:
        """Mark runs a previous process left active as failed. Call once at startup."""
        error = _error("interrupted", "The server restarted while this run was in progress.")
        now = datetime.now(UTC)
        async with self._db.transaction() as session:
            ids = (
                (
                    await session.execute(
                        update(RunRow)
                        .where(RunRow.status.in_(ACTIVE))
                        .values(status="failed", error=error, finished_at=now, updated_at=now)
                        .returning(RunRow.id)
                    )
                )
                .scalars()
                .all()
            )
            for run_id in ids:
                session.add(RunEventRow(run_id=run_id, type="run.failed", data={"error": error}))
        if ids:
            log.warning("runs.recovered_interrupted", count=len(ids))
        return len(ids)

    async def aclose(self) -> None:
        """Stop in-flight runs; they are recorded as interrupted."""
        self._shutting_down = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # ------------------------------------------------------------------ reads
    async def get(self, user_id: UUID, run_id: UUID) -> Run:
        async with self._db.sessions() as session:
            return Run.model_validate(await self._row(session, user_id, run_id))

    async def list_runs(
        self, user_id: UUID, *, status: str | None = None, limit: int = 50
    ) -> list[Run]:
        stmt = select(RunRow).where(RunRow.user_id == user_id)
        if status is not None:
            stmt = stmt.where(RunRow.status == status)
        stmt = stmt.order_by(RunRow.created_at.desc()).limit(limit)
        async with self._db.sessions() as session:
            return [Run.model_validate(r) for r in (await session.execute(stmt)).scalars()]

    async def events_after(self, run_id: UUID, after_id: int, limit: int = 500) -> list[RunEvent]:
        async with self._db.sessions() as session:
            rows = await session.execute(
                select(RunEventRow)
                .where(RunEventRow.run_id == run_id, RunEventRow.id > after_id)
                .order_by(RunEventRow.id)
                .limit(limit)
            )
            return [RunEvent.model_validate(r) for r in rows.scalars()]

    def is_executing(self, run_id: UUID) -> bool:
        return run_id in self._tasks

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


def _error(code: str, detail: str) -> dict[str, Any]:
    return {"code": code, "detail": detail}
