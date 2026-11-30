"""Migrations and readiness against a real PostgreSQL + pgvector (Docker)."""

from collections.abc import AsyncIterator

import httpx
import psycopg
import pytest
from alembic import command

from tests.conftest import make_settings
from tests.integration.conftest import plain as _plain
from verity.app.main import create_app
from verity.db import alembic_config, script_heads

pytestmark = pytest.mark.integration


def _extensions(url: str) -> set[str]:
    with psycopg.connect(_plain(url)) as conn:
        return {row[0] for row in conn.execute("SELECT extname FROM pg_extension")}


def test_migrations_upgrade_and_downgrade_cleanly(database_url: str) -> None:
    cfg = alembic_config(database_url)
    command.upgrade(cfg, "head")
    assert {"vector", "pg_trgm", "citext"} <= _extensions(database_url)
    command.downgrade(cfg, "base")
    assert not {"vector", "pg_trgm", "citext"} & _extensions(database_url)
    command.upgrade(cfg, "head")  # leave at head for the readiness tests


@pytest.fixture
def migrated_url(database_url: str) -> str:
    # Sync fixture: Alembic's async env calls asyncio.run(), which needs no running loop.
    command.upgrade(alembic_config(database_url), "head")
    return database_url


@pytest.fixture
async def migrated_client(migrated_url: str) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings(migrated_url))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client
    await app.state.container.aclose()


async def test_ready_when_database_at_head(migrated_client: httpx.AsyncClient) -> None:
    response = await migrated_client.get("/health/ready")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "pass"
    assert body["checks"]["migrations"]["data"]["current"] == sorted(script_heads())
    assert body["checks"]["database"]["latency_ms"] >= 0


async def test_not_ready_when_migrations_missing(database_url: str) -> None:
    with psycopg.connect(_plain(database_url), autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS verity_unmigrated")
        conn.execute("CREATE DATABASE verity_unmigrated")
    empty_url = database_url.rsplit("/", 1)[0] + "/verity_unmigrated"
    app = create_app(make_settings(empty_url))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/health/ready")
    await app.state.container.aclose()
    assert response.status_code == 503
    checks = response.json()["checks"]
    assert checks["database"]["status"] == "pass"
    assert checks["migrations"]["status"] == "fail"
    assert checks["migrations"]["detail"] == "database has no migrations applied"


async def test_unit_of_work_commits_and_rolls_back(database_url: str) -> None:
    from sqlalchemy import text

    from verity.db import create_database

    db = create_database(make_settings(database_url).database)
    try:
        async with db.transaction() as session:
            await session.execute(text("CREATE TABLE IF NOT EXISTS uow_probe (v int)"))
            await session.execute(text("TRUNCATE uow_probe"))
        with pytest.raises(RuntimeError):
            async with db.transaction() as session:
                await session.execute(text("INSERT INTO uow_probe VALUES (1)"))
                raise RuntimeError("abort")
        async with db.transaction() as session:
            await session.execute(text("INSERT INTO uow_probe VALUES (2)"))
        async with db.sessions() as session:
            values = (await session.execute(text("SELECT v FROM uow_probe"))).scalars().all()
        assert values == [2]
    finally:
        async with db.transaction() as session:
            await session.execute(text("DROP TABLE IF EXISTS uow_probe"))
        await db.dispose()


def test_orm_models_match_migrated_schema(template_url: str) -> None:
    """Drift guard: hand-written migrations and ORM models must describe the same schema."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    import verity.audit.models
    import verity.conversations.models
    import verity.credentials.models
    import verity.events.models
    import verity.execution.models
    import verity.identity.models
    import verity.llm.usage  # noqa: F401 - registers tables on Base.metadata
    from verity.db import Base

    engine = create_engine(template_url)
    try:
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    finally:
        engine.dispose()
    assert diff == [], diff
