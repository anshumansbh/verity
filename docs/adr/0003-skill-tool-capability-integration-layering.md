# ADR-0003: Skill → Tool → Capability → Integration layering and public SDK

- Status: Proposed
- Date: 2026-12-01

## Context
Skills must not contain provider-specific code, integrations must not bypass
authorization, and new skills/integrations should not require core changes. If tools
are written per provider (`graph_send_mail`), provider coupling simply moves from
skills to tools, and skills end up naming providers.

## Decision
- Introduce **capabilities**: provider-neutral Python protocols in `verity.sdk.capabilities`
  (`EmailCapability`, `CalendarCapability`, `TasksCapability`, `FilesCapability`,
  `NotesCapability`, `GeoCapability`, `WebSearchCapability`, …).
- **Integrations** implement capabilities and own auth, clients and error mapping.
- **Tools** are defined per capability action (`email.send`), with risk class and
  schemas, and are bound at execution time to the capability implementation of the
  user's selected connection.
- **Skills** declare the tools and capabilities they need in a manifest and receive a
  scoped `SkillContext`.
- Plugins depend only on `verity.sdk`, which is semver-versioned independently.
- Provider-specific features with no neutral equivalent are exposed as namespaced tools
  (`msgraph.onenote.get_page_html`) owned by the integration, still going through the
  executor.

## Alternatives considered
- Tools per provider — simpler at first, but makes skills provider-aware.
- Skills calling integrations directly — violates the authorization requirement.

## Consequences
Capability interfaces need care: too narrow and they can't express provider features,
too wide and every integration must stub methods. Mitigation: small core interfaces
plus optional extension protocols, and namespaced provider tools as an escape hatch.
