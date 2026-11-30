# ADR-0013: SSE for run streaming, WebSocket for voice

- Status: Accepted (text streaming implemented in M4, 2026-12-01)
- Date: 2026-12-01

## Context
Clients need incremental model output, tool progress and approval prompts; voice needs
bidirectional low-latency audio.

## Decision
- Text: the client POSTs a message (202 + run id) and subscribes to
  `GET /v1/runs/{id}/events` via Server-Sent Events, with `Last-Event-ID` replay from
  `run_events`. Runs are decoupled from the HTTP connection — closing the stream does not
  cancel the run.
- Voice: WebSocket sessions carrying audio frames and control messages.

## Consequences
SSE works through proxies and is trivial for clients; two transports to maintain, each
used where it fits.
