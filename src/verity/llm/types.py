"""Canonical, provider-neutral message format (ADR-0005).

Business code builds ``ChatRequest``s from these types; adapters translate them to and
from provider APIs. Provider-specific blocks that must be sent back unchanged (reasoning
blocks with signatures, server tool calls, …) are carried as ``ProviderPart``.
"""

from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TextPart(_Frozen):
    type: Literal["text"] = "text"
    text: str
    cache: bool = Field(default=False, description="Put a prompt-cache breakpoint after this part")


class ImagePart(_Frozen):
    type: Literal["image"] = "image"
    media_type: Literal["image/jpeg", "image/png", "image/gif", "image/webp"]
    data: str = Field(description="base64-encoded image bytes")


class ToolCallPart(_Frozen):
    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, Any]


class ToolResultPart(_Frozen):
    """Output of a tool. Treated as untrusted data (security-model §6)."""

    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    content: str
    is_error: bool = False


class ProviderPart(_Frozen):
    """An opaque provider block, replayed verbatim on later turns."""

    type: Literal["provider"] = "provider"
    provider: str
    kind: str
    data: dict[str, Any]


Part = Annotated[
    TextPart | ImagePart | ToolCallPart | ToolResultPart | ProviderPart,
    Field(discriminator="type"),
]


class Message(_Frozen):
    role: Literal["user", "assistant"]
    parts: tuple[Part, ...] = Field(min_length=1)

    @classmethod
    def user(cls, text: str) -> "Message":
        return cls(role="user", parts=(TextPart(text=text),))

    @classmethod
    def assistant(cls, text: str) -> "Message":
        return cls(role="assistant", parts=(TextPart(text=text),))

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.parts if isinstance(p, TextPart))

    @property
    def tool_calls(self) -> list[ToolCallPart]:
        return [p for p in self.parts if isinstance(p, ToolCallPart)]


class ToolSpec(_Frozen):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    description: str
    input_schema: dict[str, Any]
    strict: bool = False


Effort = Literal["low", "medium", "high", "xhigh", "max"]
StopReason = Literal[
    "end_turn", "tool_use", "max_tokens", "stop_sequence", "refusal", "pause_turn", "other"
]


class ChatRequest(_Frozen):
    messages: tuple[Message, ...] = Field(min_length=1)
    system: tuple[TextPart, ...] = ()
    tools: tuple[ToolSpec, ...] = ()
    tool_choice: Literal["auto", "none"] = "auto"
    max_tokens: int | None = Field(default=None, ge=1, le=128_000)
    effort: Effort | None = None
    output_schema: dict[str, Any] | None = Field(
        default=None, description="JSON schema the final text must satisfy"
    )
    cache: bool = Field(default=True, description="Automatic prompt caching of the prefix")
    stop_sequences: tuple[str, ...] = ()


class Usage(_Frozen):
    input_tokens: int = 0  # uncached input
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens


class ProviderResult(_Frozen):
    """What an adapter returns; the gateway adds cost and timing."""

    message: Message
    stop_reason: StopReason
    model: str
    usage: Usage
    request_id: str | None = None
    refusal_category: str | None = None


class ChatResponse(ProviderResult):
    provider: str
    cost_usd: Decimal
    latency_ms: int
    profile: str | None = None
    fallback_from: tuple[str, ...] = Field(
        default=(), description="Models tried first that were unavailable"
    )

    @property
    def text(self) -> str:
        return self.message.text

    @property
    def tool_calls(self) -> list[ToolCallPart]:
        return self.message.tool_calls


class TextDelta(_Frozen):
    type: Literal["text_delta"] = "text_delta"
    text: str


class Completed(_Frozen):
    type: Literal["completed"] = "completed"
    response: ChatResponse


StreamEvent = TextDelta | Completed
