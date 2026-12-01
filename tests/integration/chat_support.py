"""A scripted model provider and a container that uses it (real DB, no network)."""

import asyncio
import dataclasses
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tests.conftest import make_settings
from verity.config import Settings
from verity.container import Container
from verity.llm import (
    ChatRequest,
    CircuitBreakers,
    Message,
    ModelCatalog,
    ModelError,
    ModelGateway,
    ModelRouter,
    ProviderPart,
    TextDelta,
    TextPart,
    ToolCallPart,
    Usage,
    UsageRecorder,
)
from verity.llm.types import Part, ProviderResult
from verity.orchestration import ChatOrchestrator


@dataclass
class Turn:
    """One scripted model response."""

    chunks: list[str] = field(default_factory=lambda: ["Hello", ", ", "world"])
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    error: ModelError | None = None
    hang: bool = False  # after the chunks, wait forever (cancel tests)


class ScriptedProvider:
    name = "anthropic"

    def __init__(self) -> None:
        self.turns: list[Turn] = []  # consumed in order; default Turn() when empty
        self.delay = 0.0
        self.requests: list[ChatRequest] = []
        self.started = asyncio.Event()
        self.hanging = asyncio.Event()

    async def stream(
        self, model: str, request: ChatRequest, max_tokens: int
    ) -> AsyncIterator[TextDelta | ProviderResult]:
        self.requests.append(request)
        self.started.set()
        turn = self.turns.pop(0) if self.turns else Turn()
        if turn.error is not None:
            raise turn.error
        for chunk in turn.chunks:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield TextDelta(text=chunk)
        if turn.hang:
            self.hanging.set()
            await asyncio.Event().wait()
        parts: list[Part] = [
            ProviderPart(
                provider="anthropic",
                kind="thinking",
                data={"type": "thinking", "thinking": "", "signature": "s"},
            )
        ]
        if turn.chunks:
            parts.append(TextPart(text="".join(turn.chunks)))
        n = len(self.requests)
        parts += [
            ToolCallPart(id=f"call_{n}_{i}", name=name, arguments=args)
            for i, (name, args) in enumerate(turn.tool_calls)
        ]
        yield ProviderResult(
            message=Message(role="assistant", parts=tuple(parts)),
            stop_reason="tool_use" if turn.tool_calls else "end_turn",
            model=model,
            usage=Usage(input_tokens=120, output_tokens=8),
            request_id="req_scripted",
        )

    async def aclose(self) -> None:
        pass


def worker_settings(url: str, tmp_path: Path, **execution: Any) -> Settings:
    return make_settings(
        url,
        execution={
            "embedded_worker": True,
            "poll_interval_s": 0.2,
            "lease_s": 5,
            "retry_backoff_s": 0,
            **execution,
        },
        tools={"enable_test_tools": True, "test_side_effect_path": str(tmp_path / "effects.log")},
    )


def with_scripted_llm(container: Container, provider: ScriptedProvider) -> Container:
    settings = container.settings
    catalog = ModelCatalog()
    gateway = ModelGateway(
        provider=provider,
        router=ModelRouter(
            settings.llm.profiles, settings.llm.default_profile, catalog, CircuitBreakers(3, 60)
        ),
        catalog=catalog,
        usage=UsageRecorder(container.db),
        settings=settings.llm,
    )
    chat = ChatOrchestrator(
        container.db,
        container.conversations,
        container.runs,
        gateway,
        container.tools,
        settings.chat,
        settings.agent,
        settings.execution,
    )
    return dataclasses.replace(container, llm=gateway, chat=chat)


def parse_sse_body(body: str) -> list[tuple[int, str, dict[str, Any]]]:
    events = []
    for block in body.split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in block.splitlines()
            if ": " in line and not line.startswith(":")
        )
        if "event" in fields:
            events.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return events
