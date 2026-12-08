class AthenaError(Exception):
    """Base exception for Athena core and harness errors."""


class ModelError(AthenaError):
    """Raised when an LLM provider request fails or returns invalid output."""


class BudgetExceededError(AthenaError):
    """Raised when a configured execution budget limit is reached."""


class ToolError(AthenaError):
    """Raised when tool lookup, validation, or execution fails."""


class PolicyDeniedError(AthenaError):
    """Raised when the policy engine blocks a tool invocation."""


class ApprovalRequiredError(AthenaError):
    """Raised when an operation requires explicit human approval."""

    def __init__(self, message: str, request: dict | None = None) -> None:
        super().__init__(message)
        self.request = request or {}
