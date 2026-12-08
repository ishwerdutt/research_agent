from pathlib import Path
import sys

import pytest
from pydantic import BaseModel

from athena.core.harness import (
    ApprovalRequiredError,
    ApprovalResolution,
    BudgetExceededError,
    BudgetTracker,
    CallbackApprovalResolver,
    ExecutionBudget,
    PolicyContext,
    PolicyDeniedError,
    PolicyEngine,
    StaticApprovalResolver,
    ToolDispatcher,
    ToolError,
    TraceCollector,
)
from athena.core.messages import ToolCallRequest
from athena.tools import Permission, ToolDefinition, ToolRegistry


class _FileInput(BaseModel):
    path: str


class _TextOutput(BaseModel):
    text: str


class _ExecInput(BaseModel):
    script: str


class _ExecOutput(BaseModel):
    stdout: str


def _build_registry(
    calls_log: list[str],
    *,
    bad_output: bool = False,
    crash_exec: bool = False,
) -> ToolRegistry:
    def read_handler(args: _FileInput) -> _TextOutput | dict:
        calls_log.append(f"read:{args.path}")
        if bad_output:
            return {"wrong_field": 123}
        return _TextOutput(text=f"contents-of-{args.path}-" + ("x" * 40))

    def exec_handler(args: _ExecInput) -> _ExecOutput:
        calls_log.append(f"exec:{args.script}")
        if crash_exec:
            raise RuntimeError("boom")
        return _ExecOutput(stdout=f"ran:{args.script}")

    def write_handler(args: _FileInput) -> _TextOutput:
        calls_log.append(f"write:{args.path}")
        return _TextOutput(text="written")

    return ToolRegistry(
        [
            ToolDefinition(
                name="read_workspace_file",
                description="Read a workspace file.",
                input_schema=_FileInput,
                output_schema=_TextOutput,
                handler=read_handler,
                permission=Permission.READ,
                path_fields=("path",),
            ),
            ToolDefinition(
                name="write_workspace_file",
                description="Write a workspace file.",
                input_schema=_FileInput,
                output_schema=_TextOutput,
                handler=write_handler,
                permission=Permission.WRITE,
                path_fields=("path",),
            ),
            ToolDefinition(
                name="run_python",
                description="Run a Python snippet.",
                input_schema=_ExecInput,
                output_schema=_ExecOutput,
                handler=exec_handler,
                permission=Permission.EXECUTE,
                requires_approval=True,
            ),
        ]
    )


def test_policy_engine_workspace_path_containment(tmp_path: Path) -> None:
    workspace = tmp_path / "project"
    workspace.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")

    symlink_escape = workspace / "leak.txt"
    symlink_escape.symlink_to(outside)

    registry = _build_registry([])
    read_tool = registry.get("read_workspace_file")
    policy = PolicyEngine()
    ctx = PolicyContext(workspace_root=workspace)

    ok = policy.authorize(read_tool, _FileInput(path="src/attention.py"), ctx)
    assert ok.allowed is True
    assert ok.requires_approval is False
    assert ok.checked_paths == ((workspace / "src/attention.py").resolve(),)

    for bad_path in ("../secret.txt", "/etc/passwd", "leak.txt", "  ", "bad\x00path"):
        with pytest.raises(PolicyDeniedError):
            policy.authorize(read_tool, _FileInput(path=bad_path), ctx)

    with pytest.raises(PolicyDeniedError, match="workspace_root"):
        policy.authorize(read_tool, _FileInput(path="a.py"), PolicyContext())


def test_policy_engine_permissions_and_approval_rules(tmp_path: Path) -> None:
    registry = _build_registry([])
    read_tool = registry.get("read_workspace_file")
    write_tool = registry.get("write_workspace_file")
    exec_tool = registry.get("run_python")
    policy = PolicyEngine()

    ctx = PolicyContext(
        workspace_root=tmp_path,
        allowed_permissions=frozenset({Permission.READ, Permission.WRITE}),
        require_approval_for_writes=True,
    )
    assert policy.authorize(write_tool, _FileInput(path="a.py"), ctx).requires_approval is True

    with pytest.raises(PolicyDeniedError, match="allowed_permissions"):
        policy.authorize(exec_tool, _ExecInput(script="print(1)"), ctx)

    denied_ctx = PolicyContext(
        workspace_root=tmp_path,
        denied_permissions=frozenset({Permission.READ}),
    )
    with pytest.raises(PolicyDeniedError, match="explicitly denied"):
        policy.authorize(read_tool, _FileInput(path="a.py"), denied_ctx)


def test_dispatcher_success_and_output_truncation(tmp_path: Path) -> None:
    calls_log: list[str] = []
    budget = BudgetTracker(ExecutionBudget(max_tool_calls=2, max_tool_output_chars=25))
    traces = TraceCollector()
    dispatcher = ToolDispatcher(
        registry=_build_registry(calls_log),
        budget_tracker=budget,
        trace_collector=traces,
    )
    ctx = PolicyContext(workspace_root=tmp_path)

    result = dispatcher.dispatch(
        ToolCallRequest(
            call_id="c1",
            name="read_workspace_file",
            arguments={"path": "notes.md"},
        ),
        context=ctx,
    )

    assert result.success is True
    assert result.status == "succeeded"
    assert result.truncated is True
    assert "[truncated " in result.output_text
    assert calls_log == ["read:notes.md"]
    assert budget.tool_calls == 1
    assert len(traces.records) == 1
    assert traces.records[0].status == "succeeded"
    assert traces.records[0].truncated is True


def test_dispatcher_blocks_unknown_tool_invalid_args_and_policy_denial(tmp_path: Path) -> None:
    calls_log: list[str] = []
    budget = BudgetTracker(ExecutionBudget(max_tool_calls=5))
    traces = TraceCollector()
    dispatcher = ToolDispatcher(
        registry=_build_registry(calls_log),
        budget_tracker=budget,
        trace_collector=traces,
    )
    ctx = PolicyContext(workspace_root=tmp_path)

    with pytest.raises(ToolError, match="Unknown tool"):
        dispatcher.dispatch(ToolCallRequest(call_id="c1", name="missing", arguments={}), ctx)

    with pytest.raises(ToolError, match="Invalid arguments"):
        dispatcher.dispatch(
            ToolCallRequest(call_id="c2", name="read_workspace_file", arguments={}),
            ctx,
        )

    with pytest.raises(PolicyDeniedError, match="escapes workspace root"):
        dispatcher.dispatch(
            ToolCallRequest(
                call_id="c3",
                name="read_workspace_file",
                arguments={"path": "../etc/passwd"},
            ),
            ctx,
        )

    assert calls_log == []
    assert budget.tool_calls == 0
    assert [r.status for r in traces.records] == ["error", "error", "denied"]


def test_dispatcher_approval_pending_rejected_and_approved(tmp_path: Path) -> None:
    calls_log: list[str] = []
    budget = BudgetTracker(ExecutionBudget(max_tool_calls=5))
    dispatcher = ToolDispatcher(
        registry=_build_registry(calls_log),
        budget_tracker=budget,
    )
    ctx = PolicyContext(workspace_root=tmp_path)
    exec_call = ToolCallRequest(
        call_id="exec_1",
        name="run_python",
        arguments={"script": "print('hi')"},
    )

    with pytest.raises(ApprovalRequiredError) as exc_info:
        dispatcher.dispatch(exec_call, ctx)
    assert exc_info.value.request["tool_name"] == "run_python"
    assert exc_info.value.request["request_id"] == "exec_1"
    assert calls_log == []
    assert budget.tool_calls == 0

    rejected = dispatcher.dispatch(
        exec_call,
        PolicyContext(workspace_root=tmp_path, rejected_call_ids=frozenset({"exec_1"})),
    )
    assert rejected.success is False
    assert rejected.status == "rejected"
    assert calls_log == []
    assert budget.tool_calls == 0

    approved = dispatcher.dispatch(
        exec_call,
        PolicyContext(workspace_root=tmp_path, approved_call_ids=frozenset({"exec_1"})),
    )
    assert approved.success is True
    assert approved.output.stdout == "ran:print('hi')"
    assert calls_log == ["exec:print('hi')"]
    assert budget.tool_calls == 1


def test_dispatcher_with_static_and_callback_approval_resolvers(tmp_path: Path) -> None:
    calls_log: list[str] = []
    registry = _build_registry(calls_log)
    ctx = PolicyContext(workspace_root=tmp_path)
    call = ToolCallRequest(call_id="exec_2", name="run_python", arguments={"script": "x = 1"})

    rejecting_dispatcher = ToolDispatcher(
        registry=registry,
        approval_resolver=StaticApprovalResolver(default_approved=False, reason="Too risky"),
    )
    rej_res = rejecting_dispatcher.dispatch(call, ctx)
    assert rej_res.status == "rejected"
    assert "Too risky" in rej_res.output_text

    seen_tools: list[str] = []

    def approve_callback(req) -> ApprovalResolution:
        seen_tools.append(req.tool_name)
        return ApprovalResolution(approved=True, decided_by="tester")

    approving_dispatcher = ToolDispatcher(
        registry=registry,
        approval_resolver=CallbackApprovalResolver(approve_callback),
    )
    ok_res = approving_dispatcher.dispatch(call, ctx)
    assert ok_res.status == "succeeded"
    assert seen_tools == ["run_python"]
    assert calls_log == ["exec:x = 1"]


def test_dispatcher_enforces_budget_and_wraps_handler_and_output_errors(tmp_path: Path) -> None:
    ctx = PolicyContext(workspace_root=tmp_path, approved_call_ids=frozenset({"e1"}))

    budget = BudgetTracker(ExecutionBudget(max_tool_calls=1))
    dispatcher = ToolDispatcher(registry=_build_registry([]), budget_tracker=budget)
    dispatcher.dispatch(
        ToolCallRequest(call_id="r1", name="read_workspace_file", arguments={"path": "a.py"}),
        ctx,
    )
    with pytest.raises(BudgetExceededError, match="Tool call limit"):
        dispatcher.dispatch(
            ToolCallRequest(call_id="r2", name="read_workspace_file", arguments={"path": "b.py"}),
            ctx,
        )

    bad_output_dispatcher = ToolDispatcher(registry=_build_registry([], bad_output=True))
    with pytest.raises(ToolError, match="invalid output"):
        bad_output_dispatcher.dispatch(
            ToolCallRequest(call_id="r3", name="read_workspace_file", arguments={"path": "a.py"}),
            ctx,
        )

    crash_dispatcher = ToolDispatcher(registry=_build_registry([], crash_exec=True))
    with pytest.raises(ToolError, match="execution failed"):
        crash_dispatcher.dispatch(
            ToolCallRequest(call_id="e1", name="run_python", arguments={"script": "1/0"}),
            ctx,
        )


def test_core_and_tools_do_not_import_pyside6() -> None:
    assert not any(name.startswith("PySide6") for name in sys.modules)
