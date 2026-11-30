"""Local CPU text embeddings (ADR-0015): fastembed + ONNX Runtime, no API cost.

The model is downloaded on first use into ``llm.embedding.cache_dir`` and loaded lazily,
so processes that never embed don't pay its memory. Calls are serialised: on a small VPS
one batch at a time is faster than several competing for the same cores.
"""

import asyncio
from collections.abc import Sequence
from typing import Any, Literal, Protocol

from verity.config import EmbeddingSettings
from verity.llm.errors import ModelConfigurationError

EmbedKind = Literal["query", "document"]


class Embedder(Protocol):
    model: str

    async def embed(self, texts: Sequence[str], *, kind: EmbedKind) -> list[list[float]]: ...


class FastEmbedEmbedder:
    def __init__(self, settings: EmbeddingSettings) -> None:
        self.model = settings.model
        self._settings = settings
        self._engine: Any = None
        self._lock = asyncio.Lock()

    def _load(self) -> Any:
        import onnxruntime
        from fastembed import TextEmbedding

        onnxruntime.disable_telemetry_events()  # no usage telemetry from a private server

        try:
            return TextEmbedding(
                model_name=self._settings.model,
                cache_dir=str(self._settings.cache_dir),
                threads=self._settings.threads,
            )
        except ValueError as exc:  # unsupported model name
            raise ModelConfigurationError(f"Embedding model unavailable: {exc}") from exc

    def _run(self, texts: list[str], kind: EmbedKind) -> list[list[float]]:
        if kind == "query":
            vectors = self._engine.query_embed(texts, batch_size=self._settings.batch_size)
        else:
            vectors = self._engine.passage_embed(texts, batch_size=self._settings.batch_size)
        return [[float(x) for x in v] for v in vectors]

    async def embed(self, texts: Sequence[str], *, kind: EmbedKind) -> list[list[float]]:
        if not texts:
            return []
        async with self._lock:
            if self._engine is None:
                self._engine = await asyncio.to_thread(self._load)
            return await asyncio.to_thread(self._run, list(texts), kind)
