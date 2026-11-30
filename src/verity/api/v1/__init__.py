"""Version 1 of the public API."""

from fastapi import APIRouter

from verity.api.v1 import meta

router = APIRouter(prefix="/v1")
router.include_router(meta.router)

__all__ = ["router"]
