"""Chat turns (M4: no tools). A turn = persist the user message, create a run, stream the
model answer into run events, persist the assistant message."""

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from verity.config import AgentSettings, ChatSettings
from verity.conversations import Conversation, ConversationService, StoredMessage
from verity.db import Database
from verity.execution import Run, RunContext, RunService
from verity.identity import User
from verity.kernel.errors import ValidationFailedError
from verity.kernel.ids import new_id
from verity.llm import ChatResponse, Completed, Message, ModelGateway, TextDelta, TextPart
from verity.llm.types import Part
from verity.orchestration.context import build_chat_request, system_prompt


@dataclass(frozen=True)
class TurnStarted:
    message: StoredMessage
    run: Run
    conversation: Conversation


class ChatOrchestrator:
    def __init__(
        self,
        db: Database,
        conversations: ConversationService,
        runs: RunService,
        llm: ModelGateway,
        chat: ChatSettings,
        agent: AgentSettings,
    ) -> None:
        self._db = db
        self._conversations = conversations
        self._runs = runs
        self._llm = llm
        self._chat = chat
        self._agent = agent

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
            run = self._runs.create(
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
        self._runs.start(run, self._answer)
        return TurnStarted(message=message, run=run_view, conversation=conversation)

    async def _answer(self, ctx: RunContext) -> None:
        assert ctx.conversation_id is not None
        stored = await self._conversations.history(ctx.user_id, ctx.conversation_id, limit=400)
        request = build_chat_request(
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
        message_id = new_id()
        streamed: list[str] = []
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

        try:
            async for event in self._llm.stream(
                request,
                purpose="chat",
                profile=ctx.options.get("model_profile"),
                run_id=ctx.run_id,
            ):
                if isinstance(event, TextDelta):
                    streamed.append(event.text)
                    pending.append(event.text)
                    if time.monotonic() - last_flush >= flush_s:
                        await flush()
                elif isinstance(event, Completed):
                    response = event.response
            await flush()
        except BaseException as exc:
            # Keep what the user already saw, marked with why it stopped.
            if streamed:
                reason = "cancelled" if isinstance(exc, asyncio.CancelledError) else "error"
                await asyncio.shield(
                    self._save_answer(
                        ctx,
                        message_id,
                        Message(role="assistant", parts=(TextPart(text="".join(streamed)),)),
                        model=None,
                        stop_reason=reason,
                    )
                )
            raise
        assert response is not None
        ctx.usage.update(_usage(response))
        await asyncio.shield(
            self._save_answer(
                ctx,
                message_id,
                response.message,
                model=response.model,
                stop_reason=response.stop_reason,
            )
        )

    async def _save_answer(
        self,
        ctx: RunContext,
        message_id: UUID,
        message: Message,
        *,
        model: str | None,
        stop_reason: str,
    ) -> None:
        assert ctx.conversation_id is not None
        async with self._db.transaction() as session:
            await self._conversations.add_message(
                session,
                ctx.conversation_id,
                message,
                message_id=message_id,
                run_id=ctx.run_id,
                model=model,
                stop_reason=stop_reason,
            )
            ctx.add_event(
                session,
                "message.completed",
                {
                    "message_id": str(message_id),
                    "stop_reason": stop_reason,
                },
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
