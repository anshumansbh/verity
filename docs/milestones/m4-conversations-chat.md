# M4 — Conversations and basic chat

Status: **Done** · 2026-12-01 (results in roadmap.md)

## Scope

Conversations and message history, chat turns as runs, SSE streaming with resume,
cancellation, a minimal orchestrator (no tools, no skills), the `verity` CLI.

## Design

| Piece | Where | Notes |
|---|---|---|
| Conversations | `conversations` | Owner-scoped; title from the first message (no model call); archive / delete. Messages store canonical llm parts, including provider blocks. |
| Runs | `execution` | M4 subset of ADR-0006: `runs` (status, options, usage, error, cancel flag) and `run_events`. A chat message starts a run (`202 {message, run}`). |
| Execution | `RunService` | **In the API process** as asyncio tasks until the M5 worker exists. On startup, runs left queued/running are marked `failed: interrupted`; on shutdown in-flight runs are recorded the same way. |
| Events | `run_events` + `RunEventHub` | Every event is a row; SSE reads rows after the cursor and the hub only wakes readers (taken before the query, so no lost wake-ups). Replay and live use one code path; `Last-Event-ID` / `?after=` resume. Deltas are coalesced (100 ms). Keepalive comment every 15 s; the stream ends after the terminal event. Closing the stream doesn't cancel the run. |
| Cancel | `POST /v1/runs/{id}/cancel` | Cancels the task; text already streamed is saved with `stop_reason: cancelled`. The cut-off model call is recorded in `model_usage` (`error_code: cancelled`, cost unknown → 0). |
| Context | `orchestration/context.py` | System prompt (agent name, owner, date in the owner's time zone, "no tools yet") + newest history within `chat.context_token_budget` (30k estimated tokens). Automatic prompt caching. |
| History replay | text only | Earlier turns' thinking blocks are **stripped deterministically**: the window slides, and replaying thinking after its prefix changed is rejected by current models (a documented option for sliding windows). Tool loops in M5 keep blocks within a turn. |
| Profile | per message | `options.model_profile` (`fast` default, `balanced`, `deep`). |
| CLI | `verity_cli` (separate package) | `login` (persistent token in `~/.config/verity/client.json`, 0600), `chat` (one-shot or interactive, Ctrl-C cancels, reconnects with `Last-Event-ID`), `conversations`, `show`, `usage`, `whoami`, `logout`. Import contract: never imports server code. |
| Agent identity | `agent.name`, `agent.email` | The agent's own mailbox comes from `VERITY_AGENT__EMAIL` in the git-ignored `.env`; used from M7 (mail) and JS-3 (reports). |

## Acceptance criteria → evidence

1. Chat from the CLI with streaming, history persisted: `tests/integration/test_cli.py`
   (real server process + PostgreSQL, scripted model) and a manual run against the Compose
   stack (real Anthropic endpoint, rejected key → clean `run.failed`).
2. Cancel works: `test_cancel_keeps_partial_answer`.
3. Resume: `test_resume_after_last_event_id`; restart recovery:
   `test_interrupted_runs_are_failed_on_startup`.
4. Failures surface as `run.failed` with a code (missing key, budget exhausted).
5. Every new route requires a device token (route-table test).

**Not yet verified:** a real Claude answer end to end and the VPS deployment — both need
the API key stored on the server (`verity-admin set-api-key anthropic`).

## Not done

- Conversation summaries for long chats (older turns are simply dropped from context).
- Attachments / images from clients; `blobs` table — with voice/Android work.
- Multi-process event fan-out (LISTEN/NOTIFY) and worker execution — M5.
- Ctrl-C in the CLI is exercised manually only; the server-side cancel path is tested.
