"""Opt-in checks against the real Anthropic API (costs well under $0.01 per run).

    ANTHROPIC_API_KEY=sk-ant-... uv run pytest -m live

They repeat the contract-test assertions on real responses, so drift between the
hand-written fixtures and the API shows up here.
"""

import os

import pytest
from pydantic import BaseModel

from tests.llm.fakes import FakeUsage
from verity.config import LlmSettings
from verity.llm import (
    ChatRequest,
    CircuitBreakers,
    Message,
    ModelCatalog,
    ModelGateway,
    ModelRouter,
    ProviderPart,
    TextPart,
    ToolResultPart,
    ToolSpec,
)
from verity.llm.providers.anthropic import AnthropicProvider
from verity.llm.types import TextDelta

KEY = os.environ.get("ANTHROPIC_API_KEY")
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not KEY, reason="set ANTHROPIC_API_KEY to run live tests"),
]
HAIKU = "claude-haiku-5-5"


async def _key() -> str:
    assert KEY
    return KEY


@pytest.fixture
def gateway() -> ModelGateway:
    settings = LlmSettings(daily_cost_limit_usd=1)
    catalog = ModelCatalog()
    return ModelGateway(
        provider=AnthropicProvider(_key, timeout_s=60, max_retries=2),
        router=ModelRouter(
            settings.profiles, settings.default_profile, catalog, CircuitBreakers(3, 60)
        ),
        catalog=catalog,
        usage=FakeUsage(),  # type: ignore[arg-type]
        settings=settings,
    )


async def test_stream_text(gateway: ModelGateway) -> None:
    deltas: list[str] = []
    final = None
    async for event in gateway.stream(
        ChatRequest(
            messages=(Message.user("Say exactly: verity works"),), max_tokens=300, effort="low"
        ),
        purpose="live.test",
        model=HAIKU,
    ):
        if isinstance(event, TextDelta):
            deltas.append(event.text)
        else:
            final = event.response
    assert final is not None and "verity works" in final.text.lower()
    assert "".join(deltas) == final.text
    assert final.usage.output_tokens > 0 and final.cost_usd > 0
    assert final.request_id


class Extract(BaseModel):
    company: str
    remote: bool
    years_min: int


async def test_structured_output(gateway: ModelGateway) -> None:
    result = await gateway.structured(
        ChatRequest(
            messages=(
                Message.user(
                    "Job: 'Acme Motors seeks a remote Android Automotive engineer, 4+ years.'"
                ),
            ),
            max_tokens=1000,
            effort="low",
        ),
        Extract,
        purpose="live.test",
        model=HAIKU,
    )
    assert result.value == Extract(company="Acme Motors", remote=True, years_min=4)


async def test_tool_round_trip_replays_provider_blocks(gateway: ModelGateway) -> None:
    tool = ToolSpec(
        name="get_weather",
        description="Current weather for a city",
        input_schema={
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
    )
    first_request = ChatRequest(
        messages=(Message.user("What's the weather in Pune? Use the tool."),),
        tools=(tool,),
        max_tokens=2000,
    )
    first = await gateway.chat(first_request, purpose="live.test", model=HAIKU)
    assert first.stop_reason == "tool_use"
    (call,) = first.tool_calls
    assert call.name == "get_weather" and "pune" in call.arguments["city"].lower()

    second = await gateway.chat(
        first_request.model_copy(
            update={
                "messages": (
                    *first_request.messages,
                    first.message,  # includes any thinking blocks, replayed verbatim
                    Message(
                        role="user",
                        parts=(ToolResultPart(tool_call_id=call.id, content="31°C, clear"),),
                    ),
                )
            }
        ),
        purpose="live.test",
        model=HAIKU,
    )
    assert second.stop_reason == "end_turn" and "31" in second.text
    kinds = {p.kind for p in first.message.parts if isinstance(p, ProviderPart)}
    assert kinds <= {"thinking", "redacted_thinking"}


async def test_prompt_cache_hits_on_repeat(gateway: ModelGateway) -> None:
    system = (TextPart(text="Reference notes:\n" + "Verity is a personal agent. " * 300),)
    request = ChatRequest(
        system=system, messages=(Message.user("Reply: ok"),), max_tokens=200, effort="low"
    )
    first = await gateway.chat(request, purpose="live.test", model=HAIKU)
    second = await gateway.chat(request, purpose="live.test", model=HAIKU)
    assert first.usage.cache_write_tokens + first.usage.cache_read_tokens > 0
    assert second.usage.cache_read_tokens > 0


async def test_multi_turn_chat_with_text_only_history(gateway: ModelGateway) -> None:
    """M4 replays earlier turns as text only (thinking stripped); the API must accept it."""
    from verity.orchestration.context import build_chat_request

    first = await gateway.chat(
        ChatRequest(
            messages=(Message.user("Remember the number 41. Reply 'ok'."),), max_tokens=500
        ),
        purpose="live.test",
        model=HAIKU,
    )
    history = [
        Message.user("Remember the number 41. Reply 'ok'."),
        first.message,
        Message.user("What number plus one? Reply with digits only."),
    ]
    request = build_chat_request(
        system="You are a test assistant.", history=history, budget_tokens=10_000, max_tokens=500
    )
    second = await gateway.chat(request, purpose="live.test", model=HAIKU)
    assert "42" in second.text
