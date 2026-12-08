import time

import pytest

from athena.core.harness.budget import BudgetTracker, ExecutionBudget
from athena.core.harness.errors import BudgetExceededError
from athena.core.messages import HarnessMessage, ModelResponse, ToolCallRequest


def test_harness_message_and_model_response_defaults() -> None:
    msg = HarnessMessage(role="user", content="Explain attention")
    assert msg.role == "user"
    assert msg.tool_calls == []

    call = ToolCallRequest(call_id="c1", name="read_paper", arguments={"page": 3})
    resp = ModelResponse(content="", tool_calls=[call], model="gpt-4o-mini")
    assert resp.tool_calls[0].name == "read_paper"
    assert resp.usage.total_tokens == 0


def test_budget_tracker_enforces_model_tool_and_iteration_limits() -> None:
    tracker = BudgetTracker(
        budget=ExecutionBudget(
            max_model_calls=2,
            max_tool_calls=1,
            max_iterations=2,
            max_tool_output_chars=10,
        )
    )

    assert tracker.record_model_call() == 1
    assert tracker.record_model_call() == 2
    with pytest.raises(BudgetExceededError, match="Model call limit"):
        tracker.record_model_call()

    assert tracker.record_tool_call() == 1
    with pytest.raises(BudgetExceededError, match="Tool call limit"):
        tracker.record_tool_call()

    assert tracker.record_iteration() == 1
    assert tracker.record_iteration() == 2
    with pytest.raises(BudgetExceededError, match="Iteration limit"):
        tracker.record_iteration()

    truncated = tracker.truncate_tool_output("0123456789abcdef")
    assert truncated.startswith("0123456789")
    assert "[truncated 6 chars]" in truncated


def test_budget_tracker_enforces_time_limit() -> None:
    tracker = BudgetTracker(
        budget=ExecutionBudget(max_execution_seconds=0.01),
        started_at=time.monotonic() - 1.0,
    )
    with pytest.raises(BudgetExceededError, match="Execution time limit"):
        tracker.check_model_budget()
