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
