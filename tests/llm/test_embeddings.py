"""Runs the real local embedding model. Skipped unless it is already downloaded
(``uv run python scripts/embedding_check.py BAAI/bge-small-en-v1.5`` fetches it)."""

from pathlib import Path

import numpy as np
import pytest

from verity.config import EmbeddingSettings
from verity.llm.embeddings import FastEmbedEmbedder

CACHE = Path("data/models")
pytestmark = pytest.mark.skipif(
    not any(CACHE.glob("*bge-small-en-v1.5*")), reason="embedding model not downloaded"
)


async def test_local_embeddings_rank_related_text_higher() -> None:
    embedder = FastEmbedEmbedder(EmbeddingSettings(cache_dir=CACHE, threads=1))
    docs = await embedder.embed(
        ["Android Automotive infotainment developer, Kotlin", "Pastry chef, French bakery"],
        kind="document",
    )
    (query,) = await embedder.embed(["AAOS Android car apps job"], kind="query")
    assert len(query) == 384
    sims = [float(np.dot(query, d) / (np.linalg.norm(query) * np.linalg.norm(d))) for d in docs]
    assert sims[0] > sims[1] + 0.1
    assert await embedder.embed([], kind="query") == []
