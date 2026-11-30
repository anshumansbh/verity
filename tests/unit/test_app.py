"""App behaviour that needs no running database."""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import make_settings
from verity.app.main import create_app
from verity.kernel import NotFoundError


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings())

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("database password is hunter2")

    @app.get("/missing")
    async def missing() -> None:
        raise NotFoundError("No such thing.")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await app.state.container.aclose()


async def test_live_is_ok_without_database(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "pass"}


async def test_ready_reports_failing_database(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "fail"
    assert body["checks"]["database"]["status"] == "fail"
    assert "not-a-real-password" not in response.text
    assert response.headers["cache-control"] == "no-store"


async def test_meta(client: httpx.AsyncClient) -> None:
    body = (await client.get("/v1/meta")).json()
    assert body["name"] == "verity"
    assert body["api_version"] == "v1"
    assert body["environment"] == "test"


async def test_unknown_route_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "not_found"
    assert body["request_id"] == response.headers["x-request-id"]


async def test_domain_error_maps_to_problem(client: httpx.AsyncClient) -> None:
    response = await client.get("/missing")
    assert response.status_code == 404
    assert response.json()["detail"] == "No such thing."


async def test_unhandled_error_hides_internals(client: httpx.AsyncClient) -> None:
    response = await client.get("/boom")
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert "hunter2" not in response.text


async def test_request_id_is_propagated_or_generated(client: httpx.AsyncClient) -> None:
    echoed = await client.get("/health/live", headers={"X-Request-ID": "abc-123"})
    assert echoed.headers["x-request-id"] == "abc-123"
    replaced = await client.get("/health/live", headers={"X-Request-ID": "bad id\n"})
    assert replaced.headers["x-request-id"] != "bad id\n"
    assert len(replaced.headers["x-request-id"]) == 32


async def test_ready_in_production_hides_failure_details() -> None:
    app = create_app(make_settings(environment="production"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health/ready")
    await app.state.container.aclose()
    assert response.status_code == 503
    assert response.json()["checks"] == {
        "database": {"status": "fail"},
        "migrations": {"status": "fail"},
    }


def test_docs_hidden_in_production() -> None:
    app: FastAPI = create_app(make_settings(environment="production"))
    assert app.docs_url is None
    assert app.openapi_url is None
