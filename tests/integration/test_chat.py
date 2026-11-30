"""M4: conversations, chat turns streamed over SSE, cancel, resume, failure, recovery."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import httpx
import pytest

from tests.conftest import OWNER_EMAIL, OWNER_PASSWORD, make_settings
from tests.integration.chat_support import ScriptedProvider, parse_sse_body, with_scripted_llm
from verity.app.main import create_app
from verity.container import Container
from verity.llm import ModelConfigurationError, TextPart

pytestmark = pytest.mark.integration


class Api:
    def __init__(
        self, client: httpx.AsyncClient, provider: ScriptedProvider, container: Container
    ) -> None:
        self.client, self.provider, self.container = client, provider, container

    async def call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return await self.client.request(method, path, **kwargs)

    async def new_conversation(self) -> str:
        r = await self.call("POST", "/v1/conversations", json={"channel": "cli"})
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    async def send(self, conversation_id: str, text: str, **options: Any) -> dict[str, Any]:
        r = await self.call(
            "POST",
            f"/v1/conversations/{conversation_id}/messages",
            json={"parts": [{"type": "text", "text": text}], "options": options},
        )
        assert r.status_code == 202, r.text
        body: dict[str, Any] = r.json()
        return body

    async def events(self, run_id: str, after: int | None = None) -> list[tuple[int, str, dict]]:
        headers = {"Last-Event-ID": str(after)} if after is not None else {}
        r = await self.call("GET", f"/v1/runs/{run_id}/events", headers=headers)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        return parse_sse_body(r.text)

    async def messages(self, conversation_id: str) -> list[dict[str, Any]]:
        r = await self.call("GET", f"/v1/conversations/{conversation_id}/messages")
        items: list[dict[str, Any]] = r.json()["items"]
        return items


@pytest.fixture
async def api(fresh_url: str) -> AsyncIterator[Api]:
    provider = ScriptedProvider()
    container = with_scripted_llm(Container.build(make_settings(fresh_url)), provider)
    await container.identity.create_owner(
        email=OWNER_EMAIL, password=OWNER_PASSWORD, display_name="Owner", timezone="Asia/Kolkata"
    )
    app = create_app(container=container)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/v1/auth/login",
            json={
                "email": OWNER_EMAIL,
                "password": OWNER_PASSWORD,
                "device_name": "test",
                "device_kind": "cli",
            },
        )
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        yield Api(client, provider, container)
    await container.aclose()


async def test_chat_turn_streams_and_persists(api: Api) -> None:
    conversation_id = await api.new_conversation()
    sent = await api.send(conversation_id, "Hi there, who are you?")
    assert sent["run"]["status"] == "queued"
    assert sent["run"]["events_url"] == f"/v1/runs/{sent['run']['id']}/events"

    events = await api.events(sent["run"]["id"])
    types = [t for _, t, _ in events]
    assert types[0] == "run.started" and types[-1] == "run.completed"
    assert "message.completed" in types
    text = "".join(d["text"] for _, t, d in events if t == "message.delta")
    assert text == "Hello, world"
    ids = [i for i, _, _ in events]
    assert ids == sorted(ids)
    usage = events[-1][2]["usage"]
    assert usage["model"] == "claude-haiku-5-5" and usage["output_tokens"] == 8

    messages = await api.messages(conversation_id)
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["parts"] == [{"type": "text", "text": "Hello, world"}]  # no thinking
    assert messages[1]["stop_reason"] == "end_turn"
    conversation = (await api.call("GET", f"/v1/conversations/{conversation_id}")).json()
    assert conversation["title"] == "Hi there, who are you?"

    run = (await api.call("GET", f"/v1/runs/{sent['run']['id']}")).json()
    assert run["status"] == "completed" and run["finished_at"]

    # System prompt: agent + owner + date in the owner's time zone; no untrusted content.
    request = api.provider.requests[0]
    assert "Verity" in request.system[0].text and "Owner" in request.system[0].text
    assert "Asia/Kolkata" in request.system[0].text


async def test_second_turn_sends_text_history_only(api: Api) -> None:
    conversation_id = await api.new_conversation()
    first = await api.send(conversation_id, "first question")
    await api.events(first["run"]["id"])
    second = await api.send(conversation_id, "follow-up")
    await api.events(second["run"]["id"])
    request = api.provider.requests[1]
    assert [m.role for m in request.messages] == ["user", "assistant", "user"]
    assert all(isinstance(p, TextPart) for m in request.messages for p in m.parts)
    assert request.messages[-1].text == "follow-up"
    assert request.cache is True


async def test_resume_after_last_event_id(api: Api) -> None:
    conversation_id = await api.new_conversation()
    sent = await api.send(conversation_id, "hello")
    events = await api.events(sent["run"]["id"])
    resumed = await api.events(sent["run"]["id"], after=events[1][0])
    assert resumed == events[2:]


async def test_cancel_keeps_partial_answer(api: Api) -> None:
    api.provider.chunks = ["Partial ", "answer"]
    api.provider.hang_after_chunks = True
    conversation_id = await api.new_conversation()
    sent = await api.send(conversation_id, "long question")
    run_id = sent["run"]["id"]
    await asyncio.wait_for(api.provider.started.wait(), 5)
    for _ in range(100):  # wait until the deltas were flushed into events
        rows = await api.container.runs.events_after(UUID(run_id), 0)
        if any(e.type == "message.delta" for e in rows):
            break
        await asyncio.sleep(0.02)

    r = await api.call("POST", f"/v1/runs/{run_id}/cancel")
    assert r.status_code == 202 and r.json()["cancel_requested"] is True
    events = await api.events(run_id)
    assert events[-1][1] == "run.cancelled"
    messages = await api.messages(conversation_id)
    assert messages[-1]["parts"][0]["text"] == "Partial answer"
    assert messages[-1]["stop_reason"] == "cancelled"
    run = (await api.call("GET", f"/v1/runs/{run_id}")).json()
    assert run["status"] == "cancelled"
    # Cancelling a finished run is a no-op.
    assert (await api.call("POST", f"/v1/runs/{run_id}/cancel")).json()["status"] == "cancelled"


async def test_model_failure_fails_the_run(api: Api) -> None:
    api.provider.error = ModelConfigurationError("No Anthropic API key stored.")
    conversation_id = await api.new_conversation()
    sent = await api.send(conversation_id, "hello")
    events = await api.events(sent["run"]["id"])
    assert events[-1][1] == "run.failed"
    assert events[-1][2]["error"] == {
        "code": "model_misconfigured",
        "detail": "No Anthropic API key stored.",
    }
    assert [m["role"] for m in await api.messages(conversation_id)] == ["user"]


async def test_budget_exhaustion_fails_the_run(api: Api, fresh_url: str) -> None:
    from decimal import Decimal

    from verity.llm import Usage

    await api.container.llm._usage.record(
        purpose="chat",
        provider="anthropic",
        model="claude-haiku-5-5",
        usage=Usage(),
        cost_usd=Decimal("5"),
        latency_ms=1,
        outcome="success",
    )
    conversation_id = await api.new_conversation()
    sent = await api.send(conversation_id, "hello")
    events = await api.events(sent["run"]["id"])
    assert events[-1][2]["error"]["code"] == "budget_exceeded"


async def test_validation_and_access(api: Api) -> None:
    conversation_id = await api.new_conversation()
    r = await api.call(
        "POST",
        f"/v1/conversations/{conversation_id}/messages",
        json={"parts": [{"type": "text", "text": "x"}], "options": {"model_profile": "nope"}},
    )
    assert r.status_code == 422
    missing = "01900000-0000-7000-8000-000000000000"
    assert (await api.call("GET", f"/v1/conversations/{missing}")).status_code == 404
    assert (await api.call("GET", f"/v1/runs/{missing}/events")).status_code == 404

    archived = await api.call(
        "PATCH", f"/v1/conversations/{conversation_id}", json={"archived": True}
    )
    assert archived.json()["status"] == "archived"
    r = await api.call(
        "POST",
        f"/v1/conversations/{conversation_id}/messages",
        json={"parts": [{"type": "text", "text": "x"}]},
    )
    assert r.status_code == 422
    listed = (await api.call("GET", "/v1/conversations")).json()["items"]
    assert conversation_id not in [c["id"] for c in listed]
    assert (await api.call("DELETE", f"/v1/conversations/{conversation_id}")).status_code == 204
    assert (await api.call("GET", f"/v1/conversations/{conversation_id}")).status_code == 404


async def test_interrupted_runs_are_failed_on_startup(api: Api) -> None:
    conversation_id = await api.new_conversation()
    owner = await api.container.identity.owner()
    assert owner is not None
    async with api.container.db.transaction() as session:  # a run a crashed process left
        row = api.container.runs.create(
            session, user_id=owner.id, trigger_kind="chat", conversation_id=UUID(conversation_id)
        )
        row.status = "running"
    assert await api.container.runs.recover_interrupted() == 1
    events = await api.events(str(row.id))
    assert events[-1][1] == "run.failed"
    assert events[-1][2]["error"]["code"] == "interrupted"
