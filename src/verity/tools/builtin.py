"""Built-in tools that are harmless by construction."""

import ast
import math
import operator
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from verity.tools.base import RiskClass, Tool, ToolContext, ToolInput, ToolOutput


class TimeNowInput(ToolInput):
    timezone: str | None = Field(
        default=None, description="IANA time zone, e.g. 'Europe/Berlin'. Default: the owner's."
    )


class TimeNow(Tool[TimeNowInput]):
    name = "time_now"
    description = "Current date and time in a time zone."
    input_model = TimeNowInput

    async def run(self, args: TimeNowInput, ctx: ToolContext) -> ToolOutput:
        zone_name = args.timezone or ctx.timezone
        try:
            zone = ZoneInfo(zone_name)
        except (ZoneInfoNotFoundError, ValueError):
            return ToolOutput(f"Unknown time zone {zone_name!r}.")
        now = datetime.now(UTC).astimezone(zone)
        return ToolOutput(
            f"{now:%A, %d %B %Y, %H:%M:%S} ({zone_name}, UTC{now:%z})",
            {"iso": now.isoformat(), "timezone": zone_name},
        )


class CalculateInput(ToolInput):
    expression: str = Field(max_length=500, description="Arithmetic, e.g. '(17.5*3)/2 + sqrt(2)'")


_BINARY: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_FUNCS: dict[str, Callable[..., float | int]] = {
    "sqrt": math.sqrt,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "abs": abs,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def safe_eval(expression: str) -> float | int:
    """Evaluate arithmetic without ``eval``: numbers, + - * / // % **, a few functions."""

    def ev(node: ast.AST) -> float | int:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
            if isinstance(node.value, bool):
                raise ValueError("booleans are not numbers here")
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ValueError("exponent too large")
            return _BINARY[type(node.op)](left, right)  # type: ignore[no-any-return]
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](ev(node.operand))  # type: ignore[no-any-return]
        if isinstance(node, ast.Name) and node.id in _CONSTS:
            return _CONSTS[node.id]
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCS
            and not node.keywords
            and len(node.args) <= 2
        ):
            func: Callable[..., float | int] = _FUNCS[node.func.id]
            return func(*(ev(a) for a in node.args))
        raise ValueError(f"unsupported expression element: {type(node).__name__}")

    return ev(ast.parse(expression, mode="eval"))


class Calculate(Tool[CalculateInput]):
    name = "calculate"
    description = "Evaluate an arithmetic expression exactly; use it instead of mental math."
    input_model = CalculateInput

    async def run(self, args: CalculateInput, ctx: ToolContext) -> ToolOutput:
        try:
            result = safe_eval(args.expression)
        except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError) as exc:
            return ToolOutput(f"Cannot evaluate: {exc}")
        return ToolOutput(f"{args.expression} = {result}", {"result": result})


# ---------------------------------------------------------------- test-only tools
class SideEffectInput(ToolInput):
    note: str = Field(max_length=200)


class TestRecordSideEffect(Tool[SideEffectInput]):
    """Appends a line to a file: a stand-in for an external action that must never run
    twice. Registered only with ``tools.enable_test_tools``."""

    name = "test_record_side_effect"
    description = "TEST ONLY: record a note in the side-effect log."
    input_model = SideEffectInput
    risk = RiskClass.WRITE
    idempotent = False

    def __init__(self, path: Path) -> None:
        self.path = path

    async def run(self, args: SideEffectInput, ctx: ToolContext) -> ToolOutput:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as handle:
            handle.write(f"{ctx.idempotency_key}\t{args.note}\n")
        return ToolOutput(f"Recorded: {args.note}")

    def summarize(self, args: SideEffectInput) -> str:
        return f"Record the note {args.note!r} in the test side-effect log"


class UntrustedTextInput(ToolInput):
    text: str = Field(max_length=2000)


class TestUntrustedText(Tool[UntrustedTextInput]):
    """Returns its input as if it came from an external source (taints the run)."""

    name = "test_untrusted_text"
    description = "TEST ONLY: return text as external, untrusted content."
    input_model = UntrustedTextInput
    untrusted_output = True

    async def run(self, args: UntrustedTextInput, ctx: ToolContext) -> ToolOutput:
        return ToolOutput(args.text)
