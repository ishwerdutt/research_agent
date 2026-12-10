from pathlib import Path
from typing import Any

from langgraph.types import Command
from pydantic import BaseModel

from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness.dispatcher import ToolDispatcher
from athena.core.messages import HarnessMessage, ModelResponse
from athena.graph import (
    CodeGenerationOutput,
    ImplementationPlan,
    ProposedFilePatch,
    SupervisorClassification,
    build_coding_subgraph,
    build_supervisor_graph,
    create_sqlite_checkpointer,
)
from athena.tools import Permission, ToolDefinition, ToolRegistry


class _ListOutput(BaseModel):
    files: list[str]


class _ListInput(BaseModel):
    path: str = "."


class _WriteInput(BaseModel):
    path: str
    content: str


class _WriteOutput(BaseModel):
    written: str


class _PytestInput(BaseModel):
    paths: list[str] = []


class _PytestOutput(BaseModel):
    passed: bool
    total: int
    passed_count: int
    failed_count: int
    output: str = ""
    error: str | None = None


class _ScriptedCodingClient:
    def __init__(self, structured_outcomes: list[BaseModel]) -> None:
        self._outcomes = list(structured_outcomes)
        self.prompts: list[tuple[str, str]] = []

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        raise AssertionError("Not expected in coding subgraph tests.")

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        self.prompts.append((output_schema.__name__, messages[-1].content))
        if not self._outcomes:
            raise AssertionError(f"Ran out of outcomes for {output_schema.__name__}")
        item = self._outcomes.pop(0)
        if not isinstance(item, output_schema):
            raise AssertionError(f"Expected {output_schema.__name__}, got {type(item).__name__}")
        return item


def _make_coding_tools(
    workspace: Path,
    pytest_outcomes: list[_PytestOutput],
    exec_log: list[str],
) -> tuple[ToolRegistry, ToolDispatcher]:
    def list_handler(args: _ListInput) -> _ListOutput:
        exec_log.append("list")
        return _ListOutput(files=["README.md"])

    def write_handler(args: _WriteInput) -> _WriteOutput:
        exec_log.append(f"write:{args.path}")
        target = workspace / args.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(args.content, encoding="utf-8")
        return _WriteOutput(written=args.path)

    def pytest_handler(args: _PytestInput) -> _PytestOutput:
        exec_log.append("pytest")
        return pytest_outcomes.pop(0)

    registry = ToolRegistry(
        [
            ToolDefinition(
                name="list_workspace_files",
                description="List workspace files.",
                input_schema=_ListInput,
                output_schema=_ListOutput,
                handler=list_handler,
                permission=Permission.READ,
                path_fields=("path",),
            ),
            ToolDefinition(
                name="create_workspace_file",
                description="Create or update a file inside workspace.",
                input_schema=_WriteInput,
                output_schema=_WriteOutput,
                handler=write_handler,
                permission=Permission.WRITE,
                requires_approval=True,
                path_fields=("path",),
            ),
            ToolDefinition(
                name="run_pytest",
                description="Run pytest inside sandbox.",
                input_schema=_PytestInput,
                output_schema=_PytestOutput,
                handler=pytest_handler,
                permission=Permission.EXECUTE,
                requires_approval=True,
            ),
        ]
    )
    return registry, ToolDispatcher(registry=registry)


def test_supervisor_coding_flow_interrupts_for_approval_and_verifies_with_sqlite(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db_path = tmp_path / "coding_state.sqlite"
    exec_log: list[str] = []
    registry, dispatcher = _make_coding_tools(
        workspace,
        [_PytestOutput(passed=True, total=2, passed_count=2, failed_count=0, output="2 passed")],
        exec_log,
    )
    client = _ScriptedCodingClient(
        [
            SupervisorClassification(route="coding", topic="Scaled Dot-Product Attention"),
            ImplementationPlan(
                summary="Implement scaled dot-product attention and unit tests.",
                target_files=["src/attention.py"],
                test_files=["tests/test_attention.py"],
                steps=["Write attention.py", "Write test_attention.py", "Run pytest"],
            ),
            CodeGenerationOutput(
                summary="Generated attention module and tests.",
                files=[
                    ProposedFilePatch(path="src/attention.py", content="def attention(q, k, v): pass"),
                    ProposedFilePatch(path="tests/test_attention.py", content="def test_attn(): pass", is_test=True),
                ],
            ),
        ]
    )
    bus = EventBus()
    events: list[AthenaEvent] = []
    bus.subscribe(events.append)

    graph = build_supervisor_graph(
        model_client=client,
        dispatcher=dispatcher,
        registry=registry,
        event_bus=bus,
        sqlite_path=db_path,
    )
    cfg = {"configurable": {"thread_id": "coding-approve-1"}}

    paused = graph.invoke(
        {
            "user_input": "Implement scaled dot-product attention and verify it",
            "workspace_root": str(workspace),
        },
        config=cfg,
    )

    assert paused["route"] == "coding"
    assert "__interrupt__" in paused
    assert paused["__interrupt__"][0].value["type"] == "coding_execution_approval"
    # Before approval: only inspect_workspace ran; no files written or pytest executed
    assert exec_log == ["list"]
    assert not (workspace / "src/attention.py").exists()

    resumed = graph.invoke(Command(resume={"approved": True}), config=cfg)

    assert "__interrupt__" not in resumed
    assert resumed["verification_report"]["passed"] is True
    assert "2/2 tests passed" in resumed["answer"]
    assert (workspace / "src/attention.py").exists()
    assert (workspace / "tests/test_attention.py").exists()
    assert exec_log == ["list", "write:src/attention.py", "write:tests/test_attention.py", "pytest"]
    assert len(resumed["traces"]) == 4  # list + 2 writes + pytest
    assert len(resumed["artifacts"]) == 2
    assert any(e.event_type == EventType.VERIFICATION_COMPLETED for e in events)


def test_coding_subgraph_handles_rejection_without_executing(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    exec_log: list[str] = []
    registry, dispatcher = _make_coding_tools(workspace, [], exec_log)
    client = _ScriptedCodingClient(
        [
            ImplementationPlan(summary="Plan", steps=["Step 1"]),
            CodeGenerationOutput(
                files=[ProposedFilePatch(path="src/mod.py", content="x = 1")],
            ),
        ]
    )
    graph = build_coding_subgraph(
        client,
        dispatcher=dispatcher,
        registry=registry,
        checkpointer=create_sqlite_checkpointer(tmp_path / "rej.sqlite"),
    )
    cfg = {"configurable": {"thread_id": "coding-reject"}}

    paused = graph.invoke(
        {"user_input": "Write mod.py", "workspace_root": str(workspace)},
        config=cfg,
    )
    assert "__interrupt__" in paused

    cancelled = graph.invoke(
        Command(resume={"approved": False, "reason": "Use numpy instead"}),
        config=cfg,
    )
    assert "Execution cancelled: Use numpy instead" in cancelled["answer"]
    assert exec_log == ["list"]
    assert not (workspace / "src/mod.py").exists()


def test_coding_subgraph_bounded_repair_loop_recovers_and_stops_at_max_repairs(
    tmp_path: Path,
) -> None:
    # 1) Fails twice, succeeds on repair #2 (within max_repairs=2)
    ws_recover = tmp_path / "recover"
    ws_recover.mkdir()
    exec_log: list[str] = []
    registry, dispatcher = _make_coding_tools(
        ws_recover,
        [
            _PytestOutput(passed=False, total=1, passed_count=0, failed_count=1, output="AssertionError 1"),
            _PytestOutput(passed=False, total=1, passed_count=0, failed_count=1, output="AssertionError 2"),
            _PytestOutput(passed=True, total=1, passed_count=1, failed_count=0, output="1 passed"),
        ],
        exec_log,
    )
    client = _ScriptedCodingClient(
        [
            ImplementationPlan(summary="Plan"),
            CodeGenerationOutput(files=[ProposedFilePatch(path="a.py", content="v1")]),
            CodeGenerationOutput(files=[ProposedFilePatch(path="a.py", content="v2")]),
            CodeGenerationOutput(files=[ProposedFilePatch(path="a.py", content="v3")]),
        ]
    )
    graph = build_coding_subgraph(
        client,
        dispatcher=dispatcher,
        registry=registry,
        checkpointer=create_sqlite_checkpointer(tmp_path / "recover.sqlite"),
    )
    cfg = {"configurable": {"thread_id": "repair-ok"}}

    state = graph.invoke(
        {"user_input": "Fix a.py", "workspace_root": str(ws_recover), "max_repairs": 2},
        config=cfg,
    )
    assert "__interrupt__" in state
    state = graph.invoke(Command(resume=True), config=cfg)
    assert state["repair_count"] == 1
    assert "__interrupt__" in state
    state = graph.invoke(Command(resume=True), config=cfg)
    assert state["repair_count"] == 2
    assert "__interrupt__" in state
    state = graph.invoke(Command(resume=True), config=cfg)
    assert "__interrupt__" not in state
    assert state["verification_report"]["passed"] is True
    assert (ws_recover / "a.py").read_text(encoding="utf-8") == "v3"
    # Verify repair prompt included previous failure output
    assert "AssertionError 2" in client.prompts[-1][1]

    # 2) Fails all 3 attempts (initial + 2 repairs) -> halts cleanly without infinite loop
    ws_fail = tmp_path / "fail"
    ws_fail.mkdir()
    reg_fail, disp_fail = _make_coding_tools(
        ws_fail,
        [
            _PytestOutput(passed=False, total=1, passed_count=0, failed_count=1, output="err0"),
            _PytestOutput(passed=False, total=1, passed_count=0, failed_count=1, output="err1"),
            _PytestOutput(passed=False, total=1, passed_count=0, failed_count=1, output="err2"),
        ],
        [],
    )
    fail_client = _ScriptedCodingClient(
        [
            ImplementationPlan(summary="Plan"),
            CodeGenerationOutput(files=[ProposedFilePatch(path="a.py", content="v1")]),
            CodeGenerationOutput(files=[ProposedFilePatch(path="a.py", content="v2")]),
            CodeGenerationOutput(files=[ProposedFilePatch(path="a.py", content="v3")]),
        ]
    )
    bus = EventBus()
    events: list[AthenaEvent] = []
    bus.subscribe(events.append)
    fail_graph = build_coding_subgraph(
        fail_client,
        dispatcher=disp_fail,
        registry=reg_fail,
        event_bus=bus,
        checkpointer=create_sqlite_checkpointer(tmp_path / "fail.sqlite"),
    )
    fail_cfg = {"configurable": {"thread_id": "repair-exhausted"}}

    s = fail_graph.invoke(
        {"user_input": "Failing code", "workspace_root": str(ws_fail), "max_repairs": 2},
        config=fail_cfg,
    )
    for _ in range(3):
        assert "__interrupt__" in s
        s = fail_graph.invoke(Command(resume=True), config=fail_cfg)

    assert "__interrupt__" not in s
    assert s["repair_count"] == 3
    assert "Verification failed after 3 repair attempt(s)" in s["answer"]
    assert events[-1].event_type == EventType.AGENT_FAILED


def test_coding_subgraph_normalizes_root_and_src_paths_in_structured_workspace(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "structured"
    (workspace / "source").mkdir(parents=True)
    (workspace / "tests").mkdir(parents=True)
    exec_log: list[str] = []
    registry, dispatcher = _make_coding_tools(
        workspace,
        [_PytestOutput(passed=True, total=1, passed_count=1, failed_count=0, output="1 passed")],
        exec_log,
    )
    client = _ScriptedCodingClient(
        [
            ImplementationPlan(summary="DAG shortest paths"),
            CodeGenerationOutput(
                files=[
                    ProposedFilePatch(path="dag_shortest_paths.py", content="def shortest_paths(): pass"),
                    ProposedFilePatch(path="src/helpers.py", content="def helper(): pass"),
                    ProposedFilePatch(path="test_dag.py", content="def test_it(): pass", is_test=True),
                ]
            ),
        ]
    )
    graph = build_coding_subgraph(
        client,
        dispatcher=dispatcher,
        registry=registry,
        checkpointer=create_sqlite_checkpointer(tmp_path / "norm.sqlite"),
    )
    cfg = {"configurable": {"thread_id": "coding-normalize"}}

    paused = graph.invoke(
        {"user_input": "Implement DAG shortest paths", "workspace_root": str(workspace)},
        config=cfg,
    )
    assert "__interrupt__" in paused
    proposed_paths = [p["path"] for p in paused["__interrupt__"][0].value["proposed_files"]]
    assert proposed_paths == [
        "source/dag_shortest_paths.py",
        "source/helpers.py",
        "tests/test_dag.py",
    ]

    resumed = graph.invoke(Command(resume=True), config=cfg)
    assert resumed["verification_report"]["passed"] is True
    assert (workspace / "source/dag_shortest_paths.py").exists()
    assert (workspace / "source/helpers.py").exists()
    assert (workspace / "tests/test_dag.py").exists()


def test_coding_subgraph_runs_example_script_and_collects_stdout_and_plots(
    tmp_path: Path,
) -> None:
    class _PytestArgsInput(BaseModel):
        paths: list[str] = []
        extra_args: list[str] = []

    class _PytestArgsOutput(BaseModel):
        passed: bool
        total: int
        passed_count: int
        failed_count: int
        output: str = ""
        artifacts: list[dict[str, Any]] = []
        error: str | None = None

    class _ScriptInput(BaseModel):
        script_path: str

    class _ScriptOutput(BaseModel):
        passed: bool
        stdout: str = ""
        stderr: str = ""
        artifacts: list[dict[str, Any]] = []
        error: str | None = None

    workspace = tmp_path / "run_script_ws"
    (workspace / "source").mkdir(parents=True)
    (workspace / "tests").mkdir(parents=True)
    captured_pytest_args: list[list[str]] = []
    ran_scripts: list[str] = []

    def write_handler(args: _WriteInput) -> _WriteOutput:
        target = workspace / args.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(args.content, encoding="utf-8")
        return _WriteOutput(written=args.path)

    def pytest_handler(args: _PytestArgsInput) -> _PytestArgsOutput:
        captured_pytest_args.append(list(args.extra_args))
        return _PytestArgsOutput(
            passed=True,
            total=1,
            passed_count=1,
            failed_count=0,
            output="1 passed in 0.01s",
        )

    def script_handler(args: _ScriptInput) -> _ScriptOutput:
        ran_scripts.append(args.script_path)
        return _ScriptOutput(
            passed=True,
            stdout="A: 0\nB: 3\nC: 5",
            artifacts=[{"path": "outputs/plots/dag.png", "artifact_type": "plot"}],
        )

    registry = ToolRegistry(
        [
            ToolDefinition(
                name="create_workspace_file",
                description="Write workspace file.",
                input_schema=_WriteInput,
                output_schema=_WriteOutput,
                handler=write_handler,
                permission=Permission.WRITE,
                requires_approval=True,
                path_fields=("path",),
            ),
            ToolDefinition(
                name="run_pytest",
                description="Run pytest.",
                input_schema=_PytestArgsInput,
                output_schema=_PytestArgsOutput,
                handler=pytest_handler,
                permission=Permission.EXECUTE,
                requires_approval=True,
            ),
            ToolDefinition(
                name="run_python_script",
                description="Run python script.",
                input_schema=_ScriptInput,
                output_schema=_ScriptOutput,
                handler=script_handler,
                permission=Permission.EXECUTE,
                requires_approval=True,
                path_fields=("script_path",),
            ),
        ]
    )
    client = _ScriptedCodingClient(
        [
            ImplementationPlan(summary="Run DAG example and plot"),
            CodeGenerationOutput(
                files=[
                    ProposedFilePatch(
                        path="source/example_dag.py",
                        content='def main():\n    print("A: 0")\nif __name__ == "__main__":\n    main()\n',
                    ),
                    ProposedFilePatch(
                        path="tests/test_example_dag.py",
                        content="def test_ok(): pass",
                        is_test=True,
                    ),
                ]
            ),
        ]
    )
    graph = build_coding_subgraph(
        client,
        dispatcher=ToolDispatcher(registry=registry),
        registry=registry,
        checkpointer=create_sqlite_checkpointer(tmp_path / "script.sqlite"),
    )
    cfg = {"configurable": {"thread_id": "coding-run-script"}}

    paused = graph.invoke(
        {"user_input": "Run example DAG and plot", "workspace_root": str(workspace)},
        config=cfg,
    )
    assert "__interrupt__" in paused

    resumed = graph.invoke(Command(resume=True), config=cfg)
    assert captured_pytest_args == [["-rP"]]
    assert ran_scripts == ["source/example_dag.py"]
    assert resumed["verification_report"]["passed"] is True
    assert "A: 0" in resumed["verification_report"]["output"]
    assert any(a.get("path") == "outputs/plots/dag.png" for a in resumed["artifacts"])


def test_coding_subgraph_includes_existing_source_code_in_prompts(tmp_path: Path) -> None:
    workspace = tmp_path / "context_ws"
    (workspace / "source").mkdir(parents=True)
    (workspace / "tests").mkdir(parents=True)
    (workspace / "source" / "shortest_paths_dag.py").write_text(
        "def shortest_paths_dag(graph: dict[str, dict[str, float]], source: str) -> dict[str, float]:\n    return {source: 0}\n",
        encoding="utf-8",
    )

    registry, dispatcher = _make_coding_tools(
        workspace,
        [_PytestOutput(passed=True, total=1, passed_count=1, failed_count=0, output="1 passed")],
        [],
    )
    client = _ScriptedCodingClient(
        [
            ImplementationPlan(summary="Use existing signature"),
            CodeGenerationOutput(
                files=[
                    ProposedFilePatch(path="source/example.py", content="x = 1"),
                    ProposedFilePatch(path="tests/test_example.py", content="def test_x(): pass", is_test=True),
                ]
            ),
        ]
    )
    graph = build_coding_subgraph(
        client,
        dispatcher=dispatcher,
        registry=registry,
        checkpointer=create_sqlite_checkpointer(tmp_path / "ctx.sqlite"),
    )
    graph.invoke(
        {"user_input": "Use shortest_paths_dag", "workspace_root": str(workspace)},
        config={"configurable": {"thread_id": "ctx-1"}},
    )

    assert len(client.prompts) == 2
    assert "def shortest_paths_dag(graph: dict[str, dict[str, float]], source: str)" in client.prompts[0][1]
    assert "def shortest_paths_dag(graph: dict[str, dict[str, float]], source: str)" in client.prompts[1][1]


def test_proposed_file_patch_rejects_blank_path_and_infers_tests_prefix(tmp_path: Path) -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="blank"):
        ProposedFilePatch(path="   ", content="x = 1")

    workspace = tmp_path / "infer_ws"
    (workspace / "source").mkdir(parents=True)
    (workspace / "tests").mkdir(parents=True)

    registry, dispatcher = _make_coding_tools(
        workspace,
        [_PytestOutput(passed=True, total=1, passed_count=1, failed_count=0, output="1 passed")],
        [],
    )
    client = _ScriptedCodingClient(
        [
            ImplementationPlan(summary="Infer is_test"),
            CodeGenerationOutput(
                files=[
                    ProposedFilePatch(path="tests/test_auto.py", content="def test_ok(): pass", is_test=False),
                ]
            ),
        ]
    )
    graph = build_coding_subgraph(
        client,
        dispatcher=dispatcher,
        registry=registry,
        checkpointer=create_sqlite_checkpointer(tmp_path / "infer.sqlite"),
    )
    cfg = {"configurable": {"thread_id": "infer-1"}}
    graph.invoke({"user_input": "Add test", "workspace_root": str(workspace)}, config=cfg)
    resumed = graph.invoke(Command(resume={"approved": True}), config=cfg)

    assert resumed["verification_report"]["passed"] is True
    assert resumed["proposed_files"][0]["is_test"] is True
    pytest_traces = [t for t in resumed["traces"] if t["tool_name"] == "run_pytest"]
    assert pytest_traces[-1]["arguments"]["paths"] == ["tests/test_auto.py"]
