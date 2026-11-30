"""M2 acceptance criteria 5-7 (vault, audit log, events)."""

import base64
import io

import psycopg
import pytest
from sqlalchemy import select, text

from tests.conftest import TEST_KEK, make_settings
from tests.integration.conftest import plain
from verity.audit.models import AuditEntryRow
from verity.container import Container
from verity.credentials import generate_key
from verity.credentials.crypto import DecryptionError
from verity.credentials.models import CredentialRow
from verity.events import DomainEvent
from verity.kernel import NotFoundError

pytestmark = pytest.mark.integration


# ------------------------------------------------------------------ vault
async def test_vault_round_trip_and_audit(container: Container) -> None:
    secret = b"ya29.super-secret-refresh-token"
    async with container.db.transaction() as session:
        await container.vault.store(
            session, owner_ref="connection:graph", kind="oauth_token", secret=secret
        )
    async with (
        container.db.transaction() as session,
        container.vault.use(session, owner_ref="connection:graph", kind="oauth_token") as value,
    ):
        assert value == secret
    async with container.db.sessions() as session:
        row = (await session.execute(select(CredentialRow))).scalar_one()
        assert secret not in row.ciphertext and secret not in row.wrapped_dek
        actions = (await session.execute(select(AuditEntryRow.action))).scalars().all()
    assert actions == ["credential.stored", "credential.accessed"]


async def test_vault_replace_delete_and_missing(container: Container) -> None:
    async with container.db.transaction() as session:
        first = await container.vault.store(session, owner_ref="o", kind="k", secret=b"v1")
        second = await container.vault.store(session, owner_ref="o", kind="k", secret=b"v2")
        assert first == second
        async with container.vault.use(session, owner_ref="o", kind="k") as value:
            assert value == b"v2"
        assert await container.vault.delete(session, owner_ref="o", kind="k")
        assert not await container.vault.delete(session, owner_ref="o", kind="k")
        with pytest.raises(NotFoundError):
            async with container.vault.use(session, owner_ref="o", kind="k"):
                pass


async def test_swapped_ciphertext_between_rows_fails(container: Container) -> None:
    async with container.db.transaction() as session:
        await container.vault.store(session, owner_ref="a", kind="k", secret=b"secret-a")
        await container.vault.store(session, owner_ref="b", kind="k", secret=b"secret-b")
    async with container.db.transaction() as session:
        a, b = (
            (await session.execute(select(CredentialRow).order_by(CredentialRow.owner_ref)))
            .scalars()
            .all()
        )
        b.ciphertext, b.nonce, b.wrapped_dek = a.ciphertext, a.nonce, a.wrapped_dek
    async with container.db.transaction() as session:
        with pytest.raises(DecryptionError):
            async with container.vault.use(session, owner_ref="b", kind="k"):
                pass


async def test_kek_rotation(fresh_url: str) -> None:
    old = Container.build(make_settings(fresh_url))
    async with old.db.transaction() as session:
        for i in range(3):
            await old.vault.store(session, owner_ref=f"o{i}", kind="k", secret=f"s{i}".encode())
    await old.aclose()

    new_key = generate_key()
    rotated = Container.build(
        make_settings(
            fresh_url,
            vault={"key": new_key, "key_id": "k2", "previous_keys": f"k1:{TEST_KEK}"},
        )
    )
    async with rotated.db.transaction() as session:
        assert await rotated.vault.rotate_kek(session) == 3
        assert await rotated.vault.count_by_key(session) == {"k2": 3}
    await rotated.aclose()

    only_new = Container.build(make_settings(fresh_url, vault={"key": new_key, "key_id": "k2"}))
    async with (
        only_new.db.transaction() as session,
        only_new.vault.use(session, owner_ref="o1", kind="k") as value,
    ):
        assert value == b"s1"
    await only_new.aclose()


# ------------------------------------------------------------------ audit
async def test_audit_is_append_only(container: Container) -> None:
    async with container.db.transaction() as session:
        await container.audit.record(session, actor="system", action="test.event")
    for statement in (
        "UPDATE audit_log SET actor = 'x'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with pytest.raises(Exception, match="append-only"):
            async with container.db.transaction() as session:
                await session.execute(text(statement))


async def test_audit_rolls_back_with_the_action(container: Container) -> None:
    with pytest.raises(RuntimeError):
        async with container.db.transaction() as session:
            await container.audit.record(session, actor="system", action="test.event")
            raise RuntimeError("action failed")
    async with container.db.sessions() as session:
        assert (await container.audit.verify(session)).entries_checked == 0


async def test_audit_chain_detects_tampering(container: Container, fresh_url: str) -> None:
    for i in range(5):
        async with container.db.transaction() as session:
            await container.audit.record(
                session, actor="system", action="test.event", details={"n": i}
            )
    async with container.db.sessions() as session:
        assert (await container.audit.verify(session)).ok

    # An attacker with superuser rights bypasses the trigger and edits row 3.
    with psycopg.connect(plain(fresh_url), autocommit=True) as conn:
        conn.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete")
        conn.execute("UPDATE audit_log SET details = '{\"n\": 99}' WHERE id = 3")
        conn.execute("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_update_delete")
    async with container.db.sessions() as session:
        result = await container.audit.verify(session)
    assert not result.ok
    assert result.first_bad_id == 3
    assert result.entries_checked == 2


async def test_concurrent_audit_writes_keep_a_valid_chain(container: Container) -> None:
    import asyncio

    async def write(i: int) -> None:
        async with container.db.transaction() as session:
            await container.audit.record(
                session, actor="system", action="test.concurrent", details={"i": i}
            )

    await asyncio.gather(*(write(i) for i in range(20)))
    async with container.db.sessions() as session:
        result = await container.audit.verify(session)
    assert result.ok and result.entries_checked == 20


# ------------------------------------------------------------------ events
class ThingHappened(DomainEvent):
    event_type = "test.thing_happened"
    value: int


async def test_outbox_delivers_committed_events_once(container: Container) -> None:
    inline: list[int] = []
    durable: list[int] = []

    async def on_inline(_session: object, event: ThingHappened) -> None:
        inline.append(event.value)

    async def on_durable(_session: object, event: ThingHappened) -> None:
        durable.append(event.value)

    container.events.subscribe(ThingHappened, on_inline)
    container.events.subscribe(ThingHappened, on_durable, durable=True)

    async with container.db.transaction() as session:
        await container.events.publish(session, ThingHappened(value=1))
    with pytest.raises(RuntimeError):
        async with container.db.transaction() as session:
            await container.events.publish(session, ThingHappened(value=2))
            raise RuntimeError("rolled back")

    assert inline == [1, 2]  # in-process handlers run inside the transaction
    assert await container.relay.drain_once() == 1
    assert await container.relay.drain_once() == 0
    assert durable == [1]  # the rolled-back event never reaches durable handlers


async def test_failing_durable_handler_is_retried_later(container: Container) -> None:
    calls: list[int] = []

    async def flaky(_session: object, event: ThingHappened) -> None:
        calls.append(event.value)
        if len(calls) == 1:
            raise ValueError("temporary failure")

    container.events.subscribe(ThingHappened, flaky, durable=True)
    async with container.db.transaction() as session:
        await container.events.publish(session, ThingHappened(value=7))
    assert await container.relay.drain_once() == 0
    assert await container.relay.drain_once() == 1
    assert calls == [7, 7]


# ------------------------------------------------------------------ admin CLI
def test_admin_cli_end_to_end(fresh_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from verity.admin.cli import main

    monkeypatch.setenv("VERITY_DATABASE__URL", fresh_url)
    monkeypatch.setenv("VERITY_VAULT__KEY", TEST_KEK)

    def run(*argv: str, stdin: str = "") -> tuple[int, str]:
        out = io.StringIO()
        code = main(list(argv), stdin=io.StringIO(stdin), out=out)
        return code, out.getvalue()

    code, out = run(
        "create-owner",
        "--email",
        "me@example.com",
        "--name",
        "Me",
        "--password-stdin",
        stdin="a very long password\n",
    )
    assert code == 0 and "Created owner me@example.com" in out
    code, _ = run(
        "create-owner",
        "--email",
        "x@example.com",
        "--name",
        "X",
        "--password-stdin",
        stdin="another long password\n",
    )
    assert code == 1
    assert run("devices") == (0, "No devices.\n")
    code, out = run("audit-verify")
    assert code == 0 and "intact (1 entries)" in out
    code, out = run("generate-kek")
    assert code == 0 and len(base64.urlsafe_b64decode(out.strip() + "=")) == 32
    code, out = run("rotate-kek")
    assert code == 0 and "Re-wrapped 0" in out
