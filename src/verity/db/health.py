"""Readiness checks for the database and schema version."""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from verity.db.engine import Database
from verity.db.migrations_api import script_heads


@dataclass(frozen=True)
class CheckResult:
    status: Literal["pass", "fail"]
    latency_ms: int | None = None
    detail: str | None = None
    data: dict[str, object] = field(default_factory=dict)


def _describe(exc: BaseException) -> str:
    # Driver messages can include host names but never the password; keep the first line.
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:200]


async def check_database(db: Database, timeout_s: float) -> CheckResult:
    start = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_s), db.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except TimeoutError:
        return CheckResult(status="fail", detail=f"timed out after {timeout_s:g}s")
    except (SQLAlchemyError, OSError) as exc:
        return CheckResult(status="fail", detail=_describe(exc))
    return CheckResult(status="pass", latency_ms=round((time.perf_counter() - start) * 1000))


async def check_migrations(db: Database, timeout_s: float) -> CheckResult:
    expected = script_heads()
    try:
        async with asyncio.timeout(timeout_s), db.engine.connect() as conn:
            has_table = (
                await conn.execute(text("SELECT to_regclass('public.alembic_version')"))
            ).scalar_one()
            current: frozenset[str] = frozenset()
            if has_table is not None:
                rows = await conn.execute(text("SELECT version_num FROM alembic_version"))
                current = frozenset(rows.scalars().all())
    except TimeoutError:
        return CheckResult(status="fail", detail=f"timed out after {timeout_s:g}s")
    except (SQLAlchemyError, OSError) as exc:
        return CheckResult(status="fail", detail=_describe(exc))

    data: dict[str, object] = {"current": sorted(current), "expected": sorted(expected)}
    if current == expected:
        return CheckResult(status="pass", data=data)
    detail = (
        "database has no migrations applied"
        if not current
        else f"database at {', '.join(sorted(current))}, code expects {', '.join(sorted(expected))}"
    )
    return CheckResult(status="fail", detail=detail, data=data)
