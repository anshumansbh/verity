from datetime import UTC, datetime

import pytest

from tests.conftest import make_settings
from verity.kernel import ConfigurationError
from verity.llm import Message, ProviderPart, TextPart
from verity.orchestration.context import estimate_tokens, select_history, system_prompt
from verity_cli.client import parse_sse


def _assistant_with_thinking(text: str) -> Message:
    return Message(
        role="assistant",
        parts=(
            ProviderPart(provider="anthropic", kind="thinking", data={"type": "thinking"}),
            TextPart(text=text),
        ),
    )


def test_history_strips_provider_blocks_and_empty_turns() -> None:
    history = [
        Message.user("hi"),
        _assistant_with_thinking("hello"),
        Message(role="assistant", parts=(TextPart(text=""),)),  # failed run, no text
        Message.user("again"),
    ]
    kept = select_history(history, 10_000)
    assert [m.role for m in kept] == ["user", "assistant", "user"]
    assert all(isinstance(p, TextPart) for m in kept for p in m.parts)


def test_history_respects_budget_and_starts_with_user() -> None:
    history = []
    for i in range(10):
        history += [
            Message.user(f"question {i} " + "x" * 300),
            Message.assistant(f"answer {i} " + "y" * 300),
        ]
    history.append(Message.user("latest"))
    per_message = estimate_tokens(history[0])
    kept = select_history(history, per_message * 4)
    assert kept[-1].text == "latest"
    assert kept[0].role == "user"
    assert len(kept) <= 4
    # The newest message is kept even if it alone exceeds the budget.
    assert select_history([Message.user("z" * 100_000)], 10)[0].text.startswith("z")


def test_system_prompt_is_stable_within_a_day_and_falls_back_to_utc() -> None:
    morning = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
    evening = datetime(2026, 12, 1, 17, 0, tzinfo=UTC)  # 22:30 in Kolkata, same date
    a = system_prompt(agent_name="Verity", owner_name="A", timezone="Asia/Kolkata", now=morning)
    b = system_prompt(agent_name="Verity", owner_name="A", timezone="Asia/Kolkata", now=evening)
    assert a == b and "Tuesday, 01 December 2026" in a and "approval" in a
    bad = system_prompt(agent_name="V", owner_name="A", timezone="Mars/Base", now=morning)
    assert "time zone UTC" in bad


def test_sse_parser() -> None:
    lines = iter(
        [
            "retry: 2000",
            "",
            ": keepalive",
            "",
            "id: 7",
            "event: message.delta",
            'data: {"text": "Hel"}',
            "",
            "id: 8",
            "event: run.completed",
            'data: {"usage": {}}',
            "",
        ]
    )
    events = list(parse_sse(lines))
    assert [(e.id, e.type) for e in events] == [(7, "message.delta"), (8, "run.completed")]
    assert events[0].data == {"text": "Hel"}


def test_agent_email_and_chat_profile_settings() -> None:
    assert make_settings(agent={"email": ""}).agent.email is None
    assert make_settings(agent={"email": "agent@example.com"}).agent.email == "agent@example.com"
    with pytest.raises(ConfigurationError, match=r"agent\.email"):
        make_settings(agent={"email": "not-an-email"})
    with pytest.raises(ConfigurationError, match=r"chat\.default_profile"):
        make_settings(chat={"default_profile": "nope"})
