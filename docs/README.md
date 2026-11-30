# Verity — Design Package (Milestone 0)

Status: **Draft for review** · 2026-12-01

This directory holds the design that must be reviewed before the first application
module is written (see Master Instructions §13).

| # | Deliverable | Document |
|---|-------------|----------|
| 1 | Architecture document | [architecture.md](architecture.md) |
| 2 | Repository structure | [repository-structure.md](repository-structure.md) |
| 3 | Core domain models | [domain-model.md](domain-model.md) |
| 4 | Module dependency diagram | [architecture.md §5](architecture.md#5-module-dependency-diagram) |
| 5 | Database schema proposal | [database-schema.md](database-schema.md) |
| 6 | API contract proposal | [api-contracts.md](api-contracts.md) |
| 7 | Security model | [security-model.md](security-model.md) |
| 8 | Development roadmap | [roadmap.md](roadmap.md) |
| 9 | Architecture decision records | [adr/](adr/) |
| — | Risks, unnecessary complexity, missing boundaries | [design-review.md](design-review.md) |
| — | Job Search skill design + plan | [skills/job-search/design.md](skills/job-search/design.md) |

## Decisions made (2026-12-01)

- Single user (ADR-0012) · first skill: **Job Search** · personal Microsoft account ·
  clients: CLI + Android app with chat and voice (ADR-0016) · model provider: Claude
  only, local embeddings (ADR-0015) · deployment: own VPS behind Caddy (ADR-0017).

## Still open

- Background jobs: PostgreSQL queue (ADR-0007, accepted).
- Job Search: [skills/job-search/design.md §14](skills/job-search/design.md#14-open-decisions-for-the-owner)
  (skill-owned schema, Workday, web search provider, budgets, self-send email rule, resume).
- Claude API key (needed from M3).
