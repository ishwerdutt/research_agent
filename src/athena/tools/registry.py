from collections.abc import Collection
from typing import Any

from athena.core.harness.errors import ToolError
from athena.tools.base import Permission, ToolDefinition


class ToolRegistry:
    """Registry of harness tools with permission-scoped views and OpenAI export."""

    def __init__(self, tools: Collection[ToolDefinition] = ()) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: ToolDefinition, *, overwrite: bool = False) -> None:
        """Register a tool definition, rejecting duplicate names unless overwrite=True."""
        if not overwrite and tool.name in self._tools:
            raise ToolError(f"Tool '{tool.name}' is already registered.")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        """Look up a tool by name or raise ToolError."""
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolError(f"Unknown tool '{name}'.") from exc

    def has(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> list[ToolDefinition]:
        """Return all registered tools in registration order."""
        return list(self._tools.values())

    def for_permissions(self, allowed: Collection[Permission]) -> "ToolRegistry":
        """Return a new ToolRegistry filtered to tools whose permission is allowed."""
        allowed_set = set(allowed)
        return ToolRegistry(
            [tool for tool in self._tools.values() if tool.permission in allowed_set]
        )

    def to_openai_tools(
        self,
        allowed_permissions: Collection[Permission] | None = None,
    ) -> list[dict[str, Any]]:
        """Export registered (optionally permission-filtered) tools for OpenAI tool calling."""
        source = (
            self.for_permissions(allowed_permissions)
            if allowed_permissions is not None
            else self
        )
        return [tool.to_openai_schema() for tool in source.list_tools()]

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._tools

    def __len__(self) -> int:
        return len(self._tools)
