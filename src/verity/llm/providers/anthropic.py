"""Anthropic Messages API adapter (official ``anthropic`` SDK).

Always streams (no long-request timeouts; ``get_final_message`` assembles the result).
Provider blocks the canonical format doesn't model — thinking, redacted thinking, server
tool use — are kept as ``ProviderPart`` and sent back unchanged, as the API requires.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import anthropic
from anthropic import AsyncAnthropic, transform_schema

from verity.llm.errors import (
    ModelConfigurationError,
    ModelError,
    ModelNotFoundError,
    ModelRequestError,
    ModelUnavailableError,
)
from verity.llm.types import (
    ChatRequest,
    ImagePart,
    Message,
    Part,
    ProviderPart,
    ProviderResult,
    StopReason,
    TextDelta,
    TextPart,
    ToolCallPart,
    ToolResultPart,
    Usage,
)

PROVIDER = "anthropic"
KeyLoader = Callable[[], Awaitable[str]]

_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "stop_sequence": "stop_sequence",
    "refusal": "refusal",
    "pause_turn": "pause_turn",
}
_UNAVAILABLE_TYPES = {"overloaded_error", "rate_limit_error", "api_error", "timeout_error"}


# ---------------------------------------------------------------- request translation
def _cache(block: dict[str, Any], part: TextPart) -> dict[str, Any]:
    if part.cache:
        block["cache_control"] = {"type": "ephemeral"}
    return block


def _part_to_api(part: Part) -> dict[str, Any] | None:
    match part:
        case TextPart():
            return _cache({"type": "text", "text": part.text}, part)
        case ImagePart():
            return {
                "type": "image",
                "source": {"type": "base64", "media_type": part.media_type, "data": part.data},
            }
        case ToolCallPart():
            return {"type": "tool_use", "id": part.id, "name": part.name, "input": part.arguments}
        case ToolResultPart():
            return {
                "type": "tool_result",
                "tool_use_id": part.tool_call_id,
                "content": part.content,
                "is_error": part.is_error,
            }
        case ProviderPart():
            return dict(part.data) if part.provider == PROVIDER else None


def build_params(model: str, request: ChatRequest, max_tokens: int) -> dict[str, Any]:
    messages = []
    for message in request.messages:
        content = [b for b in (_part_to_api(p) for p in message.parts) if b is not None]
        messages.append({"role": message.role, "content": content})
    params: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": messages}
    if request.system:
        params["system"] = [_cache({"type": "text", "text": p.text}, p) for p in request.system]
    if request.tools:
        params["tools"] = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
                **({"strict": True} if t.strict else {}),
            }
            for t in request.tools
        ]
        if request.tool_choice == "none":
            params["tool_choice"] = {"type": "none"}
    output_config: dict[str, Any] = {}
    if request.effort is not None:
        output_config["effort"] = request.effort
    if request.output_schema is not None:
        output_config["format"] = {
            "type": "json_schema",
            "schema": transform_schema(request.output_schema),
        }
    if output_config:
        params["output_config"] = output_config
    if request.cache:
        params["cache_control"] = {"type": "ephemeral"}
    if request.stop_sequences:
        params["stop_sequences"] = list(request.stop_sequences)
    return params


# ---------------------------------------------------------------- response translation
def _block_to_part(block: Any) -> Part:
    if block.type == "text":
        return TextPart(text=block.text)
    if block.type == "tool_use":
        return ToolCallPart(id=block.id, name=block.name, arguments=dict(block.input))
    return ProviderPart(provider=PROVIDER, kind=block.type, data=block.to_dict())


def to_result(message: Any, request_id: str | None) -> ProviderResult:
    usage = message.usage
    stop_details = getattr(message, "stop_details", None)
    parts = tuple(_block_to_part(b) for b in message.content)
    return ProviderResult(
        # An empty reply (e.g. an immediate refusal) still needs one part to be valid.
        message=Message(role="assistant", parts=parts or (TextPart(text=""),)),
        stop_reason=_STOP_REASONS.get(message.stop_reason or "", "other"),
        model=message.model,
        usage=Usage(
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
        ),
        request_id=request_id,
        refusal_category=getattr(stop_details, "category", None) if stop_details else None,
    )


def map_error(exc: anthropic.AnthropicError) -> ModelError:
    request_id = getattr(exc, "request_id", None)
    if isinstance(exc, anthropic.APIConnectionError):  # includes timeouts
        return ModelUnavailableError(f"Anthropic unreachable: {type(exc).__name__}")
    if isinstance(exc, anthropic.APIStatusError):
        status, kind = exc.status_code, getattr(exc, "type", None)
        detail = f"Anthropic {status} {kind or ''}".strip()
        if kind in _UNAVAILABLE_TYPES or status in (408, 409, 429, 529) or status >= 500:
            return ModelUnavailableError(detail, request_id=request_id)
        message = _api_message(exc)
        if status in (401, 402, 403):
            return ModelConfigurationError(detail, request_id=request_id)
        if "credit balance" in message.lower() or "billing" in message.lower():
            # Sent as a 400, but it's an account problem: no retry or fallback will help.
            return ModelConfigurationError(
                "Anthropic account has no API credit: add credit under Plans & Billing at "
                "console.anthropic.com.",
                request_id=request_id,
            )
        if status == 404:
            return ModelNotFoundError(detail, request_id=request_id)
        return ModelRequestError(f"{detail}: {message}"[:500], request_id=request_id)
    return ModelError(f"Anthropic client error: {type(exc).__name__}")


def _api_message(exc: anthropic.APIStatusError) -> str:
    """The API's own error message, without the SDK's 'Error code: …' wrapper."""
    body = exc.body
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return str(error["message"])
    return str(exc.message)


# ---------------------------------------------------------------- adapter
class AnthropicProvider:
    name = PROVIDER

    def __init__(
        self,
        key_loader: KeyLoader,
        *,
        timeout_s: float,
        max_retries: int,
        base_url: str | None = None,
        http_client: anthropic.DefaultAsyncHttpxClient | None = None,
    ) -> None:
        self._key_loader = key_loader
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._base_url = base_url
        self._http_client = http_client
        self._client: AsyncAnthropic | None = None
        self._lock = asyncio.Lock()

    async def _get_client(self) -> AsyncAnthropic:
        async with self._lock:
            if self._client is None:
                self._client = AsyncAnthropic(
                    api_key=await self._key_loader(),
                    timeout=self._timeout_s,
                    max_retries=self._max_retries,
                    base_url=self._base_url,
                    http_client=self._http_client,
                )
            return self._client

    async def _reset(self) -> None:
        """Drop the client so the key is re-read (it may have been rotated)."""
        async with self._lock:
            client, self._client = self._client, None
        if client is not None and self._http_client is None:
            await client.close()

    async def stream(
        self, model: str, request: ChatRequest, max_tokens: int
    ) -> AsyncIterator[TextDelta | ProviderResult]:
        client = await self._get_client()
        params = build_params(model, request, max_tokens)
        try:
            async with client.messages.stream(**params) as stream:
                async for event in stream:
                    if event.type == "content_block_delta" and event.delta.type == "text_delta":
                        yield TextDelta(text=event.delta.text)
                final = await stream.get_final_message()
                request_id = getattr(stream, "request_id", None)
        except anthropic.AnthropicError as exc:
            error = map_error(exc)
            if isinstance(error, ModelConfigurationError):
                await self._reset()
            raise error from exc
        yield to_result(final, request_id)

    async def aclose(self) -> None:
        await self._reset()
