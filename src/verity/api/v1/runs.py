"""Runs: status, cancellation and the SSE event stream (ADR-0013)."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from verity.api.auth import CurrentPrincipal
from verity.api.deps import ContainerDep
from verity.execution import Run, RunEvent, RunStatus

router = APIRouter(tags=["runs"])


class RunView(BaseModel):
    id: UUID
    conversation_id: UUID | None
    trigger_kind: str
    status: RunStatus
    usage: dict[str, Any]
    error: dict[str, Any] | None
    cancel_requested: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    events_url: str


class RunList(BaseModel):
    items: list[RunView]


def run_view(run: Run) -> RunView:
    return RunView(**run.model_dump(), events_url=f"/v1/runs/{run.id}/events")


@router.get("/runs", response_model=RunList)
async def list_runs(
    principal: CurrentPrincipal,
    container: ContainerDep,
    status_: Annotated[RunStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> RunList:
    runs = await container.runs.list_runs(principal.user.id, status=status_, limit=limit)
    return RunList(items=[run_view(r) for r in runs])


@router.get("/runs/{run_id}", response_model=RunView)
async def get_run(run_id: UUID, principal: CurrentPrincipal, container: ContainerDep) -> RunView:
    return run_view(await container.runs.get(principal.user.id, run_id))


@router.post("/runs/{run_id}/cancel", response_model=RunView, status_code=status.HTTP_202_ACCEPTED)
async def cancel_run(run_id: UUID, principal: CurrentPrincipal, container: ContainerDep) -> RunView:
    """Request cancellation. Text already streamed is kept in the conversation."""
    return run_view(await container.runs.cancel(principal.user.id, run_id))


def _sse(event: RunEvent) -> str:
    payload = {"run_id": str(event.run_id), "seq": event.id, **event.data}
    return f"id: {event.id}\nevent: {event.type}\ndata: {json.dumps(payload)}\n\n"


@router.get(
    "/runs/{run_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def run_events(
    run_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    container: ContainerDep,
    last_event_id: Annotated[str | None, Header()] = None,
    after: Annotated[int | None, Query(ge=0, description="Resume after this seq")] = None,
) -> StreamingResponse:
    """Server-Sent Events for a run, from the beginning or after ``Last-Event-ID``.
    Closing the stream does not cancel the run. Ends after the terminal event."""
    run = await container.runs.get(principal.user.id, run_id)  # 404 for other users' runs
    cursor = after if after is not None else _parse_id(last_event_id)
    runs = container.runs
    keepalive = container.settings.chat.sse_keepalive_s

    async def stream() -> AsyncIterator[str]:
        nonlocal cursor
        yield "retry: 2000\n\n"
        while True:
            wake = runs.hub.listener(run.id)  # before reading: no lost wake-ups
            events = await runs.events_after(run.id, cursor)
            for event in events:
                cursor = event.id
                yield _sse(event)
                if event.terminal:
                    return
            if events:
                continue
            if not runs.is_executing(run.id):
                # Not running here (finished, or orphaned before a restart was recovered).
                current = await runs.get(principal.user.id, run.id)
                if current.status in ("completed", "failed", "cancelled"):
                    final = await runs.events_after(run.id, cursor)
                    for event in final:
                        yield _sse(event)
                    return
            if await request.is_disconnected():
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=keepalive)
                continue
            yield ": keepalive\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _parse_id(value: str | None) -> int:
    try:
        return max(0, int(value)) if value else 0
    except ValueError:
        return 0
