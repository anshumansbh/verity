from fastapi import APIRouter

from verity.api.auth import CurrentPrincipal
from verity.identity import User

router = APIRouter(tags=["identity"])


@router.get("/me", response_model=User)
async def me(principal: CurrentPrincipal) -> User:
    return principal.user
