"""Tool contract (ADR-0003, ADR-0010). Tools are the only way runs act on the world;
the executor is the only way tools are called."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class RiskClass(StrEnum):
    READ = "read"
    WRITE = "write"
    EXTERNAL_COMMUNICATION = "external_communication"
    DESTRUCTIVE = "destructive"
    FINANCIAL = "financial"


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True)
class ToolContext:
    run_id: UUID
    user_id: UUID
    idempotency_key: str
    timezone: str


@dataclass(frozen=True)
class ToolOutput:
    content: str  # what the model sees
    data: dict[str, Any] | None = None  # structured result kept in tool_invocations


class Tool[I: ToolInput]:
    """Subclass, set the class attributes, implement ``run`` (and ``summarize`` for
    anything that can need approval)."""

    name: ClassVar[str]
    version: ClassVar[str] = "1"
    description: ClassVar[str]
    input_model: type[I]
    risk: ClassVar[RiskClass] = RiskClass.READ
    idempotent: ClassVar[bool] = True  # safe to run again after an interrupted attempt
    untrusted_output: ClassVar[bool] = False  # output comes from outside: taints the run
    timeout_s: ClassVar[float | None] = None  # None = settings default

    async def run(self, args: I, ctx: ToolContext) -> ToolOutput:
        raise NotImplementedError

    def summarize(self, args: I) -> str:
        """One line shown in approval prompts, rendered by code (never by the model)."""
        fields = ", ".join(f"{k}={v!r}" for k, v in args.model_dump().items())
        return f"{self.name}({fields})"

    def input_schema(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        return schema
