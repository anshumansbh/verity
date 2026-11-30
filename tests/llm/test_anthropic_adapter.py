"""Contract tests for the Anthropic adapter: canonical request → wire format, wire
response → canonical result, and error mapping. No network."""

from typing import Any

import pytest
from pydantic import BaseModel

from tests.llm import anthropic_fixtures as fx
from verity.llm import (
    ChatRequest,
    ImagePart,
    Message,
    ModelConfigurationError,
    ModelNotFoundError,
    ModelRequestError,
    ModelUnavailableError,
    ProviderPart,
    TextDelta,
    TextPart,
    ToolCallPart,
    ToolResultPart,
    ToolSpec,
)
from verity.llm.providers.anthropic import AnthropicProvider
from verity.llm.types import ProviderResult

KEY = "sk-ant-test-key"


async def _key() -> str:
    return KEY


def provider(recorder: fx.Recorder) -> AnthropicProvider:
    return AnthropicProvider(_key, timeout_s=5, max_retries=0, http_client=recorder.client())


async def run(
    p: AnthropicProvider, request: ChatRequest, model: str = "claude-haiku-5-5"
) -> tuple[list[str], ProviderResult]:
    deltas: list[str] = []
    result: ProviderResult | None = None
    async for item in p.stream(model, request, 1024):
        if isinstance(item, TextDelta):
            deltas.append(item.text)
        else:
            result = item
    assert result is not None
    return deltas, result


async def test_text_stream_and_usage() -> None:
    rec = fx.Recorder(
        fx.stream_response(
            fx.text_block(0, "Hel", "lo"),
            start=fx.message_start(input_tokens=30, cache_read=600, cache_write=0),
            end=fx.message_end(output_tokens=7),
        )
    )
    deltas, result = await run(provider(rec), ChatRequest(messages=(Message.user("hi"),)))
    assert deltas == ["Hel", "lo"]
    assert result.message.text == "Hello"
    assert result.stop_reason == "end_turn"
    assert result.model == "claude-haiku-5-5"
    assert result.usage.input_tokens == 30
    assert result.usage.cache_read_tokens == 600
    assert result.usage.output_tokens == 7
    assert result.request_id == "req_test_1"
    assert rec.headers[0].get("anthropic-version")  # SDK pins an API version


async def test_request_translation() -> None:
    rec = fx.Recorder(fx.stream_response(fx.text_block(0, "ok")))
    request = ChatRequest(
        system=(TextPart(text="You are Verity.", cache=True),),
        messages=(
            Message(
                role="user",
                parts=(
                    TextPart(text="look"),
                    ImagePart(media_type="image/png", data="aGVsbG8="),
                ),
            ),
            Message(
                role="assistant",
                parts=(
                    ProviderPart(
                        provider="anthropic",
                        kind="thinking",
                        data={"type": "thinking", "thinking": "", "signature": "s1"},
                    ),
                    ProviderPart(provider="other", kind="x", data={"type": "x"}),
                    ToolCallPart(id="toolu_1", name="search", arguments={"q": "android"}),
                ),
            ),
            Message(
                role="user",
                parts=(
                    ToolResultPart(tool_call_id="toolu_1", content="3 results", is_error=False),
                ),
            ),
        ),
        tools=(
            ToolSpec(
                name="search",
                description="Search jobs",
                strict=True,
                input_schema={
                    "type": "object",
                    "properties": {"q": {"type": "string"}},
                    "required": ["q"],
                    "additionalProperties": False,
                },
            ),
        ),
        effort="low",
        stop_sequences=("END",),
    )
    await run(provider(rec), request)
    body = rec.bodies[0]
    assert body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == 1024
    assert body["stream"] is True
    assert body["system"] == [
        {"type": "text", "text": "You are Verity.", "cache_control": {"type": "ephemeral"}}
    ]
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["output_config"] == {"effort": "low"}
    assert body["stop_sequences"] == ["END"]
    assert body["tools"][0]["strict"] is True
    assert "tool_choice" not in body
    user, assistant, tool_result = body["messages"]
    assert user["content"][1] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "aGVsbG8="},
    }
    # Anthropic blocks replayed verbatim; another provider's blocks dropped.
    assert assistant["content"] == [
        {"type": "thinking", "thinking": "", "signature": "s1"},
        {"type": "tool_use", "id": "toolu_1", "name": "search", "input": {"q": "android"}},
    ]
    assert tool_result["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "3 results", "is_error": False}
    ]
    assert "temperature" not in body  # sampling params are rejected by current models


async def test_tool_use_and_thinking_round_trip() -> None:
    rec = fx.Recorder(
        fx.stream_response(
            fx.thinking_block(0, signature="sig-xyz"),
            fx.text_block(1, "Let me search."),
            fx.tool_use_block(2, "toolu_9", "search", {"q": "automotive android", "limit": 5}),
            end=fx.message_end(stop_reason="tool_use"),
        )
    )
    _, result = await run(provider(rec), ChatRequest(messages=(Message.user("find jobs"),)))
    assert result.stop_reason == "tool_use"
    thinking, text, call = result.message.parts
    assert isinstance(thinking, ProviderPart) and thinking.kind == "thinking"
    assert thinking.data["signature"] == "sig-xyz"
    assert isinstance(text, TextPart) and text.text == "Let me search."
    assert call == ToolCallPart(
        id="toolu_9", name="search", arguments={"q": "automotive android", "limit": 5}
    )

    # Sending the assistant turn back reproduces the provider blocks exactly.
    rec2 = fx.Recorder(fx.stream_response(fx.text_block(0, "done")))
    follow_up = ChatRequest(
        messages=(
            Message.user("find jobs"),
            result.message,
            Message(role="user", parts=(ToolResultPart(tool_call_id="toolu_9", content="[]"),)),
        )
    )
    await run(provider(rec2), follow_up)
    replayed = rec2.bodies[0]["messages"][1]["content"]
    assert replayed[0]["type"] == "thinking" and replayed[0]["signature"] == "sig-xyz"
    assert replayed[2] == {
        "type": "tool_use",
        "id": "toolu_9",
        "name": "search",
        "input": {"q": "automotive android", "limit": 5},
    }


class JobScore(BaseModel):
    score: int
    reasons: list[str]


async def test_structured_output_schema_is_sent() -> None:
    rec = fx.Recorder(fx.stream_response(fx.text_block(0, '{"score": 85, "reasons": ["aaos"]}')))
    request = ChatRequest(
        messages=(Message.user("score"),),
        output_schema=JobScore.model_json_schema(),
        tool_choice="none",
    )
    _, result = await run(provider(rec), request)
    fmt = rec.bodies[0]["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["additionalProperties"] is False
    assert set(fmt["schema"]["required"]) == {"score", "reasons"}
    assert JobScore.model_validate_json(result.message.text).score == 85


async def test_refusal_is_a_result_not_an_error() -> None:
    rec = fx.Recorder(
        fx.stream_response(
            end=fx.message_end(
                stop_reason="refusal",
                stop_details={"type": "refusal", "category": "cyber", "explanation": None},
            ),
        )
    )
    _, result = await run(provider(rec), ChatRequest(messages=(Message.user("x"),)))
    assert result.stop_reason == "refusal"
    assert result.message.text == ""


@pytest.mark.parametrize(
    ("status", "error_type", "expected"),
    [
        (529, "overloaded_error", ModelUnavailableError),
        (429, "rate_limit_error", ModelUnavailableError),
        (500, "api_error", ModelUnavailableError),
        (401, "authentication_error", ModelConfigurationError),
        (402, "billing_error", ModelConfigurationError),
        (403, "permission_error", ModelConfigurationError),
        (404, "not_found_error", ModelNotFoundError),
        (400, "invalid_request_error", ModelRequestError),
    ],
)
async def test_http_errors_are_mapped(status: int, error_type: str, expected: type) -> None:
    rec = fx.Recorder(fx.error_response(status, error_type))
    with pytest.raises(expected) as info:
        await run(provider(rec), ChatRequest(messages=(Message.user("x"),)))
    assert KEY not in str(info.value.detail)


async def test_error_event_mid_stream_is_unavailable() -> None:
    def overloaded(_body: dict[str, Any]) -> Any:
        import httpx2

        events = [fx.message_start(), *fx.text_block(0, "par")]
        events = events[:-1]  # block never finishes
        payload = fx.sse(*events) + fx.sse(
            {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
        )
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=payload)

    rec = fx.Recorder(overloaded)
    deltas: list[str] = []
    with pytest.raises(ModelUnavailableError):
        async for item in provider(rec).stream(
            "claude-haiku-5-5", ChatRequest(messages=(Message.user("x"),)), 100
        ):
            if isinstance(item, TextDelta):
                deltas.append(item.text)
    assert deltas == ["par"]


async def test_auth_failure_reloads_key_next_time() -> None:
    loads = 0

    async def key() -> str:
        nonlocal loads
        loads += 1
        return KEY

    rec = fx.Recorder(
        fx.error_response(401, "authentication_error"), fx.stream_response(fx.text_block(0, "ok"))
    )
    p = AnthropicProvider(key, timeout_s=5, max_retries=0, http_client=rec.client())
    with pytest.raises(ModelConfigurationError):
        await run(p, ChatRequest(messages=(Message.user("x"),)))
    await run(p, ChatRequest(messages=(Message.user("x"),)))
    assert loads == 2


async def test_missing_key_surfaces_configuration_error() -> None:
    async def no_key() -> str:
        raise ModelConfigurationError("No Anthropic API key stored.")

    p = AnthropicProvider(no_key, timeout_s=5, max_retries=0)
    with pytest.raises(ModelConfigurationError, match="No Anthropic API key"):
        await run(p, ChatRequest(messages=(Message.user("x"),)))


async def test_no_credit_is_a_configuration_error_with_clean_message() -> None:
    rec = fx.Recorder(
        fx.error_response(
            400,
            "invalid_request_error",
            "Your credit balance is too low to access the Anthropic API. Please go to Plans & "
            "Billing to upgrade or purchase credits.",
        )
    )
    with pytest.raises(ModelConfigurationError, match="no API credit") as info:
        await run(provider(rec), ChatRequest(messages=(Message.user("x"),)))
    assert "Error code" not in info.value.detail


async def test_bad_request_message_is_unwrapped() -> None:
    rec = fx.Recorder(fx.error_response(400, "invalid_request_error", "prompt is too long"))
    with pytest.raises(ModelRequestError) as info:
        await run(provider(rec), ChatRequest(messages=(Message.user("x"),)))
    assert info.value.detail == "Anthropic 400 invalid_request_error: prompt is too long"
