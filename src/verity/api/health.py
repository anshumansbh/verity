"""Liveness and readiness probes (unauthenticated, no secrets in responses)."""

import asyncio
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from verity.api.deps import ContainerDep
from verity.config import Environment
from verity.db import check_database, check_migrations

router = APIRouter(prefix="/health", tags=["health"])
_NO_STORE = {"Cache-Control": "no-store"}


class LiveResponse(BaseModel):
    status: Literal["pass"]


@router.get("/live", response_model=LiveResponse)
async def live() -> JSONResponse:
    """The process is running. Checks no dependencies."""
    return JSONResponse({"status": "pass"}, headers=_NO_STORE)


@router.get("/ready", responses={503: {"description": "A dependency check failed"}})
async def ready(container: ContainerDep) -> JSONResponse:
    """Dependencies are reachable and the schema is at the expected migration head."""
    timeout = container.settings.server.readiness_timeout_s
    database, migrations = await asyncio.gather(
        check_database(container.db, timeout), check_migrations(container.db, timeout)
    )
    checks = {"database": database, "migrations": migrations}
    ok = all(result.status == "pass" for result in checks.values())
    # Production readiness is reachable through the public proxy: report status only,
    # never driver messages or schema versions (they reveal internal topology).
    verbose = container.settings.environment != Environment.PRODUCTION
    body = {
        "status": "pass" if ok else "fail",
        "checks": {
            name: (
                {k: v for k, v in asdict(result).items() if v not in (None, {})}
                if verbose
                else {"status": result.status}
            )
            for name, result in checks.items()
        },
    }
    return JSONResponse(body, status_code=200 if ok else 503, headers=_NO_STORE)
