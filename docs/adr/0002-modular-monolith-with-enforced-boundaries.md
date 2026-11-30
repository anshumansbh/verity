# ADR-0002: Modular monolith with enforced boundaries

- Status: Proposed
- Date: 2026-12-01

## Context
The platform has ~17 conceptual modules but one developer and a self-hosted target.
Microservices would add network failure modes, deployment overhead and distributed
transactions with no demonstrated need. A monolith without enforcement tends to decay
into a tangle.

## Decision
- One Python package (`verity`) deployed as one image running as `api` and `worker`
  processes (the scheduler is a periodic job, ADR-0007).
- Each module is a subpackage with a public interface exported from its `__init__.py`.
- The dependency graph in architecture.md §5 is enforced in CI by `import-linter`
  (layers + forbidden contracts), including "plugins import only `verity.sdk`".
- Modules do not read each other's tables; they call services or react to events.

## Alternatives considered
- **Microservices** — rejected (no scaling or team-autonomy requirement).
- **Unenforced monolith** — rejected; boundaries erode silently.

## Consequences
Extracting a module into a service later is feasible because its interface and data
ownership are already explicit. Some indirection (services instead of joins across
modules) costs a little performance, acceptable at personal scale.
