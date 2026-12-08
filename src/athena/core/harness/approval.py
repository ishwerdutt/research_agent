from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from athena.tools.base import Permission


class ApprovalRequest(BaseModel):
    """Structured human-approval payload emitted when an action requires confirmation."""

    request_id: str
    tool_name: str
    permission: Permission
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApprovalResolution(BaseModel):
    """Explicit approval or rejection decision returned for an ApprovalRequest."""

    approved: bool
    reason: str = ""
    decided_by: str = "user"


@runtime_checkable
class ApprovalResolver(Protocol):
    """Resolves an approval request immediately or returns None to pause execution."""

    def resolve(self, request: ApprovalRequest) -> ApprovalResolution | None:
        """Return an ApprovalResolution, or None if approval is still pending."""
        ...


class StaticApprovalResolver:
    """Deterministic ApprovalResolver for tests and pre-configured policies."""

    def __init__(
        self,
        *,
        default_approved: bool | None = None,
        by_request_id: dict[str, ApprovalResolution] | None = None,
        by_tool_name: dict[str, ApprovalResolution] | None = None,
        reason: str = "",
    ) -> None:
        self._default_approved = default_approved
        self._by_request_id = dict(by_request_id or {})
        self._by_tool_name = dict(by_tool_name or {})
        self._reason = reason

    def resolve(self, request: ApprovalRequest) -> ApprovalResolution | None:
        if request.request_id in self._by_request_id:
            return self._by_request_id[request.request_id]
        if request.tool_name in self._by_tool_name:
            return self._by_tool_name[request.tool_name]
        if self._default_approved is None:
            return None
        return ApprovalResolution(
            approved=self._default_approved,
            reason=self._reason,
            decided_by="policy",
        )


class CallbackApprovalResolver:
    """Adapts a plain Python callable into an ApprovalResolver."""

    def __init__(
        self,
        callback: Callable[[ApprovalRequest], ApprovalResolution | None],
    ) -> None:
        self._callback = callback

    def resolve(self, request: ApprovalRequest) -> ApprovalResolution | None:
        return self._callback(request)
