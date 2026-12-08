from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from pydantic import BaseModel


class Permission(str, Enum):
    """Capability categories enforced by the policy engine."""

    READ = "read"
    SEARCH = "search"
    WRITE = "write"
    EXECUTE = "execute"
    INSTALL = "install"
    NETWORK = "network"
    DELETE = "delete"


@dataclass(frozen=True)
class ToolDefinition:
    """Declarative specification and handler binding for a harness tool."""

    name: str
    description: str
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]
    handler: Callable[[Any], Any]
    permission: Permission
    timeout_seconds: float = 30.0
    requires_approval: bool = False
    path_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("ToolDefinition.name must be a non-empty string.")
        if self.timeout_seconds <= 0:
            raise ValueError("ToolDefinition.timeout_seconds must be positive.")
        if not (isinstance(self.input_schema, type) and issubclass(self.input_schema, BaseModel)):
            raise TypeError("ToolDefinition.input_schema must be a Pydantic BaseModel subclass.")
        if not (isinstance(self.output_schema, type) and issubclass(self.output_schema, BaseModel)):
            raise TypeError("ToolDefinition.output_schema must be a Pydantic BaseModel subclass.")

    def to_openai_schema(self) -> dict[str, Any]:
        """Export tool definition in OpenAI function-calling schema format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema.model_json_schema(),
            },
        }
