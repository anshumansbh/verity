# ADR-0021: Persistent device sessions; no browser sessions

- Status: Accepted (owner requirement 2026-12-01: "the Android app is always logged in
  once the first login succeeds")
- Date: 2026-12-01
- Amends: security-model.md §3, ADR-0016 (device pairing)

## Context
The clients are a CLI and an Android app (ADR-0016); there is no web UI. The owner wants
the Android app to stay signed in indefinitely after one successful login. The API is
internet-facing (ADR-0017).

## Decision
- **Device tokens**: a successful password login from a client creates a *device* and
  returns an opaque bearer token (`vrt_` + 256 random bits). Only its SHA-256 hash is
  stored. Tokens **do not expire**; they end only when revoked (logout, `verity-admin
  revoke-device`, `DELETE /v1/devices/{id}`, or "revoke all").
- Changing the password does **not** revoke devices unless explicitly requested, so the
  phone stays signed in.
- Login brute-force protection (progressive delay per account) never affects existing
  device tokens — an attack on the password cannot log the phone out.
- Devices record `last_used_at`, `last_ip` and user agent so unfamiliar devices are
  visible; every login, failure and revocation is audited.
- The Android app stores the token in the Android Keystore (encrypted shared
  preferences) — specified for M10.
- **No cookie sessions and no CSRF machinery**: there is no browser client. The CLI uses
  the same device login. Pairing codes are dropped (password login on the device
  replaces them).
- **No HTTP setup endpoint**: the owner account is created on the server with
  `verity-admin create-owner`, so a freshly deployed instance can't be claimed by the
  first visitor.

## Alternatives considered
- Short-lived access token + rotating refresh token: detects some token theft via
  reuse, but adds client complexity and failure modes (lost refresh races log the phone
  out). Opaque tokens checked against the database are already revocable instantly.
  Revisit if a token-theft concern appears.
- Fixed expiry (e.g. 90 days): contradicts the owner requirement.

## Consequences
A stolen device token works until revoked. Mitigations: tokens never logged or shown
again, hashed at rest, device list with last use, one-command revocation, TLS only.
