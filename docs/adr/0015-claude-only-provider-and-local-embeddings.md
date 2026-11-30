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
