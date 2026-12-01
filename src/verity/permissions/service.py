"""Approvals and policy rules (ADR-0010)."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from verity.audit import AuditLog
from verity.config import ExecutionSettings
from verity.db import Database
from verity.execution import RunService
from verity.execution.models import RunRow
from verity.kernel.errors import ConflictError, NotFoundError
from verity.kernel.ids import new_id
from verity.observability import get_logger
from verity.permissions.models import ApprovalRow, PolicyRuleRow
from verity.permissions.policy import Effect
from verity.permissions.schemas import Approval, PolicyRule, RuleMatch

log = get_logger(__name__)
GRANT_PRIORITY = 1000  # after user rules (which default to 100)


class PermissionService:
    def __init__(
        self, db: Database, runs: RunService, audit: AuditLog, settings: ExecutionSettings
    ) -> None:
        self._db = db
        self._runs = runs
        self._audit = audit
        self._settings = settings

    # ------------------------------------------------------------------ approvals
    def request(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        run_id: UUID,
        invocation_id: UUID,
        tool_name: str,
        risk: str,
        summary: str,
        preview: dict[str, Any],
        arguments_hash: bytes,
    ) -> ApprovalRow:
        row = ApprovalRow(
            id=new_id(),
            user_id=user_id,
            run_id=run_id,
            tool_invocation_id=invocation_id,
            tool_name=tool_name,
            risk=risk,
            summary=summary[:1000],
            arguments_preview=preview,
            arguments_hash=arguments_hash,
            status="pending",
            remember=False,
            expires_at=datetime.now(UTC) + timedelta(seconds=self._settings.approval_ttl_s),
        )
        session.add(row)
        return row

    async def for_invocation(self, session: AsyncSession, invocation_id: UUID) -> ApprovalRow:
        row = (
            await session.execute(
                select(ApprovalRow).where(ApprovalRow.tool_invocation_id == invocation_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("No approval for this invocation.")
        return row

    async def list_approvals(
        self, user_id: UUID, *, status: str | None = "pending", limit: int = 50
    ) -> list[Approval]:
        stmt = select(ApprovalRow).where(ApprovalRow.user_id == user_id)
        if status is not None:
            stmt = stmt.where(ApprovalRow.status == status)
        stmt = stmt.order_by(ApprovalRow.created_at.desc()).limit(limit)
        async with self._db.sessions() as session:
            return [Approval.model_validate(r) for r in (await session.execute(stmt)).scalars()]

    async def decide(
        self, user_id: UUID, approval_id: UUID, *, approve: bool, remember: bool = False
    ) -> Approval:
        now = datetime.now(UTC)
        conflict: str | None = None
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(ApprovalRow)
                    .where(ApprovalRow.id == approval_id, ApprovalRow.user_id == user_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError("No such approval.")
            if row.status != "pending":
                raise ConflictError(f"This approval is already {row.status}.")
            run_status = (
                await session.execute(select(RunRow.status).where(RunRow.id == row.run_id))
            ).scalar_one()
            if row.expires_at <= now:
                await self._close(session, row, "expired", now)
                conflict = "This approval has expired."
            elif run_status not in ("suspended", "queued", "running"):
                await self._close(session, row, "cancelled", now)
                conflict = f"The run is {run_status}."
        if conflict is not None:  # the closure above is committed first
            raise ConflictError(conflict)
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(ApprovalRow)
                    .where(ApprovalRow.id == approval_id, ApprovalRow.status == "pending")
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise ConflictError("This approval was decided concurrently.")
            row.status = "approved" if approve else "denied"
            row.decided_at = now
            row.remember = remember and approve
            if row.remember:
                session.add(
                    PolicyRuleRow(
                        id=new_id(),
                        user_id=user_id,
                        priority=GRANT_PRIORITY,
                        match={"tool": row.tool_name, "trigger_kind": "chat", "tainted": False},
                        effect=Effect.ALLOW.value,
                        source="approval_grant",
                        description=f"Remembered approval for {row.tool_name}",
                        expires_at=now + timedelta(days=self._settings.grant_ttl_days),
                    )
                )
            await self._audit.record(
                session,
                actor=f"user:{user_id}",
                action="approval.decide",
                target=f"approval:{row.id}",
                details={
                    "tool": row.tool_name,
                    "approved": approve,
                    "remember": row.remember,
                    "run_id": str(row.run_id),
                },
            )
            await self._runs.add_event(
                session,
                row.run_id,
                "approval.decided",
                {"approval_id": str(row.id), "status": row.status},
            )
            await self._runs.requeue(session, row.run_id)
            await session.flush()
            result = Approval.model_validate(row)
        self._runs.hub.notify(result.run_id)
        return result

    async def expire_due(self) -> int:
        """Expire overdue approvals (their runs resume and see 'declined'), and close
        approvals whose run already finished. Called by the worker's maintenance loop."""
        now = datetime.now(UTC)
        count = 0
        async with self._db.transaction() as session:
            rows = (
                (
                    await session.execute(
                        select(ApprovalRow)
                        .join(RunRow, RunRow.id == ApprovalRow.run_id)
                        .where(
                            ApprovalRow.status == "pending",
                            (ApprovalRow.expires_at <= now)
                            | RunRow.status.in_(("completed", "failed", "cancelled")),
                        )
                        .with_for_update(of=ApprovalRow, skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                run_status = (
                    await session.execute(select(RunRow.status).where(RunRow.id == row.run_id))
                ).scalar_one()
                active = run_status in ("suspended", "queued", "running")
                await self._close(session, row, "expired" if active else "cancelled", now)
                count += 1
        return count

    async def _close(
        self, session: AsyncSession, row: ApprovalRow, status: str, now: datetime
    ) -> None:
        row.status, row.decided_at = status, now
        await self._runs.add_event(
            session, row.run_id, "approval.decided", {"approval_id": str(row.id), "status": status}
        )
        await self._runs.requeue(session, row.run_id)

    # ------------------------------------------------------------------ rules
    async def list_rules(self, user_id: UUID) -> list[PolicyRule]:
        async with self._db.sessions() as session:
            rows = await session.execute(
                select(PolicyRuleRow)
                .where(PolicyRuleRow.user_id == user_id)
                .order_by(PolicyRuleRow.priority, PolicyRuleRow.created_at)
            )
            return [PolicyRule.model_validate(r) for r in rows.scalars()]

    async def add_rule(
        self,
        user_id: UUID,
        *,
        match: RuleMatch,
        effect: Effect,
        priority: int = 100,
        description: str | None = None,
        expires_at: datetime | None = None,
    ) -> PolicyRule:
        match_data = match.model_dump(exclude_none=True)
        async with self._db.transaction() as session:
            row = PolicyRuleRow(
                id=new_id(),
                user_id=user_id,
                priority=priority,
                match=match_data,
                effect=effect.value,
                source="user",
                description=description,
                expires_at=expires_at,
            )
            session.add(row)
            await self._audit.record(
                session,
                actor=f"user:{user_id}",
                action="policy.rule_added",
                target=f"policy_rule:{row.id}",
                details={"match": match_data, "effect": effect.value, "priority": priority},
            )
            await session.flush()
            await session.refresh(row)
            return PolicyRule.model_validate(row)

    async def delete_rule(self, user_id: UUID, rule_id: UUID) -> None:
        async with self._db.transaction() as session:
            result = await session.execute(
                delete(PolicyRuleRow)
                .where(PolicyRuleRow.id == rule_id, PolicyRuleRow.user_id == user_id)
                .returning(PolicyRuleRow.id)
            )
            if result.scalar_one_or_none() is None:
                raise NotFoundError("No such rule.")
            await self._audit.record(
                session,
                actor=f"user:{user_id}",
                action="policy.rule_deleted",
                target=f"policy_rule:{rule_id}",
            )
