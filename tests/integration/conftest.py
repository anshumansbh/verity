from collections.abc import AsyncIterator, Iterator

import httpx
import psycopg
import pytest
from alembic import command
from testcontainers.community.postgres import PostgresContainer

from tests.conftest import OWNER_EMAIL, OWNER_PASSWORD, make_settings
from verity.app.main import create_app
from verity.container import Container
from verity.db import alembic_config
from verity.kernel import new_id

PGVECTOR_IMAGE = "pgvector/pgvector:pg17"
TEMPLATE_DB = "verity_template"


def plain(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


def with_db(url: str, name: str) -> str:
    return url.rsplit("/", 1)[0] + "/" + name


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer(PGVECTOR_IMAGE, driver="psycopg") as container:
        yield container


@pytest.fixture(scope="session")
def database_url(postgres: PostgresContainer) -> str:
    url: str = postgres.get_connection_url()
    return url


@pytest.fixture(scope="session")
def template_url(database_url: str) -> str:
    """A database migrated to head, cloned for each test that needs a clean slate."""
    with psycopg.connect(plain(database_url), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEMPLATE_DB}")
        conn.execute(f"CREATE DATABASE {TEMPLATE_DB}")
    url = with_db(database_url, TEMPLATE_DB)
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture
def fresh_url(database_url: str, template_url: str) -> Iterator[str]:
    name = f"t_{new_id().hex}"
    with psycopg.connect(plain(database_url), autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name} TEMPLATE {TEMPLATE_DB}")
    yield with_db(database_url, name)
    with psycopg.connect(plain(database_url), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
async def container(fresh_url: str) -> AsyncIterator[Container]:
    c = Container.build(make_settings(fresh_url))
    yield c
    await c.aclose()


@pytest.fixture
async def owner_container(container: Container) -> Container:
    await container.identity.create_owner(
        email=OWNER_EMAIL, password=OWNER_PASSWORD, display_name="Owner"
    )
    return container


@pytest.fixture
async def client(fresh_url: str) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings(fresh_url))
    container: Container = app.state.container
    await container.identity.create_owner(
        email=OWNER_EMAIL, password=OWNER_PASSWORD, display_name="Owner"
    )
    transport = httpx.ASGITransport(app=app, client=("203.0.113.7", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        c.app_container = container  # type: ignore[attr-defined]
        yield c
    await container.aclose()
