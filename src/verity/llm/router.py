"""Model selection: ordered preference lists per profile, with per-model circuit breakers.

A breaker opens after ``failures`` consecutive unavailability errors and stays open for
``cooldown_s``. After that the model is tried again (half-open): one more failure re-opens
it, a success closes it. State is per process — enough for a single-instance deployment.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from verity.kernel.errors import ConfigurationError, ValidationFailedError
from verity.llm.catalog import ModelCatalog


@dataclass
class _Breaker:
    failures: int = 0
    opened_at: float | None = None


@dataclass
class CircuitBreakers:
    failures: int
    cooldown_s: float
    clock: Callable[[], float] = time.monotonic
    _state: dict[str, _Breaker] = field(default_factory=dict)

    def available(self, model: str) -> bool:
        state = self._state.get(model)
        if state is None or state.opened_at is None:
            return True
        return self.clock() - state.opened_at >= self.cooldown_s

    def record_success(self, model: str) -> None:
        self._state.pop(model, None)

    def record_failure(self, model: str) -> None:
        state = self._state.setdefault(model, _Breaker())
        state.failures += 1
        if state.failures >= self.failures:
            state.opened_at = self.clock()

    def is_open(self, model: str) -> bool:
        state = self._state.get(model)
        return state is not None and state.opened_at is not None


class ModelRouter:
    def __init__(
        self,
        profiles: dict[str, list[str]],
        default_profile: str,
        catalog: ModelCatalog,
        breakers: CircuitBreakers,
    ) -> None:
        unknown = sorted({m for models in profiles.values() for m in models} - set(catalog.ids()))
        if unknown:
            raise ConfigurationError(
                f"llm.profiles reference models missing from the catalog: {', '.join(unknown)}"
            )
        self._profiles = {name: tuple(models) for name, models in profiles.items()}
        self.default_profile = default_profile
        self.breakers = breakers

    def candidates(self, profile: str | None = None, model: str | None = None) -> list[str]:
        """Models to try, in order. An explicit ``model`` disables fallback."""
        if model is not None:
            return [model]
        name = profile or self.default_profile
        try:
            ordered = self._profiles[name]
        except KeyError:
            raise ValidationFailedError(f"Unknown model profile {name!r}.") from None
        available = [m for m in ordered if self.breakers.available(m)]
        # If every breaker is open, still try the first choice rather than failing outright.
        return available or [ordered[0]]

    def profiles(self) -> dict[str, tuple[str, ...]]:
        return dict(self._profiles)
