from dataclasses import dataclass, field
import time

from athena.core.harness.errors import BudgetExceededError


@dataclass(frozen=True)
class ExecutionBudget:
    """Hard limits enforced by the harness across an entire workflow."""

    max_model_calls: int = 12
    max_tool_calls: int = 20
    max_iterations: int = 10
    max_execution_seconds: float = 300.0
    max_context_tokens: int = 16000
    max_tool_output_chars: int = 30000


@dataclass
class BudgetTracker:
    """Mutable tracker enforcing ExecutionBudget limits during a run."""

    budget: ExecutionBudget = field(default_factory=ExecutionBudget)
    model_calls: int = 0
    tool_calls: int = 0
    iterations: int = 0
    started_at: float = field(default_factory=time.monotonic)

    def elapsed_seconds(self) -> float:
        return time.monotonic() - self.started_at

    def check_time_budget(self) -> None:
        elapsed = self.elapsed_seconds()
        if elapsed > self.budget.max_execution_seconds:
            raise BudgetExceededError(
                f"Execution time limit exceeded ({elapsed:.1f}s > {self.budget.max_execution_seconds:.1f}s)."
            )

    def check_model_budget(self) -> None:
        self.check_time_budget()
        if self.model_calls >= self.budget.max_model_calls:
            raise BudgetExceededError(
                f"Model call limit reached ({self.model_calls}/{self.budget.max_model_calls})."
            )

    def record_model_call(self) -> int:
        self.check_model_budget()
        self.model_calls += 1
        return self.model_calls

    def check_tool_budget(self) -> None:
        self.check_time_budget()
        if self.tool_calls >= self.budget.max_tool_calls:
            raise BudgetExceededError(
                f"Tool call limit reached ({self.tool_calls}/{self.budget.max_tool_calls})."
            )

    def record_tool_call(self) -> int:
        self.check_tool_budget()
        self.tool_calls += 1
        return self.tool_calls

    def record_iteration(self) -> int:
        self.check_time_budget()
        if self.iterations >= self.budget.max_iterations:
            raise BudgetExceededError(
                f"Iteration limit reached ({self.iterations}/{self.budget.max_iterations})."
            )
        self.iterations += 1
        return self.iterations

    def truncate_tool_output(self, text: str) -> str:
        limit = self.budget.max_tool_output_chars
        if len(text) <= limit:
            return text
        omitted = len(text) - limit
        return f"{text[:limit]}\n...[truncated {omitted} chars]"
