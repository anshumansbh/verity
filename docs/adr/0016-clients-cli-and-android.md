# ADR-0016: Clients — CLI and Android app (chat + voice)

- Status: Accepted (owner decision 2026-12-01)
- Date: 2026-12-01

## Context
The owner will use Verity from a terminal and from an Android phone with chat and
voice. The backend must stay client-independent.

## Decision
- **CLI** (`clients/cli`, Python + Typer + httpx) in this repository; it uses only the
  public HTTP API and ships from M4.
- **Android app** in a **separate repository** (Kotlin, Jetpack Compose), consuming the
  OpenAPI contract. Built at M10, after the backend contracts it depends on are stable.
- Devices authenticate by **pairing**: a short-lived code from an existing session is
  exchanged for a per-device scoped API token (stored in Android Keystore).
- Approvals and digests reach the phone via **FCM push** from a new `notifications`
  module; push payloads contain only ids and a short summary, never content or secrets.
- Voice phase 1 uses Android's on-device speech recognition and TTS; the backend
  receives text and streams text, so voice and chat share one backend path.

## Consequences
FCM requires a Firebase project (free) and its service-account credential stored in
the vault. No web UI is planned; the API docs (Swagger) serve for debugging.
