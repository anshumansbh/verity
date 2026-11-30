"""ModelGateway: the only way the platform talks to models (ADR-0005).

Every call: budget check → router candidates → adapter (streaming) → usage + cost record.
On an unavailability error the next model in the profile is tried, unless text has
already been streamed to the caller (switching models mid-answer would garble it).
"""

import asyncio
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from opentelemetry import trace
from pydantic import BaseModel, ValidationError

from verity.config import LlmSettings
from verity.kernel.errors import ValidationFailedError
from verity.llm.catalog import ModelCatalog, ModelInfo
from verity.llm.embeddings import Embedder, EmbedKind
from verity.llm.errors import (
    ModelConfigurationError,
    ModelError,
    ModelOutputError,
    ModelRefusalError,
    ModelUnavailableError,
)
from verity.llm.providers import ChatProvider
from verity.llm.router import ModelRouter
from verity.llm.types import (
    ChatRequest,
    ChatResponse,
    Completed,
    ProviderResult,
    StreamEvent,
    TextDelta,
    Usage,
)
from verity.llm.usage import UsageRecorder, UsageSummary
from verity.observability import get_logger

log = get_logger(__name__)
_tracer = trace.get_tracer("verity.llm")


@dataclass(frozen=True)
class Structured[M: BaseModel]:
    value: M
    response: ChatResponse


class ModelGateway:
    def __init__(
        self,
        provider: ChatProvider,
        router: ModelRouter,
        catalog: ModelCatalog,
        usage: UsageRecorder,
        settings: LlmSettings,
        embedder: Embedder | None = None,
    ) -> None:
        self._provider = provider
        self._router = router
        self._catalog = catalog
        self._usage = usage
        self._settings = settings
        self._embedder = embedder

    async def chat(
        self,
        request: ChatRequest,
        *,
        purpose: str,
        profile: str | None = None,
        model: str | None = None,
        run_id: UUID | None = None,
        step_id: UUID | None = None,
    ) -> ChatResponse:
        async for event in self.stream(
            request, purpose=purpose, profile=profile, model=model, run_id=run_id, step_id=step_id
        ):
            if isinstance(event, Completed):
                return event.response
        raise ModelError("Model stream ended without a result.")  # pragma: no cover

    async def structured[T: BaseModel](
        self,
        request: ChatRequest,
        output_type: type[T],
        *,
        purpose: str,
        profile: str | None = None,
        model: str | None = None,
        run_id: UUID | None = None,
        step_id: UUID | None = None,
    ) -> Structured[T]:
        """A response guaranteed (by the provider's constrained decoding, then validated
        here) to parse as ``output_type``."""
        request = request.model_copy(update={"output_schema": output_type.model_json_schema()})
        response = await self.chat(
            request, purpose=purpose, profile=profile, model=model, run_id=run_id, step_id=step_id
        )
        if response.stop_reason == "refusal":
            raise ModelRefusalError(
                "The model declined to answer.", category=response.refusal_category
            )
        if response.stop_reason == "max_tokens":
            raise ModelOutputError("Structured output was cut off; raise max_tokens.")
        try:
            value = output_type.model_validate_json(response.text)
        except ValidationError as exc:
            raise ModelOutputError(
                f"Output did not match {output_type.__name__}: {exc.error_count()} error(s)."
            ) from None
        return Structured(value=value, response=response)

    async def stream(
        self,
        request: ChatRequest,
        *,
        purpose: str,
        profile: str | None = None,
        model: str | None = None,
        run_id: UUID | None = None,
        step_id: UUID | None = None,
    ) -> AsyncIterator[StreamEvent]:
        await self._usage.check_budget(self._settings.daily_cost_limit_usd)
        candidates = self._router.candidates(profile, model)
        profile_name = None if model else (profile or self._router.default_profile)
        tried: list[str] = []
        last_error: ModelError | None = None

        for model_id in candidates:
            info = self._catalog.get(model_id)
            if info is None:
                raise ValidationFailedError(f"Model {model_id!r} is not in the catalog.")
            max_tokens = min(
                request.max_tokens or self._settings.default_max_tokens, info.max_output_tokens
            )
            # A plain span (not "current"): context can't be held across generator yields.
            span = _tracer.start_span(
                "llm.chat",
                attributes={
                    "gen_ai.system": info.provider,
                    "gen_ai.request.model": model_id,
                    "gen_ai.request.max_tokens": max_tokens,
                    "verity.llm.purpose": purpose,
                },
            )
            started = time.monotonic()
            streamed = False
            result: ProviderResult | None = None
            try:
                async for item in self._provider.stream(model_id, request, max_tokens):
                    if isinstance(item, TextDelta):
                        streamed = True
                        yield item
                    else:
                        result = item
                if result is None:
                    raise ModelError("Provider stream ended without a final message.")
            except asyncio.CancelledError:
                # The caller cancelled mid-call. Tokens already billed are unknown here; the
                # row records that a call was cut off (cost 0 is an underestimate).
                span.set_attribute("error.type", "cancelled")
                span.end()
                await asyncio.shield(
                    self._usage.record(
                        purpose=purpose,
                        provider=info.provider,
                        model=model_id,
                        profile=profile_name,
                        usage=Usage(),
                        cost_usd=Decimal(0),
                        latency_ms=int((time.monotonic() - started) * 1000),
                        outcome="error",
                        error_code="cancelled",
                        run_id=run_id,
                        step_id=step_id,
                    )
                )
                raise
            except ModelError as exc:
                latency_ms = int((time.monotonic() - started) * 1000)
                span.set_attribute("error.type", exc.code)
                span.end()
                if isinstance(exc, ModelUnavailableError):
                    self._router.breakers.record_failure(model_id)
                await self._usage.record(
                    purpose=purpose,
                    provider=info.provider,
                    model=model_id,
                    profile=profile_name,
                    usage=Usage(),
                    cost_usd=Decimal(0),
                    latency_ms=latency_ms,
                    outcome="error",
                    error_code=exc.code,
                    request_id=exc.extra.get("request_id"),
                    run_id=run_id,
                    step_id=step_id,
                )
                log.warning(
                    "llm.call_failed",
                    model=model_id,
                    purpose=purpose,
                    error=exc.code,
                    streamed=streamed,
                )
                if not exc.fallback or streamed:
                    raise
                tried.append(model_id)
                last_error = exc
                continue

            latency_ms = int((time.monotonic() - started) * 1000)
            self._router.breakers.record_success(model_id)
            response = ChatResponse(
                **dict(result),
                provider=info.provider,
                cost_usd=info.cost(result.usage),
                latency_ms=latency_ms,
                profile=profile_name,
                fallback_from=tuple(tried),
            )
            span.set_attributes(
                {
                    "gen_ai.response.model": response.model,
                    "gen_ai.usage.input_tokens": response.usage.prompt_tokens,
                    "gen_ai.usage.output_tokens": response.usage.output_tokens,
                    "gen_ai.response.finish_reasons": [response.stop_reason],
                }
            )
            span.end()
            await self._usage.record(
                purpose=purpose,
                provider=info.provider,
                model=response.model,
                profile=profile_name,
                usage=response.usage,
                cost_usd=response.cost_usd,
                latency_ms=latency_ms,
                outcome="refusal" if response.stop_reason == "refusal" else "success",
                request_id=response.request_id,
                run_id=run_id,
                step_id=step_id,
            )
            log.info(
                "llm.call",
                model=response.model,
                purpose=purpose,
                stop_reason=response.stop_reason,
                input_tokens=response.usage.prompt_tokens,
                output_tokens=response.usage.output_tokens,
                cost_usd=str(response.cost_usd),
                latency_ms=latency_ms,
                fallback_from=tried or None,
            )
            yield Completed(response=response)
            return

        assert last_error is not None
        raise last_error

    async def embed(
        self, texts: Sequence[str], *, kind: EmbedKind = "document"
    ) -> list[list[float]]:
        if self._embedder is None:
            raise ModelConfigurationError("Embeddings are disabled (llm.embedding.enabled).")
        return await self._embedder.embed(texts, kind=kind)

    @property
    def embedding_model(self) -> str | None:
        return None if self._embedder is None else self._embedder.model

    async def spent_today(self) -> Decimal:
        return await self._usage.spent_today()

    async def usage_summary(self, *, days: int) -> UsageSummary:
        return await self._usage.summary(
            days=days, daily_limit_usd=self._settings.daily_cost_limit_usd
        )

    def profiles(self) -> dict[str, tuple[str, ...]]:
        return self._router.profiles()

    def models(self) -> list[tuple[ModelInfo, bool]]:
        """Catalog entries with whether their circuit breaker is currently open."""
        return [
            (info, self._router.breakers.is_open(info.id))
            for model_id in self._catalog.ids()
            if (info := self._catalog.get(model_id)) is not None
        ]

    async def aclose(self) -> None:
        await self._provider.aclose()
