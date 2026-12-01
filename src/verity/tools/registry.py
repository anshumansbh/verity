from typing import Any

from verity.kernel.errors import ConfigurationError
from verity.llm import ToolSpec
from verity.tools.base import Tool


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool[Any]] = {}

    def register(self, tool: Tool[Any]) -> None:
        if tool.name in self._tools:
            raise ConfigurationError(f"Tool {tool.name!r} registered twice.")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool[Any] | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def all(self) -> list[Tool[Any]]:
        return [self._tools[n] for n in self.names()]

    def specs(self, names: list[str]) -> tuple[ToolSpec, ...]:
        """Model-facing definitions, in a stable order (prompt caching)."""
        return tuple(
            ToolSpec(name=t.name, description=t.description, input_schema=t.input_schema())
            for t in (self._tools[n] for n in sorted(names) if n in self._tools)
        )
