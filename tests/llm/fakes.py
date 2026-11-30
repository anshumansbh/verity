"""In-memory stand-ins for gateway unit tests (no database, no network)."""

from collections.abc import AsyncIterator, Callable
from decimal import Decimal
from typing import Any

from verity.config import LlmSettings
from verity.llm import (
    BudgetExceededError,
    CircuitBreakers,
    ModelCatalog,
    ModelGateway,
    ModelRouter,
)
from verity.llm.types import ChatRequest, Message, ProviderResult, TextDelta, TextPart, Usage


def ok_result(model: str, text: str = "hi", **usage: int) -> ProviderResult:
    return ProviderResult(
        message=Message(role="assistant", parts=(TextPart(text=text),)),
        stop_reason="end_turn",
        model=model,
        usage=Usage(**usage),
        request_id="req_fake",
    )


Behaviour = Callable[[str], list[TextDelta | ProviderResult | Exception]]


class FakeProvider:
    name = "anthropic"

    def __init__(self, behaviour: Behaviour) -> None:
        self._behaviour = behaviour
        self.calls: list[tuple[str, ChatRequest, int]] = []

    async def stream(
        self, model: str, request: ChatRequest, max_tokens: int
    ) -> AsyncIterator[TextDelta | ProviderResult]:
        self.calls.append((model, request, max_tokens))
        for item in self._behaviour(model):
            if isinstance(item, Exception):
                raise item
            yield item

    async def aclose(self) -> None:
        pass


class FakeUsage:
    def __init__(self, spent: Decimal = Decimal(0)) -> None:
        self.spent = spent
        self.records: list[dict[str, Any]] = []

    async def record(self, **kwargs: Any) -> None:
        self.records.append(kwargs)
        self.spent += kwargs["cost_usd"]

    async def spent_today(self) -> Decimal:
        return self.spent

    async def check_budget(self, limit_usd: Decimal) -> None:
        if self.spent >= limit_usd:
            raise BudgetExceededError("over budget")


def make_gateway(
    behaviour: Behaviour,
    *,
    usage: FakeUsage | None = None,
    clock: Callable[[], float] | None = None,
    **settings: Any,
) -> tuple[ModelGateway, FakeProvider, FakeUsage]:
    llm_settings = LlmSettings(**settings)
    catalog = ModelCatalog()
    breakers = CircuitBreakers(llm_settings.breaker_failures, llm_settings.breaker_cooldown_s)
    if clock is not None:
        breakers.clock = clock
    provider = FakeProvider(behaviour)
    fake_usage = usage or FakeUsage()
    gateway = ModelGateway(
        provider=provider,
        router=ModelRouter(llm_settings.profiles, llm_settings.default_profile, catalog, breakers),
        catalog=catalog,
        usage=fake_usage,  # type: ignore[arg-type]
        settings=llm_settings,
    )
    return gateway, provider, fake_usage
