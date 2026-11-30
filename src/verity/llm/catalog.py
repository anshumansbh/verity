"""Model capability and price records (USD per million tokens).

Prices are list prices as of 2026-12-01 (Anthropic model catalog). They are used for
cost reporting and the daily budget; the Anthropic Console bill is authoritative.
Cache writes assume the default 5-minute TTL (1.25x input); cache reads are per model.
"""

from dataclasses import dataclass
from decimal import Decimal

from verity.llm.types import Usage

_MILLION = Decimal(1_000_000)
_CACHE_WRITE_MULTIPLIER = Decimal("1.25")


@dataclass(frozen=True)
class Price:
    input: Decimal
    output: Decimal
    cache_read: Decimal

    @property
    def cache_write(self) -> Decimal:
        return self.input * _CACHE_WRITE_MULTIPLIER


@dataclass(frozen=True)
class ModelInfo:
    id: str
    provider: str
    context_window: int
    max_output_tokens: int
    price: Price
    # Some models charge more when the prompt is longer than a threshold.
    long_prompt_threshold: int | None = None
    long_prompt_price: Price | None = None
    vision: bool = True
    tools: bool = True
    structured_output: bool = True

    def price_for(self, prompt_tokens: int) -> Price:
        if (
            self.long_prompt_threshold is not None
            and self.long_prompt_price is not None
            and prompt_tokens > self.long_prompt_threshold
        ):
            return self.long_prompt_price
        return self.price

    def cost(self, usage: Usage) -> Decimal:
        price = self.price_for(usage.prompt_tokens)
        total = (
            usage.input_tokens * price.input
            + usage.output_tokens * price.output
            + usage.cache_read_tokens * price.cache_read
            + usage.cache_write_tokens * price.cache_write
        ) / _MILLION
        return total.quantize(Decimal("0.000001"))


def _d(value: str) -> Decimal:
    return Decimal(value)


DEFAULT_MODELS: tuple[ModelInfo, ...] = (
    ModelInfo(
        id="claude-haiku-5-5",
        provider="anthropic",
        context_window=1_000_000,
        max_output_tokens=128_000,
        price=Price(_d("0.10"), _d("0.50"), _d("0.01")),
        long_prompt_threshold=100_000,
        long_prompt_price=Price(_d("0.50"), _d("2.50"), _d("0.05")),
    ),
    ModelInfo(
        id="claude-sonnet-5-5",
        provider="anthropic",
        context_window=1_000_000,
        max_output_tokens=128_000,
        price=Price(_d("2.00"), _d("10.00"), _d("0.10")),
    ),
    ModelInfo(
        id="claude-opus-5-5",
        provider="anthropic",
        context_window=1_000_000,
        max_output_tokens=128_000,
        price=Price(_d("4.00"), _d("20.00"), _d("0.20")),
    ),
)


class ModelCatalog:
    def __init__(self, models: tuple[ModelInfo, ...] = DEFAULT_MODELS) -> None:
        self._models = {m.id: m for m in models}

    def get(self, model_id: str) -> ModelInfo | None:
        return self._models.get(model_id)

    def __contains__(self, model_id: object) -> bool:
        return model_id in self._models

    def ids(self) -> list[str]:
        return sorted(self._models)
