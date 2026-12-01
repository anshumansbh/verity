"""Version 1 of the public API. Everything except login requires a device token."""

from fastapi import APIRouter, Depends

from verity.api.auth import current_principal
from verity.api.v1 import (
    auth,
    conversations,
    devices,
    me,
    meta,
    models,
    permissions,
    runs,
    usage,
)

PUBLIC_PATHS = frozenset({"/v1/auth/login"})

router = APIRouter(prefix="/v1")
router.include_router(auth.public_router)

_protected = APIRouter(dependencies=[Depends(current_principal)])
_protected.include_router(auth.router)
_protected.include_router(me.router)
_protected.include_router(devices.router)
_protected.include_router(meta.router)
_protected.include_router(usage.router)
_protected.include_router(models.router)
_protected.include_router(conversations.router)
_protected.include_router(runs.router)
_protected.include_router(permissions.router)
router.include_router(_protected)

__all__ = ["PUBLIC_PATHS", "router"]
