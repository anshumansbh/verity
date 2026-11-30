"""A scripted model provider and a container that uses it (real DB, no network)."""

import asyncio
import dataclasses
import json
from collections.abc import AsyncIterator
from typing import Any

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
    Usage,
    UsageRecorder,
)
from verity.llm.types import ProviderResult
from verity.orchestration import ChatOrchestrator


class ScriptedProvider:
    name = "anthropic"

    def __init__(self) -> None:
        self.chunks: list[str] = ["Hello", ", ", "world"]
        self.delay = 0.0
        self.hang_after_chunks = False
        self.error: ModelError | None = None
        self.requests: list[ChatRequest] = []
        self.started = asyncio.Event()

    async def stream(
        self, model: str, request: ChatRequest, max_tokens: int
    ) -> AsyncIterator[TextDelta | ProviderResult]:
        self.requests.append(request)
        self.started.set()
        if self.error is not None:
            raise self.error
        for chunk in self.chunks:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield TextDelta(text=chunk)
        if self.hang_after_chunks:
            await asyncio.Event().wait()
        yield ProviderResult(
            message=Message(
                role="assistant",
                parts=(
                    ProviderPart(
                        provider="anthropic",
                        kind="thinking",
                        data={"type": "thinking", "thinking": "", "signature": "s"},
                    ),
                    TextPart(text="".join(self.chunks)),
                ),
            ),
            stop_reason="end_turn",
            model=model,
            usage=Usage(input_tokens=120, output_tokens=8),
            request_id="req_scripted",
        )

    async def aclose(self) -> None:
        pass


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
        settings.chat,
        settings.agent,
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
