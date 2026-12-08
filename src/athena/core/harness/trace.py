from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from athena.tools.base import Permission

ToolTraceStatus = Literal[
    "succeeded",
    "rejected",
    "denied",
    "approval_required",
    "budget_exceeded",
    "error",
]


class ToolTraceRecord(BaseModel):
    """Structured audit record emitted for every ToolDispatcher attempt."""

    call_id: str
    tool_name: str
    permission: Permission | None = None
    status: ToolTraceStatus
    arguments: dict[str, Any] = Field(default_factory=dict)
    output_preview: str = ""
    truncated: bool = False
    error: str | None = None
    requires_approval: bool = False
    duration_ms: float = 0.0
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TraceCollector:
    """In-memory ordered store of ToolTraceRecord entries for a run."""

    def __init__(self) -> None:
        self._records: list[ToolTraceRecord] = []

    def record(self, entry: ToolTraceRecord) -> ToolTraceRecord:
        self._records.append(entry)
        return entry

    @property
    def records(self) -> list[ToolTraceRecord]:
        return list(self._records)

    def clear(self) -> None:
        self._records.clear()
