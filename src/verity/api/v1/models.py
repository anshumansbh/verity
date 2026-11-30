"""Model catalog, routing profiles and availability (read-only; configured on the server)."""

from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel

from verity.api.deps import ContainerDep

router = APIRouter(tags=["models"])


class ModelView(BaseModel):
    id: str
    provider: str
    context_window: int
    max_output_tokens: int
    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal
    cache_read_usd_per_mtok: Decimal
    circuit_open: bool


class ModelsView(BaseModel):
    models: list[ModelView]
    profiles: dict[str, list[str]]
    default_profile: str
    embedding_model: str | None
    daily_limit_usd: Decimal


@router.get("/models", response_model=ModelsView)
async def models(container: ContainerDep) -> ModelsView:
    llm = container.llm
    return ModelsView(
        models=[
            ModelView(
                id=info.id,
                provider=info.provider,
                context_window=info.context_window,
                max_output_tokens=info.max_output_tokens,
                input_usd_per_mtok=info.price.input,
                output_usd_per_mtok=info.price.output,
                cache_read_usd_per_mtok=info.price.cache_read,
                circuit_open=circuit_open,
            )
            for info, circuit_open in llm.models()
        ],
        profiles={name: list(ids) for name, ids in llm.profiles().items()},
        default_profile=container.settings.llm.default_profile,
        embedding_model=llm.embedding_model,
        daily_limit_usd=container.settings.llm.daily_cost_limit_usd,
    )
