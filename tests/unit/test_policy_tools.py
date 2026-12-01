"""Policy defaults (security-model §5), rule matching, calculator, registry."""

from uuid import uuid4

import pytest

from tests.conftest import make_settings
from verity.kernel.errors import ConfigurationError
from verity.permissions import Effect, Subject, default_decision
from verity.permissions.policy import rule_matches
from verity.tools import Calculate, TimeNow, ToolRegistry
from verity.tools.builtin import safe_eval


def subject(risk: str, trigger: str = "chat", tainted: bool = False, tool: str = "t") -> Subject:
    return Subject(uuid4(), tool, risk, trigger, tainted)


@pytest.mark.parametrize(
    ("risk", "interactive", "tainted", "unattended"),
    [
        ("read", Effect.ALLOW, Effect.ALLOW, Effect.ALLOW),
        ("write", Effect.ALLOW, Effect.REQUIRE_APPROVAL, Effect.REQUIRE_APPROVAL),
        (
            "external_communication",
            Effect.REQUIRE_APPROVAL,
            Effect.REQUIRE_APPROVAL,
            Effect.REQUIRE_APPROVAL,
        ),
        ("destructive", Effect.REQUIRE_APPROVAL, Effect.REQUIRE_APPROVAL, Effect.DENY),
        ("financial", Effect.DENY, Effect.DENY, Effect.DENY),
    ],
)
def test_default_policy_table(
    risk: str, interactive: Effect, tainted: Effect, unattended: Effect
) -> None:
    assert default_decision(subject(risk)).effect == interactive
    assert default_decision(subject(risk, tainted=True)).effect == tainted
    assert default_decision(subject(risk, trigger="automation")).effect == unattended


def test_rule_matching() -> None:
    s = subject("write", tool="email.send", tainted=True)
    assert rule_matches({}, s)
    assert rule_matches({"tool": "email.*", "risk": ["write", "read"]}, s)
    assert not rule_matches({"tool": "email.read"}, s)
    assert not rule_matches({"tainted": False}, s)
    assert not rule_matches({"trigger_kind": "automation"}, s)
    assert rule_matches({"risk": "write", "trigger_kind": "chat", "tainted": True}, s)


@pytest.mark.parametrize(
    ("expr", "value"),
    [("17*3", 51), ("(1+2)**3", 27), ("sqrt(16)", 4.0), ("-2 + 7 % 4", 1), ("round(pi, 2)", 3.14)],
)
def test_safe_eval(expr: str, value: float) -> None:
    assert safe_eval(expr) == value


@pytest.mark.parametrize(
    "expr",
    ["__import__('os')", "open('x')", "(1).__class__", "2**100000", "True + 1", "[1, 2]", "x"],
)
def test_safe_eval_rejects(expr: str) -> None:
    with pytest.raises((ValueError, SyntaxError)):
        safe_eval(expr)


def test_registry_specs_are_sorted_and_unique() -> None:
    registry = ToolRegistry()
    registry.register(TimeNow())
    registry.register(Calculate())
    assert [s.name for s in registry.specs(["time_now", "calculate", "missing"])] == [
        "calculate",
        "time_now",
    ]
    assert "title" not in registry.specs(["calculate"])[0].input_schema
    with pytest.raises(ConfigurationError):
        registry.register(Calculate())


def test_test_tools_forbidden_in_production() -> None:
    with pytest.raises(ConfigurationError, match="enable_test_tools"):
        make_settings(environment="production", tools={"enable_test_tools": True})
