"""Tools, approvals and policy rules (ADR-0010)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from verity.api.auth import CurrentPrincipal
from verity.api.deps import ContainerDep
from verity.permissions import Approval, Effect, PolicyRule, RuleMatch

router = APIRouter(tags=["permissions"])


class ToolView(BaseModel):
    name: str
    version: str
    description: str
    risk: str
    idempotent: bool
    untrusted_output: bool
    input_schema: dict[str, object]


class ToolList(BaseModel):
    items: list[ToolView]


@router.get("/tools", response_model=ToolList)
async def list_tools(container: ContainerDep) -> ToolList:
    return ToolList(
        items=[
            ToolView(
                name=t.name,
                version=t.version,
                description=t.description,
                risk=t.risk.value,
                idempotent=t.idempotent,
                untrusted_output=t.untrusted_output,
                input_schema=t.input_schema(),
            )
            for t in container.tools.registry.all()
        ]
    )


class ApprovalList(BaseModel):
    items: list[Approval]


@router.get("/approvals", response_model=ApprovalList)
async def list_approvals(
    principal: CurrentPrincipal,
    container: ContainerDep,
    status_: Annotated[
        Literal["pending", "approved", "denied", "expired", "cancelled", "all"],
        Query(alias="status"),
    ] = "pending",
) -> ApprovalList:
    return ApprovalList(
        items=await container.permissions.list_approvals(
            principal.user.id, status=None if status_ == "all" else status_
        )
    )


class Decision(BaseModel):
    approve: bool
    remember: bool = Field(
        default=False,
        description="Also allow this tool in untainted chat runs for the grant period",
    )


@router.post("/approvals/{approval_id}/decision", response_model=Approval)
async def decide(
    approval_id: UUID, body: Decision, principal: CurrentPrincipal, container: ContainerDep
) -> Approval:
    """Approve or deny; the run resumes either way (a denial reaches the model)."""
    return await container.permissions.decide(
        principal.user.id, approval_id, approve=body.approve, remember=body.remember
    )


class RuleCreate(BaseModel):
    match: RuleMatch
    effect: Effect
    priority: int = Field(default=100, ge=0, le=10_000)
    description: str | None = Field(default=None, max_length=500)
    expires_at: datetime | None = None


class RuleList(BaseModel):
    items: list[PolicyRule]


@router.get("/policy/rules", response_model=RuleList)
async def list_rules(principal: CurrentPrincipal, container: ContainerDep) -> RuleList:
    return RuleList(items=await container.permissions.list_rules(principal.user.id))


@router.post("/policy/rules", response_model=PolicyRule, status_code=status.HTTP_201_CREATED)
async def add_rule(
    body: RuleCreate, principal: CurrentPrincipal, container: ContainerDep
) -> PolicyRule:
    return await container.permissions.add_rule(
        principal.user.id,
        match=body.match,
        effect=body.effect,
        priority=body.priority,
        description=body.description,
        expires_at=body.expires_at,
    )


@router.delete("/policy/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    rule_id: UUID, principal: CurrentPrincipal, container: ContainerDep
) -> Response:
    await container.permissions.delete_rule(principal.user.id, rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
