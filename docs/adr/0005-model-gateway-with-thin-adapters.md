# ADR-0005: Own model gateway with thin provider adapters

- Status: Accepted (implemented in M3, 2026-12-01)
- Date: 2026-12-01

## Context
Four providers (Anthropic, OpenAI, Google Gemini, Ollama) must be reachable through
one interface with streaming, tool use, structured output, embeddings, usage tracking
and fallback. Business logic must not depend on any provider.

## Decision
Implement `verity.llm` with a canonical message/tool format and one adapter per
provider using the official SDK (Ollama via its HTTP API or OpenAI-compatible
endpoint). Router selects models from requirement profiles and ordered preferences,
with per-provider circuit breakers. Provider SDK imports are confined to
`verity.llm.providers` (import-linter).

## Alternatives considered
- **LiteLLM** — broad coverage quickly, but a large dependency whose abstractions
  (OpenAI-shaped) leak provider differences such as reasoning blocks and prompt
  caching; it would also become the de facto contract. Could still be used *inside* a
  single adapter later.
- **LangChain / similar frameworks** — too much framework for the boundary we need.

## Amendment (2026-12-01)
The owner uses Claude only. Only the Anthropic adapter is built initially; see ADR-0015.

## Consequences
More code to maintain (four adapters), offset by contract tests with recorded fixtures.
New providers are an adapter plus catalog entries.
