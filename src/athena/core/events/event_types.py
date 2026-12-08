from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class EventType(str, Enum):
    """GUI-agnostic lifecycle event types emitted by the Athena harness."""

    AGENT_STARTED = "agent_started"
    TOOL_CALL_REQUESTED = "tool_call_requested"
    APPROVAL_REQUIRED = "approval_required"
    TOOL_EXECUTION_STARTED = "tool_execution_started"
    TOOL_EXECUTION_COMPLETED = "tool_execution_completed"
    ARTIFACT_CREATED = "artifact_created"
    VERIFICATION_COMPLETED = "verification_completed"
    AGENT_COMPLETED = "agent_completed"
    AGENT_FAILED = "agent_failed"


class AthenaEvent(BaseModel):
    """Structured event payload published over EventBus."""

    event_id: str = Field(default_factory=lambda: uuid4().hex)
    event_type: EventType
    run_id: str = ""
    agent_name: str = "athena"
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
