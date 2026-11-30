"""Service metadata."""

from fastapi import APIRouter
from pydantic import BaseModel

from verity import __version__
from verity.api.deps import ContainerDep

router = APIRouter(tags=["meta"])


class MetaResponse(BaseModel):
    name: str
    version: str
    api_version: str
    environment: str


@router.get("/meta", response_model=MetaResponse)
async def meta(container: ContainerDep) -> MetaResponse:
    return MetaResponse(
        name="verity",
        version=__version__,
        api_version="v1",
        environment=container.settings.environment.value,
    )
