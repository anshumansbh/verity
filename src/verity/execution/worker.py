"""The worker: claims runs, executes them with heartbeated leases, and parks, re-queues or
finishes them (ADR-0022). Runs as ``verity-worker`` or embedded in the API (dev/tests)."""

import asyncio
import contextlib
import os
import socket
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from verity.config import ExecutionSettings
from verity.db import listen
from verity.execution.models import RunRow
from verity.execution.service import (
    RUNS_CHANNEL,
    LeaseLostError,
    RunContext,
    RunService,
    RunSuspended,
    error_data,
)
from verity.kernel.errors import VerityError
from verity.kernel.ids import new_id
from verity.observability import get_logger

log = get_logger(__name__)

RunFunction = Callable[[RunContext], Awaitable[None]]
Maintenance = Callable[[], Awaitable[None]]
MAX_ATTEMPTS = 5  # a run that keeps killing workers is failed, not retried forever


class Worker:
    def __init__(
        self,
        runs: RunService,
        handlers: dict[str, RunFunction],
        settings: ExecutionSettings,
        *,
        maintenance: Maintenance | None = None,
        worker_id: str | None = None,
    ) -> None:
        self._runs = runs
        self._handlers = handlers
        self._settings = settings
        self._maintenance = maintenance
        self.id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{new_id().hex[-8:]}"
        self._active: dict[UUID, asyncio.Task[None]] = {}
        self._wake = asyncio.Event()
        self._stopping = False

    @property
    def heartbeat_s(self) -> float:
        return min(self._settings.lease_s / 3, 2.0)

    async def run(self, stop: asyncio.Event) -> None:
        log.info("worker.started", worker=self.id)
        listener = asyncio.create_task(
            listen(self._runs.db, {RUNS_CHANNEL: lambda _p: self._wake.set()}, stop)
        )
        last_maintenance = 0.0
        loop = asyncio.get_running_loop()
        try:
            while not stop.is_set():
                self._wake.clear()
                await self._fill()
                if self._maintenance and loop.time() - last_maintenance > 10:
                    last_maintenance = loop.time()
                    try:
                        await self._maintenance()
                    except Exception:
                        log.exception("worker.maintenance_failed")
                waiter = asyncio.create_task(self._wake.wait())
                stopper = asyncio.create_task(stop.wait())
                await asyncio.wait(
                    {waiter, stopper},
                    timeout=self._settings.poll_interval_s,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                waiter.cancel()
                stopper.cancel()
        finally:
            await self.shutdown()
            listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listener
            log.info("worker.stopped", worker=self.id)

    async def _fill(self) -> None:
        while len(self._active) < self._settings.worker_concurrency and not self._stopping:
            try:
                row = await self._runs.claim(self.id, self._settings.lease_s)
            except Exception:
                log.exception("worker.claim_failed")
                return
            if row is None:
                return
            self._start(row)

    def _start(self, row: RunRow) -> None:
        ctx = RunContext(
            run_id=row.id,
            user_id=row.user_id,
            conversation_id=row.conversation_id,
            trigger_kind=row.trigger_kind,
            options=dict(row.options),
            attempt=row.attempts,
            tainted=row.tainted,
            worker_id=self.id,
            _service=self._runs,
            _active_base_s=row.active_s,
            usage=dict(row.usage or {}),
        )
        task = asyncio.create_task(self._execute(ctx), name=f"run-{row.id}")
        self._active[row.id] = task
        self._runs.local[row.id] = (task, ctx)

        def done(_t: asyncio.Task[None]) -> None:
            self._active.pop(row.id, None)
            self._runs.local.pop(row.id, None)
            self._wake.set()

        task.add_done_callback(done)

    async def _execute(self, ctx: RunContext) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(ctx, asyncio.current_task()))
        try:
            await self._execute_inner(ctx)
        finally:
            heartbeat.cancel()

    async def _execute_inner(self, ctx: RunContext) -> None:
        release = self._runs.release
        handler = self._handlers.get(ctx.trigger_kind)
        try:
            if ctx.attempt > MAX_ATTEMPTS:
                raise _RunFailedError(
                    "too_many_attempts", "The run was interrupted too many times."
                )
            if handler is None:
                raise _RunFailedError("no_handler", f"No handler for {ctx.trigger_kind!r} runs.")
            await ctx.emit(
                "run.started" if ctx.attempt == 1 else "run.resumed", {"attempt": ctx.attempt}
            )
            await handler(ctx)
        except asyncio.CancelledError:
            if ctx.interruption == "lease_lost":
                log.warning("run.lease_lost", run_id=str(ctx.run_id))
            elif ctx.interruption == "cancel":
                await _shielded(release(ctx, "cancelled", "run.cancelled", {}))
            else:  # worker stopping: another worker resumes from the last completed step
                await _shielded(release(ctx, "queued", "run.requeued", {}))
            return
        except RunSuspended as exc:
            await _shielded(
                release(ctx, "suspended", "run.suspended", {"reason": exc.reason, **exc.data})
            )
            return
        except LeaseLostError:
            log.warning("run.lease_lost", run_id=str(ctx.run_id))
            return
        except _RunFailedError as exc:
            await self._fail(ctx, exc.code, exc.detail)
            return
        except VerityError as exc:
            await self._fail(ctx, exc.code, exc.detail)
            return
        except Exception:
            log.exception("run.crashed", run_id=str(ctx.run_id))
            await self._fail(ctx, "internal_error", "The run failed unexpectedly.")
            return
        await _shielded(release(ctx, "completed", "run.completed", {"usage": ctx.usage}))
        log.info("run.finished", run_id=str(ctx.run_id), status="completed")

    async def _fail(self, ctx: RunContext, code: str, detail: str) -> None:
        error = error_data(code, detail)
        await _shielded(
            self._runs.release(ctx, "failed", "run.failed", {"error": error}, error=error)
        )
        log.info("run.finished", run_id=str(ctx.run_id), status="failed", error=code)

    async def _heartbeat(self, ctx: RunContext, task: "asyncio.Task[Any] | None") -> None:
        assert task is not None
        while True:
            await asyncio.sleep(self.heartbeat_s)
            try:
                cancel = await self._runs.heartbeat(ctx.run_id, self.id, self._settings.lease_s)
            except Exception:
                log.exception("run.heartbeat_failed", run_id=str(ctx.run_id))
                continue
            if cancel is None or cancel:
                ctx.interruption = "lease_lost" if cancel is None else "cancel"
                task.cancel()
                return

    async def shutdown(self) -> None:
        """Stop claiming; interrupted runs go back to the queue for another worker."""
        self._stopping = True
        tasks = list(self._active.values())
        for task in tasks:
            local = self._runs.local.get(_run_id(task))
            if local is not None and local[1].interruption is None:
                local[1].interruption = "requeue"
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class _RunFailedError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


def _run_id(task: "asyncio.Task[Any]") -> UUID:
    return UUID(task.get_name().removeprefix("run-"))


async def _shielded(aw: Awaitable[Any]) -> Any:
    """Finish a state change even if this task is cancelled again meanwhile."""
    return await asyncio.shield(asyncio.ensure_future(aw))
