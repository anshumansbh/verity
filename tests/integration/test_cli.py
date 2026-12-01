"""The `verity` CLI against a real server process (uvicorn in a thread, real PostgreSQL,
scripted model). Covers the M4 exit criterion except the real model and the VPS."""

import asyncio
import io
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from tests.conftest import OWNER_EMAIL, OWNER_PASSWORD, make_settings
from tests.integration.chat_support import (
    ScriptedProvider,
    Turn,
    with_scripted_llm,
    worker_settings,
)
from verity.app.main import create_app
from verity.container import Container
from verity_cli.app import main

pytestmark = pytest.mark.integration


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def server(fresh_url: str, tmp_path: Path) -> Iterator[tuple[str, ScriptedProvider]]:
    async def owner() -> None:
        c = Container.build(make_settings(fresh_url))
        await c.identity.create_owner(
            email=OWNER_EMAIL, password=OWNER_PASSWORD, display_name="Owner"
        )
        await c.aclose()

    asyncio.run(owner())
    provider = ScriptedProvider()
    provider.delay = 0.01
    app = create_app(
        container=with_scripted_llm(Container.build(worker_settings(fresh_url, tmp_path)), provider)
    )
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    uv_server = uvicorn.Server(config)
    thread = threading.Thread(target=uv_server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{url}/health/live").status_code == 200:
                break
        except httpx.TransportError:
            time.sleep(0.05)
    yield url, provider
    uv_server.should_exit = True
    thread.join(timeout=10)


def test_cli_login_chat_history_logout(
    server: tuple[str, ScriptedProvider], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_url, provider = server
    config = tmp_path / "client.json"
    monkeypatch.setenv("VERITY_CLIENT_CONFIG", str(config))

    def run(*argv: str, stdin: str = "") -> tuple[int, str]:
        out = io.StringIO()
        return main(list(argv), out=out, stdin=io.StringIO(stdin)), out.getvalue()

    code, out = run(
        "login",
        "--server",
        server_url,
        "--email",
        OWNER_EMAIL,
        "--password-stdin",
        stdin=OWNER_PASSWORD + "\n",
    )
    assert code == 0 and "stays signed in" in out
    assert config.stat().st_mode & 0o777 == 0o600
    assert "vrt_" in config.read_text()

    code, out = run("whoami")
    assert code == 0 and OWNER_EMAIL in out

    code, out = run("chat", "What is Verity?")
    assert code == 0
    assert "verity> Hello, world" in out and "claude-haiku-5-5" in out

    code, out = run("chat", "--last", "And again?")
    assert code == 0
    code, out = run("conversations")
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert len(lines) == 1 and "What is Verity?" in lines[0]
    conversation_id = lines[0].split()[0]
    code, out = run("show", conversation_id)
    assert out.count("you> ") == 2 and out.count("verity> Hello, world") == 2

    # Interactive mode: two turns then EOF.
    code, out = run("chat", stdin="one\n/new\ntwo\n")
    assert code == 0 and out.count("Hello, world") == 2 and "(new conversation)" in out

    code, out = run("usage")
    assert code == 0 and "chat" in out

    code, out = run("logout")
    assert code == 0 and '"token": null' in config.read_text()
    code, _ = run("whoami")
    assert code == 1

    # Tools and an approval prompt answered inline (a tainted run escalates the write).
    provider.turns = [
        Turn(chunks=[], tool_calls=[("test_untrusted_text", {"text": "page"})]),
        Turn(chunks=[], tool_calls=[("test_record_side_effect", {"note": "cli"})]),
        Turn(chunks=["Saved it."]),
    ]
    run(
        "login",
        "--server",
        server_url,
        "--email",
        OWNER_EMAIL,
        "--password-stdin",
        stdin=OWNER_PASSWORD + "\n",
    )
    code, out = run("chat", "save a note", stdin="y\n")
    assert code == 0, out
    assert "Approval needed (write" in out and "Record the note 'cli'" in out
    assert "Saved it." in out
    assert (tmp_path / "effects.log").read_text().endswith("\tcli\n")

    # Left pending, then decided with `verity approvals`.
    provider.turns = [
        Turn(chunks=[], tool_calls=[("test_untrusted_text", {"text": "page"})]),
        Turn(chunks=[], tool_calls=[("test_record_side_effect", {"note": "later"})]),
        Turn(chunks=["Not saved."]),
    ]
    code, out = run("chat", "--last", "again", stdin="")
    assert code == 0 and "left pending" in out
    code, out = run("approvals")
    approval_id = out.split()[0]
    code, out = run("approvals", "deny", approval_id)
    assert code == 0 and out.startswith("denied:")
