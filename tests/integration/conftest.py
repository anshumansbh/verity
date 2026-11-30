from collections.abc import Iterator

import pytest
from testcontainers.community.postgres import PostgresContainer

PGVECTOR_IMAGE = "pgvector/pgvector:pg17"


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    container = PostgresContainer(PGVECTOR_IMAGE, driver="psycopg")
    with container:
        yield container


@pytest.fixture(scope="session")
def database_url(postgres: PostgresContainer) -> str:
    url: str = postgres.get_connection_url()
    return url
