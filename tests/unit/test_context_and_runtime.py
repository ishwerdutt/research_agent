from pathlib import Path
import sys
from typing import Any

from pydantic import BaseModel

from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness import (
    ApprovalResolution,
    BudgetTracker,
    ContextManager,
    ExecutionBudget,
    HarnessRuntime,
    ModelError,
    PolicyContext,
    StaticApprovalResolver,
    ToolDispatcher,
)
from athena.core.messages import HarnessMessage, ModelResponse, TokenUsage, ToolCallRequest
from athena.tools import Permission, ToolDefinition, ToolRegistry


class _ReadInput(BaseModel):
    path: str


class _ReadOutput(BaseModel):
    content: str


class _ExecInput(BaseModel):
    code: str


class _ExecOutput(BaseModel):
    stdout: str


class _FakeModelClient:
    def __init__(self, outcomes: list[ModelResponse | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        self.calls.append({"messages": messages, "tools": tools, "kwargs": kwargs})
        if not self._outcomes:
            raise AssertionError("FakeModelClient ran out of scripted outcomes.")
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        raise NotImplementedError


def _make_runtime_components(
    outcomes: list[ModelResponse | Exception],
    *,
    budget: ExecutionBudget | None = None,
    approval_resolver=None,
    read_log: list[str] | None = None,
    exec_log: list[str] | None = None,
) -> tuple[HarnessRuntime, _FakeModelClient, EventBus, list[AthenaEvent]]:
    r_log = read_log if read_log is not None else []
    e_log = exec_log if exec_log is not None else []

    def read_handler(args: _ReadInput) -> _ReadOutput:
        r_log.append(args.path)
        return _ReadOutput(content=f"content:{args.path}")

    def exec_handler(args: _ExecInput) -> _ExecOutput:
        e_log.append(args.code)
        return _ExecOutput(stdout=f"ok:{args.code}")

    registry = ToolRegistry(
        [
            ToolDefinition(
                name="read_file",
                description="Read a file.",
                input_schema=_ReadInput,
                output_schema=_ReadOutput,
                handler=read_handler,
                permission=Permission.READ,
                path_fields=("path",),
            ),
            ToolDefinition(
                name="run_code",
                description="Run code in sandbox.",
                input_schema=_ExecInput,
                output_schema=_ExecOutput,
                handler=exec_handler,
                permission=Permission.EXECUTE,
                requires_approval=True,
            ),
        ]
    )
    active_budget = budget or ExecutionBudget()
    tracker = BudgetTracker(active_budget)
    dispatcher = ToolDispatcher(
        registry=registry,
        budget_tracker=tracker,
        approval_resolver=approval_resolver,
    )
    bus = EventBus()
    events: list[AthenaEvent] = []
    bus.subscribe(events.append)
    fake_client = _FakeModelClient(outcomes)
    runtime = HarnessRuntime(
        model_client=fake_client,
        dispatcher=dispatcher,
        registry=registry,
        event_bus=bus,
        budget=active_budget,
    )
    return runtime, fake_client, bus, events


def test_context_manager_assembles_deterministically_within_budget() -> None:
    cm = ContextManager()
    tracker = BudgetTracker(ExecutionBudget(max_model_calls=5, max_tool_calls=8))

    history = [
        HarnessMessage(role="user", content="Old turn " + ("a" * 800)),
        HarnessMessage(
            role="assistant",
            content="",
            tool_calls=[ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "a.py"})],
        ),
        HarnessMessage(role="tool", tool_call_id="c1", name="read_file", content="old tool result"),
        HarnessMessage(role="user", content="Latest question"),
    ]

    bundle = cm.assemble(
        system_prompt="You are Athena.",
        task="Implement scaled dot-product attention.",
        messages=history,
        paper_excerpts=["Attention(Q, K, V) = softmax(QK^T / sqrt(d_k))V"],
        workspace_tree=["tests/test_attention.py", "src/attention.py"],
        budget_tracker=tracker,
        max_context_tokens=300,
    )

    assert bundle.estimated_tokens <= 300
    assert bundle.dropped_messages >= 1
    assert bundle.messages[0].role == "system"
    assert bundle.messages[1].role == "user"
    context_text = bundle.messages[1].content
    assert "## Active Task" in context_text
    assert "## Remaining Budget" in context_text
    # Sorted workspace tree
    assert context_text.index("src/attention.py") < context_text.index("tests/test_attention.py")
    assert "<retrieved_paper_excerpts>" in context_text
    # Orphaned leading tool messages must never appear without their assistant tool_calls
    kept_history = bundle.messages[2:]
    if kept_history:
        assert kept_history[0].role != "tool"
    assert kept_history[-1].content == "Latest question"


def test_context_manager_drops_orphaned_leading_tool_messages() -> None:
    cm = ContextManager()
    history = [
        HarnessMessage(
            role="assistant",
            content="Calling tool " + ("x" * 200),
            tool_calls=[ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "a.py"})],
        ),
        HarnessMessage(role="tool", tool_call_id="c1", name="read_file", content="ok"),
        HarnessMessage(role="user", content="Final short prompt"),
    ]
    bundle = cm.assemble(
        system_prompt="Sys",
        task="Task",
        messages=history,
        max_context_tokens=90,
    )
    kept_roles = [m.role for m in bundle.messages[2:]]
    assert "tool" not in kept_roles
    assert bundle.messages[-1].content == "Final short prompt"


def test_runtime_run_step_executes_tool_turn_and_emits_events(tmp_path: Path) -> None:
    outcomes = [
        ModelResponse(
            content="",
            tool_calls=[
                ToolCallRequest(call_id="call_1", name="read_file", arguments={"path": "paper.md"})
            ],
            usage=TokenUsage(total_tokens=20),
        ),
        ModelResponse(
            content="Read paper.md successfully.",
            tool_calls=[],
            usage=TokenUsage(total_tokens=15),
        ),
    ]
    runtime, fake_client, _, events = _make_runtime_components(outcomes)
    ctx = PolicyContext(
        workspace_root=tmp_path,
        allowed_permissions=frozenset({Permission.READ}),
    )

    result = runtime.run_step(
        "Inspect paper.md",
        workspace_tree=["paper.md"],
        policy_context=ctx,
    )

    assert result.status == "completed"
    assert result.final_output == "Read paper.md successfully."
    assert result.iterations == 2
    assert result.model_calls == 2
    assert result.tool_calls == 1
    assert result.total_tokens == 35
    assert [t.status for t in result.traces] == ["succeeded"]

    # Scoped tool export should exclude EXECUTE because PolicyContext only allows READ.
    exported_names = [t["function"]["name"] for t in fake_client.calls[0]["tools"]]
    assert exported_names == ["read_file"]

    assert [e.event_type for e in events] == [
        EventType.AGENT_STARTED,
        EventType.TOOL_CALL_REQUESTED,
        EventType.TOOL_EXECUTION_STARTED,
        EventType.TOOL_EXECUTION_COMPLETED,
        EventType.AGENT_COMPLETED,
    ]


def test_runtime_pauses_on_pending_approval_and_resumes_cleanly(tmp_path: Path) -> None:
    read_log: list[str] = []
    exec_log: list[str] = []
    outcomes = [
        ModelResponse(
            content="",
            tool_calls=[
                ToolCallRequest(call_id="r1", name="read_file", arguments={"path": "spec.txt"}),
                ToolCallRequest(call_id="e1", name="run_code", arguments={"code": "print(42)"}),
            ],
            usage=TokenUsage(total_tokens=10),
        ),
        ModelResponse(
            content="Executed print(42).",
            tool_calls=[],
            usage=TokenUsage(total_tokens=12),
        ),
    ]
    runtime, _, _, events = _make_runtime_components(
        outcomes,
        read_log=read_log,
        exec_log=exec_log,
    )
    tracker = BudgetTracker(ExecutionBudget(max_model_calls=5, max_tool_calls=5))

    paused = runtime.run_step(
        "Read spec and run code",
        policy_context=PolicyContext(workspace_root=tmp_path),
        budget_tracker=tracker,
    )

    assert paused.status == "awaiting_approval"
    assert paused.pending_approval is not None
    assert paused.pending_approval.request_id == "e1"
    assert paused.pending_approval.tool_name == "run_code"
    assert read_log == ["spec.txt"]
    assert exec_log == []
    assert events[-1].event_type == EventType.APPROVAL_REQUIRED

    # Resume with approval for e1: r1 must NOT re-execute.
    resumed = runtime.run_step(
        "Read spec and run code",
        messages=paused.messages,
        policy_context=PolicyContext(
            workspace_root=tmp_path,
            approved_call_ids=frozenset({"e1"}),
        ),
        budget_tracker=tracker,
        run_id=paused.run_id,
    )

    assert resumed.status == "completed"
    assert resumed.final_output == "Executed print(42)."
    assert read_log == ["spec.txt"]
    assert exec_log == ["print(42)"]


def test_runtime_handles_rejection_and_policy_denial_gracefully(tmp_path: Path) -> None:
    outcomes = [
        ModelResponse(
            content="",
            tool_calls=[
                ToolCallRequest(call_id="r_bad", name="read_file", arguments={"path": "../escape"}),
                ToolCallRequest(call_id="e_rej", name="run_code", arguments={"code": "rm()"}),
            ],
        ),
        ModelResponse(content="Stopped after denial and rejection."),
    ]
    runtime, _, _, _ = _make_runtime_components(
        outcomes,
        approval_resolver=StaticApprovalResolver(default_approved=False, reason="User declined"),
    )

    res = runtime.run_step(
        "Try unsafe actions",
        policy_context=PolicyContext(workspace_root=tmp_path),
    )

    assert res.status == "completed"
    assert res.final_output == "Stopped after denial and rejection."
    tool_msgs = [m for m in res.messages if m.role == "tool"]
    assert len(tool_msgs) == 2
    assert tool_msgs[0].content.startswith("ERROR:")
    assert "rejected" in tool_msgs[1].content.lower()


def test_runtime_halts_cleanly_on_budget_exhaustion_and_model_error(tmp_path: Path) -> None:
    budget_outcomes = [
        ModelResponse(
            content="",
            tool_calls=[
                ToolCallRequest(call_id="r1", name="read_file", arguments={"path": "a.py"})
            ],
        ),
        ModelResponse(content="Should not reach"),
    ]
    budget = ExecutionBudget(max_model_calls=1, max_tool_calls=5, max_iterations=5)
    runtime, _, _, events = _make_runtime_components(budget_outcomes, budget=budget)

    budget_res = runtime.run_step("Loop", policy_context=PolicyContext(workspace_root=tmp_path))
    assert budget_res.status == "budget_exceeded"
    assert "Model call limit" in (budget_res.error or "")
    assert events[-1].event_type == EventType.AGENT_FAILED

    err_runtime, _, _, err_events = _make_runtime_components([ModelError("API timeout")])
    err_res = err_runtime.run_step("Fail", policy_context=PolicyContext(workspace_root=tmp_path))
    assert err_res.status == "failed"
    assert "API timeout" in (err_res.error or "")
    assert err_events[-1].event_type == EventType.AGENT_FAILED


def test_day3_modules_do_not_import_pyside6() -> None:
    assert not any(name.startswith("PySide6") for name in sys.modules)
