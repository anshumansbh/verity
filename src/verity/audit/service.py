"""Audit log writer and verifier.

Each row's ``hash = SHA-256(prev_hash || canonical_json(fields))``. Writers take a
transaction-scoped advisory lock so the chain stays linear under concurrency. Entries
are written in the caller's transaction: if the audited action rolls back, so does its
audit entry. A database trigger rejects UPDATE/DELETE/TRUNCATE; the chain additionally
detects tampering by anyone able to bypass the trigger.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from opentelemetry import trace
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from verity.audit.models import AuditEntryRow
from verity.observability.redaction import redact_value

Outcome = Literal["success", "failure", "denied"]
GENESIS_HASH = bytes(32)
_LOCK_KEY = 0x5645524954590001  # "VERITY" + 1: audit chain advisory lock


def _canonical(value: Any) -> Any:
    # Round-trip through JSON so hashed data equals what jsonb returns later.
    return json.loads(json.dumps(value, default=str))


def compute_hash(
    prev_hash: bytes,
    *,
    at: datetime,
    actor: str,
    action: str,
    target: str | None,
    outcome: str,
    details: dict[str, Any],
) -> bytes:
    payload = json.dumps(
        {
            "at": at.astimezone(UTC).isoformat(timespec="microseconds"),
            "actor": actor,
            "action": action,
            "target": target,
            "outcome": outcome,
            "details": details,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    return hashlib.sha256(prev_hash + payload).digest()


@dataclass(frozen=True)
class AuditVerification:
    ok: bool
    entries_checked: int
    first_bad_id: int | None = None
    reason: str | None = None


class AuditLog:
    async def record(
        self,
        session: AsyncSession,
        *,
        actor: str,
        action: str,
        outcome: Outcome = "success",
        target: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Append an entry inside the caller's transaction. Details must not hold secrets;
        they are passed through log redaction as a safety net."""
        clean_details = _canonical(redact_value(details or {}))
        at = datetime.now(UTC)
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})
        prev = (
            await session.execute(
                select(AuditEntryRow.hash).order_by(AuditEntryRow.id.desc()).limit(1)
            )
        ).scalar_one_or_none() or GENESIS_HASH
        span = trace.get_current_span().get_span_context()
        session.add(
            AuditEntryRow(
                at=at,
                actor=actor,
                action=action,
                target=target,
                outcome=outcome,
                details=clean_details,
                trace_id=format(span.trace_id, "032x") if span.is_valid else None,
                prev_hash=prev,
                hash=compute_hash(
                    prev,
                    at=at,
                    actor=actor,
                    action=action,
                    target=target,
                    outcome=outcome,
                    details=clean_details,
                ),
            )
        )
        await session.flush()

    async def verify(self, session: AsyncSession, *, batch_size: int = 1000) -> AuditVerification:
        expected_prev = GENESIS_HASH
        checked = 0
        last_id = 0
        while True:
            rows = (
                await session.execute(
                    select(AuditEntryRow)
                    .where(AuditEntryRow.id > last_id)
                    .order_by(AuditEntryRow.id)
                    .limit(batch_size)
                )
            ).scalars()
            batch = list(rows)
            if not batch:
                return AuditVerification(ok=True, entries_checked=checked)
            for row in batch:
                if row.prev_hash != expected_prev:
                    return AuditVerification(
                        False, checked, row.id, "prev_hash does not match the previous entry"
                    )
                recomputed = compute_hash(
                    row.prev_hash,
                    at=row.at,
                    actor=row.actor,
                    action=row.action,
                    target=row.target,
                    outcome=row.outcome,
                    details=row.details,
                )
                if recomputed != row.hash:
                    return AuditVerification(False, checked, row.id, "entry content was altered")
                expected_prev = row.hash
                checked += 1
                last_id = row.id
            session.expunge_all()
