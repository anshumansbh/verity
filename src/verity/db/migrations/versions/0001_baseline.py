"""Baseline: database extensions required by later milestones.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")  # pgvector (ADR-0008)
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")  # trigram similarity / search
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")  # case-insensitive emails (M2)


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS citext")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
    op.execute("DROP EXTENSION IF EXISTS vector")
