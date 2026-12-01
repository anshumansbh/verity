"""Chat turns. A turn = persist the user message and queue a run; a worker executes the
agent loop as persisted steps (M5):

  context            system prompt, history and tool list, frozen at run start
  model:N            one model call (assistant parts incl. reasoning blocks, usage)
  tool:N:<call id>   one tool invocation (tool_invocations, idempotent)

On resume (approval, worker restart, expired lease) completed steps are replayed, so the
model sees byte-identical prompts and no tool acts twice.
"""

import asyncio
import contextlib
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from itertools import count
from typing import Any
from uuid import UUID

from verity.config import AgentSettings, ChatSettings, ExecutionSettings
from verity.conversations import Conversation, ConversationService, StoredMessage
from verity.db import Database
from verity.execution import LeaseLostError, Run, RunContext, RunService, RunSuspended
from verity.identity import User
from verity.kernel.errors import ValidationFailedError
from verity.kernel.ids import new_id
from verity.llm import (
    BudgetExceededError,
    ChatRequest,
    ChatResponse,
    Completed,
    Message,
    ModelGateway,
    ModelUnavailableError,
    TextDelta,
    TextPart,
    ToolResultPart,
)
from verity.llm.types import Part
from verity.observability import get_logger
from verity.orchestration.context import build_chat_request, system_prompt
from verity.tools import ToolExecutor

log = get_logger(__name__)


@dataclass(frozen=True)
class TurnStarted:
    message: StoredMessage
    run: Run
    conversation: Conversation


@dataclass
class _Totals:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    model_calls: int = 0
    tool_calls: int = 0
    model: str | None = None

    def add(self, usage: dict[str, Any]) -> None:
        self.input_tokens += int(usage.get("input_tokens", 0))
        self.output_tokens += int(usage.get("output_tokens", 0))
        self.cache_read_tokens += int(usage.get("cache_read_tokens", 0))
        self.cost_usd += Decimal(str(usage.get("cost_usd", "0")))
        self.model_calls += 1
        self.model = usage.get("model", self.model)

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cost_usd": str(self.cost_usd),
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
        }


class ChatOrchestrator:
    def __init__(
        self,
        db: Database,
        conversations: ConversationService,
        runs: RunService,
        llm: ModelGateway,
        tools: ToolExecutor,
        chat: ChatSettings,
        agent: AgentSettings,
        execution: ExecutionSettings,
    ) -> None:
        self._db = db
        self._conversations = conversations
        self._runs = runs
        self._llm = llm
        self._tools = tools
        self._chat = chat
        self._agent = agent
        self._execution = execution

    async def send(
        self,
        user: User,
        conversation_id: UUID,
        parts: tuple[Part, ...],
        *,
        model_profile: str | None = None,
    ) -> TurnStarted:
        if not any(isinstance(p, TextPart) and p.text.strip() for p in parts):
            raise ValidationFailedError("A message needs some text.")
        profile = model_profile or self._chat.default_profile
        if profile not in self._llm.profiles():
            raise ValidationFailedError(f"Unknown model profile {profile!r}.")

        async with self._db.transaction() as session:
            conversation = await self._conversations.lock(session, user.id, conversation_id)
            if conversation.status != "active":
                raise ValidationFailedError("This conversation is archived.")
            run = await self._runs.create(
                session,
                user_id=user.id,
                trigger_kind="chat",
                conversation_id=conversation_id,
                options={
                    "model_profile": profile,
                    "owner_name": user.display_name,
                    "timezone": user.timezone,
                },
            )
            await session.flush()
            message = await self._conversations.add_message(
                session, conversation_id, Message(role="user", parts=parts), run_id=run.id
            )
            await session.refresh(run)
            run_view = Run.model_validate(run)
        self._runs.hub.notify(run_view.id)
        return TurnStarted(message=message, run=run_view, conversation=conversation)

    # ------------------------------------------------------------------ the agent loop
    async def run_turn(self, ctx: RunContext) -> None:
        assert ctx.conversation_id is not None
        context = await ctx.step("context") or await self._freeze_context(ctx)
        system: str = context["system"]
        messages = [Message.model_validate(m) for m in context["messages"]]
        allowed: list[str] = context["tools"]
        specs = self._tools.registry.specs(allowed)
        message_id = UUID(context["message_id"])
        texts: list[str] = []
        totals = _Totals()
        stop_reason = "end_turn"
        model_name: str | None = None

        try:
            for i in count():
                output = await ctx.step(f"model:{i}")
                if output is None:
                    self._check_budget(ctx, totals, i)
                    request = ChatRequest(
                        system=(TextPart(text=system),),
                        messages=tuple(messages),
                        tools=specs,
                        max_tokens=self._chat.max_output_tokens,
                        cache=True,
                    )
                    output = await self._model_step(ctx, i, request, message_id, texts)
                totals.add(output["usage"])
                ctx.usage.update(totals.as_dict())
                assistant = Message.model_validate(output["message"])
                stop_reason, model_name = output["stop_reason"], output["usage"].get("model")
                if assistant.text:
                    texts.append(assistant.text)
                messages.append(assistant)
                calls = assistant.tool_calls
                if not calls or stop_reason != "tool_use":
                    break
                results: list[ToolResultPart] = []
                for call in calls:
                    totals.tool_calls += 1
                    if totals.tool_calls > self._execution.max_tool_calls:
                        raise BudgetExceededError(
                            f"This run reached its limit of {self._execution.max_tool_calls} "
                            "tool calls."
                        )
                    results.append(
                        await self._tools.invoke(
                            ctx, call, step_key=f"tool:{i}:{call.id}", allowed=allowed
                        )
                    )
                ctx.usage.update(totals.as_dict())
                messages.append(Message(role="user", parts=tuple(results)))
        except BaseException as exc:
            # Keep what the user saw when the run ends here; not when it will resume.
            if isinstance(exc, asyncio.CancelledError):
                ending = ctx.interruption == "cancel"
            else:
                ending = not isinstance(exc, RunSuspended | LeaseLostError)
            partial = "\n\n".join(t for t in [*texts, getattr(exc, "partial", "")] if t)
            if ending and partial:
                reason = "cancelled" if isinstance(exc, asyncio.CancelledError) else "error"
                with contextlib.suppress(LeaseLostError):
                    await asyncio.shield(
                        self._save_answer(ctx, message_id, partial, model=None, stop_reason=reason)
                    )
            raise
        await asyncio.shield(
            self._save_answer(
                ctx, message_id, "\n\n".join(texts), model=model_name, stop_reason=stop_reason
            )
        )

    async def _freeze_context(self, ctx: RunContext) -> dict[str, Any]:
        assert ctx.conversation_id is not None
        stored = await self._conversations.history(ctx.user_id, ctx.conversation_id, limit=400)
        base = build_chat_request(
            system=system_prompt(
                agent_name=self._agent.name,
                owner_name=ctx.options.get("owner_name", "the owner"),
                timezone=ctx.options.get("timezone", "UTC"),
                now=datetime.now(UTC),
            ),
            history=[m.message for m in stored],
            budget_tokens=self._chat.context_token_budget,
            max_tokens=self._chat.max_output_tokens,
        )
        context = {
            "system": base.system[0].text,
            "messages": [m.model_dump(mode="json") for m in base.messages],
            "tools": self._tools.registry.names(),
            "message_id": str(new_id()),
        }
        await ctx.complete_step("context", "context", context)
        return context

    def _check_budget(self, ctx: RunContext, totals: _Totals, index: int) -> None:
        limits = self._execution
        if index >= limits.max_model_calls:
            raise BudgetExceededError(
                f"This run reached its limit of {limits.max_model_calls} model calls."
            )
        if totals.cost_usd >= limits.max_run_cost_usd:
            raise BudgetExceededError(
                f"This run reached its cost limit of ${limits.max_run_cost_usd}."
            )
        if ctx.active_s >= limits.max_active_s:
            raise BudgetExceededError("This run reached its time limit.")

    async def _model_step(
        self,
        ctx: RunContext,
        index: int,
        request: ChatRequest,
        message_id: UUID,
        texts: list[str],
    ) -> dict[str, Any]:
        """Stream one model call into ``message.delta`` events and persist it as a step."""
        for attempt in range(self._execution.model_retries + 1):
            streamed: list[str] = []
            try:
                response = await self._stream(ctx, request, message_id, streamed, bool(texts))
                break
            except ModelUnavailableError:
                if streamed or attempt == self._execution.model_retries:
                    raise
                await asyncio.sleep(self._execution.retry_backoff_s * (attempt + 1))
            except BaseException as exc:
                # Let the loop save what was streamed of this call too.
                exc.partial = "".join(streamed)  # type: ignore[attr-defined]
                raise
        output = {
            "message": response.message.model_dump(mode="json"),
            "stop_reason": response.stop_reason,
            "usage": _usage(response),
        }
        await ctx.complete_step(f"model:{index}", "model", output)
        return output

    async def _stream(
        self,
        ctx: RunContext,
        request: ChatRequest,
        message_id: UUID,
        streamed: list[str],
        separate: bool,
    ) -> ChatResponse:
        pending: list[str] = []
        last_flush = time.monotonic()
        flush_s = self._chat.delta_flush_ms / 1000
        response: ChatResponse | None = None

        async def flush() -> None:
            nonlocal last_flush
            if pending:
                text = "".join(pending)
                pending.clear()
                await ctx.emit("message.delta", {"message_id": str(message_id), "text": text})
            last_flush = time.monotonic()

        async for event in self._llm.stream(
            request,
            purpose="chat",
            profile=ctx.options.get("model_profile"),
            run_id=ctx.run_id,
        ):
            if isinstance(event, TextDelta):
                if not streamed and separate:
                    pending.append("\n\n")
                streamed.append(event.text)
                pending.append(event.text)
                if time.monotonic() - last_flush >= flush_s:
                    await flush()
            elif isinstance(event, Completed):
                response = event.response
        await flush()
        assert response is not None
        return response

    async def _save_answer(
        self,
        ctx: RunContext,
        message_id: UUID,
        text: str,
        *,
        model: str | None,
        stop_reason: str,
    ) -> None:
        """The conversation keeps the text the user saw; tool calls and reasoning stay in
        the run's steps (history is replayed as text, see context.py)."""
        assert ctx.conversation_id is not None
        async with self._db.transaction() as session:
            await ctx.guard(session)
            if text:
                await self._conversations.add_message(
                    session,
                    ctx.conversation_id,
                    Message(role="assistant", parts=(TextPart(text=text),)),
                    message_id=message_id,
                    run_id=ctx.run_id,
                    model=model,
                    stop_reason=stop_reason,
                )
            await ctx.add_event(
                session,
                "message.completed",
                {"message_id": str(message_id), "stop_reason": stop_reason},
            )
        ctx.notify()


def _usage(response: ChatResponse) -> dict[str, Any]:
    return {
        "model": response.model,
        "input_tokens": response.usage.prompt_tokens,
        "output_tokens": response.usage.output_tokens,
        "cache_read_tokens": response.usage.cache_read_tokens,
        "cost_usd": str(response.cost_usd),
        "fallback_from": list(response.fallback_from),
    }
