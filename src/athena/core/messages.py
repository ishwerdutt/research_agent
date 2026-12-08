from typing import Any, Literal

from pydantic import BaseModel, Field

MessageRole = Literal["system", "user", "assistant", "tool"]


class ToolCallRequest(BaseModel):
    """Structured tool invocation proposed by a model."""

    call_id: str = Field(description="Unique identifier matching tool call and result.")
    name: str = Field(description="Registered tool name.")
    arguments: dict[str, Any] = Field(
        default_factory=dict,
        description="Parsed JSON arguments for the tool.",
    )


class HarnessMessage(BaseModel):
    """Provider-independent message representation used across the harness."""

    role: MessageRole
    content: str = ""
    tool_calls: list[ToolCallRequest] = Field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


class TokenUsage(BaseModel):
    """Normalized token accounting returned by a ModelClient."""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class ModelResponse(BaseModel):
    """Normalized response from a ModelClient.generate() call."""

    content: str = ""
    tool_calls: list[ToolCallRequest] = Field(default_factory=list)
    model: str = ""
    finish_reason: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
