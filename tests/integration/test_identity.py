"""M2 acceptance criteria 1-4 (identity and device sessions)."""

import httpx
import pytest

from tests.conftest import OWNER_EMAIL, OWNER_PASSWORD
from verity.container import Container
from verity.kernel import ConflictError, ValidationFailedError

pytestmark = pytest.mark.integration

LOGIN = {
    "email": OWNER_EMAIL,
    "password": OWNER_PASSWORD,
    "device_name": "Pixel 9",
    "device_kind": "android",
}


async def _login(client: httpx.AsyncClient, **overrides: str) -> httpx.Response:
    return await client.post("/v1/auth/login", json={**LOGIN, **overrides})


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_only_one_owner_can_exist(owner_container: Container) -> None:
    with pytest.raises(ConflictError):
        await owner_container.identity.create_owner(
            email="second@example.com", password="another long password", display_name="X"
        )


async def test_password_policy(container: Container) -> None:
    with pytest.raises(ValidationFailedError):
        await container.identity.create_owner(
            email=OWNER_EMAIL, password="short", display_name="Owner"
        )


async def test_login_returns_token_that_authenticates(client: httpx.AsyncClient) -> None:
    response = await _login(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token"].startswith("vrt_")
    assert body["device"]["kind"] == "android"
    me = await client.get("/v1/me", headers=_auth(body["token"]))
    assert me.status_code == 200
    assert me.json()["email"] == OWNER_EMAIL
    meta = await client.get("/v1/meta", headers=_auth(body["token"]))
    assert meta.status_code == 200


async def test_email_is_case_insensitive(client: httpx.AsyncClient) -> None:
    assert (await _login(client, email=OWNER_EMAIL.upper())).status_code == 201


async def test_wrong_password_and_unknown_email_look_identical(
    client: httpx.AsyncClient,
) -> None:
    wrong = await _login(client, password="wrong password!!")
    unknown = await _login(client, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_revoked_token_is_rejected(client: httpx.AsyncClient) -> None:
    phone = (await _login(client)).json()
    laptop = (await _login(client, device_name="laptop", device_kind="cli")).json()
    revoke = await client.delete(
        f"/v1/devices/{phone['device']['id']}", headers=_auth(laptop["token"])
    )
    assert revoke.status_code == 204
    assert (await client.get("/v1/me", headers=_auth(phone["token"]))).status_code == 401
    assert (await client.get("/v1/me", headers=_auth(laptop["token"]))).status_code == 200


async def test_logout_revokes_only_the_calling_device(client: httpx.AsyncClient) -> None:
    a = (await _login(client)).json()
    b = (await _login(client, device_name="cli", device_kind="cli")).json()
    assert (await client.post("/v1/auth/logout", headers=_auth(a["token"]))).status_code == 204
    assert (await client.get("/v1/me", headers=_auth(a["token"]))).status_code == 401
    assert (await client.get("/v1/me", headers=_auth(b["token"]))).status_code == 200


async def test_device_list_marks_current_and_records_ip(client: httpx.AsyncClient) -> None:
    token = (await _login(client)).json()["token"]
    await _login(client, device_name="cli", device_kind="cli")
    items = (await client.get("/v1/devices", headers=_auth(token))).json()["items"]
    assert len(items) == 2
    assert sum(item["current"] for item in items) == 1
    assert {item["last_ip"] for item in items} == {"203.0.113.7"}
    assert all("token_hash" not in item for item in items)


async def test_password_change_keeps_devices_signed_in(client: httpx.AsyncClient) -> None:
    token = (await _login(client)).json()["token"]
    container: Container = client.app_container  # type: ignore[attr-defined]
    revoked = await container.identity.set_password(
        email=OWNER_EMAIL, password="a brand new long password"
    )
    assert revoked == 0
    assert (await client.get("/v1/me", headers=_auth(token))).status_code == 200
    assert (await _login(client)).status_code == 401  # old password no longer works
    assert (await _login(client, password="a brand new long password")).status_code == 201


async def test_password_change_can_revoke_devices(client: httpx.AsyncClient) -> None:
    token = (await _login(client)).json()["token"]
    container: Container = client.app_container  # type: ignore[attr-defined]
    assert (
        await container.identity.set_password(
            email=OWNER_EMAIL, password="a brand new long password", revoke_devices=True
        )
        == 1
    )
    assert (await client.get("/v1/me", headers=_auth(token))).status_code == 401


async def test_brute_force_is_throttled_but_devices_keep_working(
    client: httpx.AsyncClient,
) -> None:
    token = (await _login(client)).json()["token"]
    for _ in range(5):
        assert (await _login(client, password="wrong password!!")).status_code == 401
    # 6th failure arms a delay; next attempt (even with the right password) is throttled
    assert (await _login(client, password="wrong password!!")).status_code in (401, 429)
    throttled = await _login(client)
    assert throttled.status_code == 429
    assert int(throttled.headers["retry-after"]) >= 1
    # The signed-in phone is unaffected (ADR-0021)
    assert (await client.get("/v1/me", headers=_auth(token))).status_code == 200


async def test_login_audit_trail(client: httpx.AsyncClient) -> None:
    await _login(client, password="wrong password!!")
    token = (await _login(client)).json()["token"]
    await client.post("/v1/auth/logout", headers=_auth(token))
    container: Container = client.app_container  # type: ignore[attr-defined]
    from sqlalchemy import select

    from verity.audit.models import AuditEntryRow

    async with container.db.sessions() as session:
        actions = (
            (await session.execute(select(AuditEntryRow.action).order_by(AuditEntryRow.id)))
            .scalars()
            .all()
        )
    assert actions == ["user.created", "auth.failed", "auth.login", "device.revoked"]
    dump = str(actions)
    assert OWNER_PASSWORD not in dump
