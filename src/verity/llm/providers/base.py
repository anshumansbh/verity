from collections.abc import AsyncIterator
from typing import Protocol

from verity.llm.types import ChatRequest, ProviderResult, TextDelta


class ChatProvider(Protocol):
    name: str

    def stream(
        self, model: str, request: ChatRequest, max_tokens: int
    ) -> AsyncIterator[TextDelta | ProviderResult]:
        """Yield text deltas, then exactly one ProviderResult. Raise ``ModelError``s."""
        ...

    async def aclose(self) -> None: ...
