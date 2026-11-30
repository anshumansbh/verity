"""Model usage and cost reporting."""

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from verity.api.deps import ContainerDep

router = APIRouter(tags=["usage"])


class UsageLineView(BaseModel):
    day: date
    model: str
    purpose: str
    calls: int
    errors: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


class UsageView(BaseModel):
    since: date
    total_cost_usd: Decimal
    today_cost_usd: Decimal
    daily_limit_usd: Decimal
    lines: list[UsageLineView]


@router.get("/usage", response_model=UsageView)
async def usage(container: ContainerDep, days: int = Query(default=30, ge=1, le=400)) -> UsageView:
    """Model spend per UTC day, model and purpose. Costs are estimates from list prices."""
    summary = await container.llm.usage_summary(days=days)
    return UsageView.model_validate(summary, from_attributes=True)
