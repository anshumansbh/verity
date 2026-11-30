# ADR-0018: Skills may own a PostgreSQL schema

- Status: Accepted (owner decision 2026-12-01)
- Date: 2026-12-01

## Context
Skills were limited to a generic JSON document store (`ctx.storage`). The Job Search
skill needs eight related entities with indexed queries (company, title, location,
score, dates, source, status), similarity search and history — a relational workload.

## Decision
- A skill may declare `storage: schema`. It owns PostgreSQL schema `skill_<id>`, ships
  Alembic migrations in its package (own version table in its schema), and the
  platform applies them at install/upgrade.
- The skill gets `ctx.db`: an async SQLAlchemy session with `search_path` set to its
  schema, through a database role that has rights only on that schema.
- References to platform data are by id only; no foreign keys into, or queries
  against, platform tables.
- Uninstall with data deletion drops the schema.

## Alternatives considered
- JSON document store only — weak querying, indexes and integrity.
- Tables in the platform's migration history — couples skills to core releases.

## Consequences
Skills depend on SQLAlchemy/Alembic; skill schemas are reviewed with the skill. The
database role per skill gives a real (not only conventional) boundary.
