# ADR-0004: Plugin trust model — in-process for first-party, MCP for untrusted

- Status: Proposed
- Date: 2026-12-01

## Context
Python offers no reliable in-process sandbox. Skills loaded in-process can read memory,
environment and the database connection regardless of the SDK boundary.

## Decision
- Skills and integrations loaded in-process are **trusted, first-party code** living in
  this repository (or explicitly installed and reviewed by the owner).
- Third-party or untrusted capabilities are integrated **out of process** via MCP (stdio
  server in its own container, or remote HTTP). Their tools are registered with
  conservative risk classes and go through the same Tool Executor and policies.
- The SDK boundary exists for maintainability and testability, not as a security
  control, and is documented that way.

## Alternatives considered
- WASM / subprocess sandboxes for Python skills — significant complexity, immature for
  this use; revisit if a third-party skill ecosystem becomes a goal.

## Consequences
Installing a Python skill is equivalent to installing software on the server; the UI
and docs must say so.
