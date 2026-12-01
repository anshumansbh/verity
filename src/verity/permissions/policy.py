"""Policy engine (ADR-0010, security-model §5). Code decides; the model never does."""

import fnmatch
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from verity.permissions.models import PolicyRuleRow

INTERACTIVE_TRIGGERS = frozenset({"chat"})


class Effect(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


@dataclass(frozen=True)
class Decision:
    effect: Effect
    reason: str
    rule_id: UUID | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "effect": self.effect.value,
            "reason": self.reason,
            "rule_id": str(self.rule_id) if self.rule_id else None,
        }


@dataclass(frozen=True)
class Subject:
    """What is being authorized."""

    user_id: UUID
    tool_name: str
    risk: str
    trigger_kind: str
    tainted: bool

    @property
    def interactive(self) -> bool:
        return self.trigger_kind in INTERACTIVE_TRIGGERS


def default_decision(subject: Subject) -> Decision:
    """The table in security-model §5."""
    risk, mode = subject.risk, ("interactive" if subject.interactive else "unattended")
    if risk == "read":
        return Decision(Effect.ALLOW, "default: read")
    if risk == "write":
        if subject.interactive and not subject.tainted:
            return Decision(Effect.ALLOW, "default: write in an interactive run")
        why = "tainted run" if subject.interactive else "unattended run"
        return Decision(Effect.REQUIRE_APPROVAL, f"default: write in a {why}")
    if risk == "external_communication":
        return Decision(Effect.REQUIRE_APPROVAL, "default: external communication")
    if risk == "destructive":
        if subject.interactive:
            return Decision(Effect.REQUIRE_APPROVAL, "default: destructive")
        return Decision(Effect.DENY, f"default: destructive in an {mode} run")
    return Decision(Effect.DENY, f"default: {risk}")


def rule_matches(match: dict[str, Any], subject: Subject) -> bool:
    """Every key present must match: tool (glob), risk, trigger_kind, tainted."""
    if "tool" in match and not fnmatch.fnmatchcase(subject.tool_name, str(match["tool"])):
        return False
    if "risk" in match:
        risks = match["risk"] if isinstance(match["risk"], list) else [match["risk"]]
        if subject.risk not in risks:
            return False
    if "trigger_kind" in match and subject.trigger_kind != match["trigger_kind"]:
        return False
    return not ("tainted" in match and bool(match["tainted"]) != subject.tainted)


class PolicyEngine:
    async def evaluate(self, session: AsyncSession, subject: Subject) -> Decision:
        """User rules first (lowest priority number wins), then the defaults. Financial
        actions are denied regardless of rules until a dedicated design exists."""
        if subject.risk == "financial":
            return Decision(Effect.DENY, "financial actions are never automated")
        now = datetime.now(UTC)
        rules = (
            await session.execute(
                select(PolicyRuleRow)
                .where(
                    PolicyRuleRow.user_id == subject.user_id,
                    or_(PolicyRuleRow.expires_at.is_(None), PolicyRuleRow.expires_at > now),
                )
                .order_by(PolicyRuleRow.priority, PolicyRuleRow.created_at)
            )
        ).scalars()
        for rule in rules:
            if rule_matches(rule.match, subject):
                return Decision(
                    Effect(rule.effect), f"rule: {rule.description or rule.source}", rule.id
                )
        return default_decision(subject)
