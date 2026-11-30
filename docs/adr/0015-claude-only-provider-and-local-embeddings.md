# ADR-0015: Claude as the only model provider initially; local embeddings

- Status: Accepted (owner decision 2026-12-01)
- Date: 2026-12-01

## Context
The owner will use Anthropic Claude via the API. The brief lists four providers, but
building and testing adapters for providers that won't be used is wasted effort.
Anthropic does not offer an embeddings API, and Claude has no speech-to-text or
text-to-speech API, yet memory/knowledge retrieval and intent routing need embeddings.

## Decision
- **Access is through the Anthropic API (Console account, API key, pay-as-you-go)**,
  not a Claude.ai Pro/Max subscription. A subscription does not grant API access for
  self-hosted applications, and reusing subscription login tokens in Verity is not
  permitted. A Console spend limit caps monthly cost.
- Implement only the **Anthropic** adapter in `verity.llm.providers`. The canonical
  gateway interface, catalog and router stay provider-neutral, so OpenAI, Gemini or
  Ollama can be added later as isolated adapters.
- Fallback = between Claude models by requirement profile (e.g. primary → smaller
  model on overload or rate limit), plus retries with backoff.
- **Embeddings** via a small local model on the VPS CPU (e.g. a BGE/Nomic-class model
  through `fastembed`/ONNX Runtime, ~384–768 dims), exposed through the same
  `ModelGateway.embed()` and an embedding space (ADR-0008). Exact model chosen in M3
  after a quick retrieval check.
- **Voice** phase 1 relies on Android on-device STT/TTS (ADR-0016); a server-side audio
  provider is a later ADR.

## Alternatives considered
- Voyage AI embeddings (Anthropic's recommended partner) — good quality, but another
  paid API key and data leaving the VPS; kept as a drop-in alternative.
- Keep all four adapters in scope — rejected as unused work.

## Consequences
An Anthropic outage disables model-driven features; non-model features (history,
tasks, approvals, memory browsing) remain available. Local embeddings cost no money
but use ~0.5–1 GB RAM and some CPU during indexing.

## Amendment: embedding model (M3, 2026-12-01)

Chosen: **`BAAI/bge-small-en-v1.5`** (384 dims, ~67 MB quantised ONNX, ~200 MB RSS when
loaded). `scripts/embedding_check.py` compared four candidates on two small hand-labelled
tasks (job-snippet relevance against an Android Automotive profile; question → stored
fact):

| Model | Job AUC | Precision@8 | Memory top-1 | Score margin | RSS growth |
|---|---|---|---|---|---|
| bge-small-en-v1.5 | 1.00 | 1.00 | 0.80 | 0.186 | ~200 MB |
| snowflake-arctic-embed-s | 1.00 | 1.00 | 0.70 | 0.131 | ~220 MB |
| jina-embeddings-v2-small-en | 1.00 | 1.00 | 0.80 | 0.133 | ~230 MB |
| bge-base-en-v1.5 | 1.00 | 1.00 | 0.70 | 0.222 | ~770 MB |

All rank jobs perfectly on this (easy, 20-item) set, so it is a sanity check rather than a
benchmark. bge-small ties for best memory lookup, separates relevant from irrelevant
jobs better than the other small models, and is the lightest. Its input limit is 512
tokens; long documents are chunked (M9). jina-v2-small (8K tokens) is the drop-in
alternative if long single inputs matter. Changing the model later means a new embedding
space and re-embedding (ADR-0008).
