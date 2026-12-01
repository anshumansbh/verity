"""M5: run leases/taint/suspension, steps, tool_invocations, policy_rules, approval_requests.

Revision ID: 0005_execution_tools
Revises: 0004_conversations_runs
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0005_execution_tools"
down_revision: str | None = "0004_conversations_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES_M5 = "status IN ('queued', 'running', 'suspended', 'completed', 'failed', 'cancelled')"
STATUSES_M4 = "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')"
INVOCATION = (
    "status IN ('awaiting_approval', 'started', 'succeeded', 'failed', 'denied', "
    "'declined', 'unknown')"
)


def _ts(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now() if now else None,
    )


def _jsonb(name: str, *, nullable: bool = False, default: str | None = None) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name,
        pg.JSONB(),
        nullable=nullable,
        server_default=sa.text(default) if default else None,
    )


def upgrade() -> None:
    op.drop_constraint("ck_runs_status", "runs", type_="check")
    op.create_check_constraint("ck_runs_status", "runs", STATUSES_M5)
    op.drop_index("ix_runs_active", table_name="runs")
    op.create_index(
        "ix_runs_active",
        "runs",
        ["status"],
        postgresql_where=sa.text("status IN ('queued', 'running', 'suspended')"),
    )
    op.add_column(
        "runs", sa.Column("tainted", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column("runs", sa.Column("lease_owner", sa.String(100), nullable=True))
    op.add_column("runs", _ts("lease_expires_at", nullable=True))
    op.add_column(
        "runs", sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    op.add_column(
        "runs", sa.Column("active_s", sa.Float(), server_default=sa.text("0"), nullable=False)
    )

    op.create_table(
        "steps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        _jsonb("data", default="'{}'"),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        sa.PrimaryKeyConstraint("id", name="pk_steps"),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name="fk_steps_run_id_runs", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("run_id", "key", name="uq_steps_run_id_key"),
        sa.CheckConstraint("status IN ('running', 'completed')", name="ck_steps_status"),
    )

    op.create_table(
        "tool_invocations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(300), nullable=False),
        sa.Column("tool_name", sa.String(200), nullable=False),
        sa.Column("tool_version", sa.String(50), nullable=False),
        sa.Column("risk", sa.String(30), nullable=False),
        _jsonb("arguments"),
        sa.Column("arguments_hash", sa.LargeBinary(), nullable=False),
        _jsonb("decision"),
        sa.Column("status", sa.String(30), nullable=False),
        _jsonb("result", nullable=True),
        _jsonb("error", nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        _ts("started_at", nullable=True),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        sa.PrimaryKeyConstraint("id", name="pk_tool_invocations"),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name="fk_tool_invocations_run_id_runs", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_tool_invocations_idempotency_key"),
        sa.CheckConstraint(INVOCATION, name="ck_tool_invocations_status"),
    )
    op.create_index("ix_tool_invocations_run_id", "tool_invocations", ["run_id"])

    op.create_table(
        "policy_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        _jsonb("match"),
        sa.Column("effect", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        _ts("expires_at", nullable=True),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        sa.PrimaryKeyConstraint("id", name="pk_policy_rules"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_policy_rules_user_id_users", ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "effect IN ('allow', 'require_approval', 'deny')", name="ck_policy_rules_effect"
        ),
        sa.CheckConstraint(
            "source IN ('user', 'skill_default', 'approval_grant')", name="ck_policy_rules_source"
        ),
    )
    op.create_index("ix_policy_rules_user_id_priority", "policy_rules", ["user_id", "priority"])

    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("tool_invocation_id", sa.Uuid(), nullable=False),
        sa.Column("tool_name", sa.String(200), nullable=False),
        sa.Column("risk", sa.String(30), nullable=False),
        sa.Column("summary", sa.String(1000), nullable=False),
        _jsonb("arguments_preview"),
        sa.Column("arguments_hash", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(20), server_default=sa.text("'pending'"), nullable=False),
        _ts("decided_at", nullable=True),
        sa.Column("remember", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _ts("expires_at"),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        sa.PrimaryKeyConstraint("id", name="pk_approval_requests"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_approval_requests_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name="fk_approval_requests_run_id_runs", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tool_invocation_id"],
            ["tool_invocations.id"],
            name="fk_approval_requests_tool_invocation_id_tool_invocations",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tool_invocation_id", name="uq_approval_requests_tool_invocation_id"),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'denied', 'expired', 'cancelled')",
            name="ck_approval_requests_status",
        ),
    )
    op.create_index(
        "ix_approval_requests_user_id_status", "approval_requests", ["user_id", "status"]
    )


def downgrade() -> None:
    op.drop_table("approval_requests")
    op.drop_table("policy_rules")
    op.drop_table("tool_invocations")
    op.drop_table("steps")
    for column in ("active_s", "attempts", "lease_expires_at", "lease_owner", "tainted"):
        op.drop_column("runs", column)
    op.execute("UPDATE runs SET status = 'failed' WHERE status = 'suspended'")
    op.drop_index("ix_runs_active", table_name="runs")
    op.create_index(
        "ix_runs_active",
        "runs",
        ["status"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.drop_constraint("ck_runs_status", "runs", type_="check")
    op.create_check_constraint("ck_runs_status", "runs", STATUSES_M4)
