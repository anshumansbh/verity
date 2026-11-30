"""M3 integration: usage persistence, budget, reporting, admin commands — real
PostgreSQL, Anthropic wire format via a mock transport (no network)."""

import io
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from tests.conftest import OWNER_EMAIL, OWNER_PASSWORD, TEST_KEK
from tests.llm import anthropic_fixtures as fx
from verity.config import LlmSettings
from verity.container import Container
from verity.llm import (
    BudgetExceededError,
    ChatRequest,
    CircuitBreakers,
    Message,
    ModelCatalog,
    ModelGateway,
    ModelRouter,
    UsageRecorder,
)
from verity.llm.providers.anthropic import AnthropicProvider
from verity.llm.usage import ModelUsageRow

pytestmark = pytest.mark.integration
REQ = ChatRequest(messages=(Message.user("hello"),))


async def _key() -> str:
    return "sk-ant-test"


def gateway_with(container: Container, recorder: fx.Recorder, **settings: object) -> ModelGateway:
    llm = LlmSettings(**settings)  # type: ignore[arg-type]
    catalog = ModelCatalog()
    return ModelGateway(
        provider=AnthropicProvider(_key, timeout_s=5, max_retries=0, http_client=recorder.client()),
        router=ModelRouter(
            llm.profiles,
            llm.default_profile,
            catalog,
            CircuitBreakers(llm.breaker_failures, llm.breaker_cooldown_s),
        ),
        catalog=catalog,
        usage=UsageRecorder(container.db),
        settings=llm,
    )


async def test_fallback_and_usage_are_persisted(container: Container) -> None:
    rec = fx.Recorder(
        fx.error_response(529, "overloaded_error"),
        fx.stream_response(
            fx.text_block(0, "hi"),
            start=fx.message_start(model="claude-sonnet-5-5", input_tokens=1000),
            end=fx.message_end(output_tokens=100),
        ),
    )
    gateway = gateway_with(container, rec)
    response = await gateway.chat(REQ, purpose="test.fallback")
    assert response.model == "claude-sonnet-5-5"
    assert [b["model"] for b in rec.bodies] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert response.cost_usd == Decimal("0.003000")  # 1000*$2 + 100*$10 per million

    async with container.db.sessions() as session:
        rows = await session.execute(select(ModelUsageRow).order_by(ModelUsageRow.created_at))
        failed, ok = rows.scalars().all()
    assert (failed.model, failed.outcome, failed.error_code) == (
        "claude-haiku-5-5",
        "error",
        "model_unavailable",
    )
    assert (ok.model, ok.outcome, ok.cost_usd, ok.request_id) == (
        "claude-sonnet-5-5",
        "success",
        Decimal("0.003000"),
        "req_test_1",
    )
    assert await gateway.spent_today() == Decimal("0.003000")


async def test_daily_budget_is_enforced(container: Container) -> None:
    rec = fx.Recorder(
        fx.stream_response(
            fx.text_block(0, "x"),
            start=fx.message_start(input_tokens=2_000_000),
            end=fx.message_end(output_tokens=0),
        ),
    )
    gateway = gateway_with(container, rec, daily_cost_limit_usd=Decimal("0.10"))
    await gateway.chat(REQ, purpose="test")  # $0.20 > limit, but allowed: spend was 0
    with pytest.raises(BudgetExceededError, match="Daily model budget"):
        await gateway.chat(REQ, purpose="test")
    assert len(rec.bodies) == 1  # second call never reached the provider


async def test_usage_summary_and_api(fresh_url: str, client: httpx.AsyncClient) -> None:
    container: Container = client.app_container  # type: ignore[attr-defined]
    rec = fx.Recorder(*(fx.stream_response(fx.text_block(0, "x")) for _ in range(3)))
    gateway = gateway_with(container, rec)
    for purpose in ("job.evaluate", "job.evaluate", "chat"):
        await gateway.chat(REQ, purpose=purpose)

    summary = await gateway.usage_summary(days=7)
    by_purpose = {line.purpose: line.calls for line in summary.lines}
    assert by_purpose == {"job.evaluate": 2, "chat": 1}

    login = await client.post(
        "/v1/auth/login",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "device_name": "cli",
            "device_kind": "cli",
        },
    )
    token = login.json()["token"]
    body = (
        await client.get("/v1/usage?days=7", headers={"Authorization": f"Bearer {token}"})
    ).json()
    assert body["daily_limit_usd"] == "1.00"
    assert sum(line["calls"] for line in body["lines"]) == 3
    assert (await client.get("/v1/usage")).status_code == 401

    catalog = (await client.get("/v1/models", headers={"Authorization": f"Bearer {token}"})).json()
    assert {m["id"] for m in catalog["models"]} >= {"claude-haiku-5-5", "claude-sonnet-5-5"}
    assert catalog["profiles"]["fast"][0] == "claude-haiku-5-5"
    assert catalog["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert not any(m["circuit_open"] for m in catalog["models"])


def test_admin_api_key_ping_and_usage(fresh_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from verity.admin.cli import main

    monkeypatch.setenv("VERITY_DATABASE__URL", fresh_url)
    monkeypatch.setenv("VERITY_VAULT__KEY", TEST_KEK)
    monkeypatch.setenv("VERITY_LLM__EMBEDDING__ENABLED", "false")
    # Nothing listens here, so the ping fails fast after loading the key from the vault.
    monkeypatch.setenv("VERITY_LLM__ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("VERITY_LLM__MAX_RETRIES", "0")

    def run(*argv: str, stdin: str = "") -> tuple[int, str]:
        out = io.StringIO()
        return main(list(argv), stdin=io.StringIO(stdin), out=out), out.getvalue()

    assert run("set-api-key", "anthropic", "--key-stdin", stdin="not-a-key\n")[0] == 1
    code, out = run("llm-ping")
    assert code == 1  # no key stored yet
    code, out = run("set-api-key", "anthropic", "--key-stdin", stdin="sk-ant-api03-test\n")
    assert code == 0 and "Stored" in out
    code, _ = run("llm-ping")
    assert code == 1  # key found; provider unreachable → model_unavailable
    code, out = run("usage", "--days", "1")
    assert code == 0 and "admin.ping" in out and "err=2" in out
    code, out = run("audit-verify")
    assert code == 0  # credential.stored + credential.accessed entries chain correctly
