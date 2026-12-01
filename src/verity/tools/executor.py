"""The only path to a tool (security-model §5): resolve → validate → idempotency →
policy → approval → execute → record. Results are returned to the model; failures are
error results, not exceptions, so the model can react."""

import asyncio
import hashlib
import json
import time
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select

from verity.audit import AuditLog
from verity.config import ToolSettings
from verity.db import Database
from verity.execution import RunContext, RunSuspended
from verity.kernel.errors import VerityError
from verity.kernel.ids import new_id
from verity.llm import ToolCallPart, ToolResultPart
from verity.llm.untrusted import untrusted_block
from verity.observability import get_logger
from verity.permissions import Effect, PermissionService, PolicyEngine, Subject
from verity.tools.base import Tool, ToolContext, ToolOutput
from verity.tools.models import ToolInvocationRow
from verity.tools.registry import ToolRegistry

log = get_logger(__name__)


def arguments_hash(arguments: dict[str, Any]) -> bytes:
    return hashlib.sha256(
        json.dumps(arguments, sort_keys=True, separators=(",", ":")).encode()
    ).digest()


def _result(call: ToolCallPart, content: str, *, is_error: bool = False) -> ToolResultPart:
    return ToolResultPart(tool_call_id=call.id, content=content, is_error=is_error)


class ToolExecutor:
    def __init__(
        self,
        db: Database,
        registry: ToolRegistry,
        policy: PolicyEngine,
        permissions: PermissionService,
        audit: AuditLog,
        settings: ToolSettings,
    ) -> None:
        self._db = db
        self.registry = registry
        self._policy = policy
        self._permissions = permissions
        self._audit = audit
        self._settings = settings

    async def invoke(
        self,
        ctx: RunContext,
        call: ToolCallPart,
        *,
        step_key: str,
        allowed: Collection[str],
    ) -> ToolResultPart:
        tool = self.registry.get(call.name) if call.name in allowed else None
        if tool is None:
            return _result(call, f"Unknown tool {call.name!r}.", is_error=True)
        try:
            args = tool.input_model.model_validate(call.arguments)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}"
                for e in exc.errors(include_url=False)
            )
            return _result(call, f"Invalid arguments: {problems}", is_error=True)

        arguments = args.model_dump(mode="json")
        digest = arguments_hash(arguments)
        key = f"{ctx.run_id}:{step_key}"
        suspend: dict[str, Any] | None = None
        early: ToolResultPart | None = None

        async with self._db.transaction() as session:
            await ctx.guard(session)
            inv = (
                await session.execute(
                    select(ToolInvocationRow)
                    .where(ToolInvocationRow.idempotency_key == key)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inv is None:
                decision = await self._policy.evaluate(
                    session,
                    Subject(ctx.user_id, tool.name, tool.risk.value, ctx.trigger_kind, ctx.tainted),
                )
                inv = ToolInvocationRow(
                    id=new_id(),
                    run_id=ctx.run_id,
                    idempotency_key=key,
                    tool_name=tool.name,
                    tool_version=tool.version,
                    risk=tool.risk.value,
                    arguments=arguments,
                    arguments_hash=digest,
                    decision=decision.as_dict(),
                    status="started",
                )
                session.add(inv)
                if decision.effect == Effect.DENY:
                    inv.status = "denied"
                    await self._audit.record(
                        session,
                        actor=f"run:{ctx.run_id}",
                        action="tool.denied",
                        target=f"tool:{tool.name}",
                        outcome="denied",
                        details={"reason": decision.reason},
                    )
                    early = _result(
                        call, f"Not permitted by policy ({decision.reason}).", is_error=True
                    )
                elif decision.effect == Effect.REQUIRE_APPROVAL:
                    inv.status = "awaiting_approval"
                    await session.flush()
                    summary = tool.summarize(args)
                    approval = self._permissions.request(
                        session,
                        user_id=ctx.user_id,
                        run_id=ctx.run_id,
                        invocation_id=inv.id,
                        tool_name=tool.name,
                        risk=tool.risk.value,
                        summary=summary,
                        preview=arguments,
                        arguments_hash=digest,
                    )
                    await ctx.add_event(
                        session,
                        "approval.requested",
                        {
                            "approval_id": str(approval.id),
                            "tool": tool.name,
                            "risk": tool.risk.value,
                            "summary": summary,
                            "reason": decision.reason,
                            "expires_at": approval.expires_at.isoformat(),
                        },
                    )
                    suspend = {"approval_id": str(approval.id)}
            else:
                early, suspend = await self._resume(session, ctx, tool, call, inv, digest)

            if early is None and suspend is None:
                inv.status = "started"
                inv.started_at = datetime.now(UTC)
                await ctx.add_event(
                    session,
                    "tool.started",
                    {"call_id": call.id, "tool": tool.name, "summary": tool.summarize(args)},
                )
        ctx.notify()
        if suspend is not None:
            raise RunSuspended("approval", suspend)
        if early is not None:
            return early
        return await self._execute(ctx, tool, args, call, inv.id, key)

    async def _resume(
        self,
        session: Any,
        ctx: RunContext,
        tool: Tool[Any],
        call: ToolCallPart,
        inv: ToolInvocationRow,
        digest: bytes,
    ) -> tuple[ToolResultPart | None, dict[str, Any] | None]:
        """An invocation already exists for this step: return its outcome, wait, or
        (only when safe) run it."""
        if inv.arguments_hash != digest:  # a step must replay identical arguments
            return _result(call, "Tool arguments changed on replay.", is_error=True), None
        if inv.status in ("succeeded", "failed", "denied", "declined", "unknown"):
            stored = inv.result or {"content": "Not executed.", "is_error": True}
            return _result(call, str(stored["content"]), is_error=bool(stored["is_error"])), None
        if inv.status == "awaiting_approval":
            approval = await self._permissions.for_invocation(session, inv.id)
            if approval.status == "pending":
                return None, {"approval_id": str(approval.id)}
            if approval.status == "approved" and approval.arguments_hash == digest:
                return None, None
            inv.status = "declined"
            content = f"The owner did not approve this action ({approval.status})."
            inv.result = {"content": content, "is_error": True}
            return _result(call, content, is_error=True), None
        # status 'started': a previous attempt was interrupted mid-execution.
        if tool.idempotent:
            return None, None
        inv.status = "unknown"
        content = (
            "This action was interrupted and its outcome is unknown; it was not retried "
            "automatically. Tell the owner and let them check before trying again."
        )
        inv.result = {"content": content, "is_error": True}
        log.warning("tool.outcome_unknown", run_id=str(ctx.run_id), tool=tool.name)
        return _result(call, content, is_error=True), None

    async def _execute(
        self,
        ctx: RunContext,
        tool: Tool[Any],
        args: Any,
        call: ToolCallPart,
        invocation_id: Any,
        key: str,
    ) -> ToolResultPart:
        started = time.monotonic()
        timeout = tool.timeout_s or self._settings.default_timeout_s
        tool_ctx = ToolContext(
            run_id=ctx.run_id,
            user_id=ctx.user_id,
            idempotency_key=key,
            timezone=str(ctx.options.get("timezone", "UTC")),
        )
        output: ToolOutput | None = None
        error: str | None = None
        try:
            output = await asyncio.wait_for(tool.run(args, tool_ctx), timeout=timeout)
        except TimeoutError:
            error = f"Timed out after {timeout:g} s."
        except VerityError as exc:
            error = exc.detail
        except Exception:
            log.exception("tool.crashed", tool=tool.name, run_id=str(ctx.run_id))
            error = "The tool failed unexpectedly."
        duration_ms = round((time.monotonic() - started) * 1000)

        if output is not None:
            content = output.content
            if tool.untrusted_output:
                content = untrusted_block(content, source=f"tool:{tool.name}").text
            stored = {"content": content, "data": output.data, "is_error": False}
        else:
            content = f"Tool error: {error}"
            stored = {"content": content, "is_error": True}

        async def record() -> None:
            async with self._db.transaction() as session:
                await ctx.guard(session)
                inv = await session.get(ToolInvocationRow, invocation_id, with_for_update=True)
                assert inv is not None
                inv.status = "succeeded" if output is not None else "failed"
                inv.result = stored
                inv.error = {"detail": error} if error else None
                inv.duration_ms = duration_ms
                if output is not None and tool.untrusted_output:
                    await ctx.mark_tainted(session)
                if tool.risk.value != "read":
                    await self._audit.record(
                        session,
                        actor=f"run:{ctx.run_id}",
                        action="tool.invoke",
                        target=f"tool:{tool.name}",
                        outcome="success" if output is not None else "failure",
                        details={"invocation_id": str(invocation_id), "risk": tool.risk.value},
                    )
                await ctx.add_event(
                    session,
                    "tool.completed",
                    {
                        "call_id": call.id,
                        "tool": tool.name,
                        "status": inv.status,
                        "duration_ms": duration_ms,
                    },
                )
            ctx.notify()

        # The tool already acted: record that even if the run is being cancelled.
        await asyncio.shield(asyncio.ensure_future(record()))
        return _result(call, content, is_error=output is None)
