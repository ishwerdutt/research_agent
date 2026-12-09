import io
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pymupdf
from pydantic import BaseModel

from athena.core.messages import HarnessMessage, ModelResponse
from athena.desktop.services.agent_service import AgentService
from athena.engine import ENGINE_PROTOCOL_VERSION, EngineServer
from athena.graph import (
    CodeGenerationOutput,
    ImplementationPlan,
    ProposedFilePatch,
    SupervisorClassification,
)
from athena.sandbox.isolation import SANDBOX_WORKSPACE
from athena.sandbox.result import ExecutionRequest, ExecutionResult
from athena.sandbox.runner import SandboxRunner

_DUMMY_IMPL = (
    "def add_one(x: int) -> int:\n"
    "    return x + 1\n"
)

_DUMMY_TEST = (
    "from sample_mod import add_one\n\n"
    "def test_add_one():\n"
    "    assert add_one(2) == 3\n"
)


class _FakeEngineModelClient:
    def __init__(self) -> None:
        self._responses: list[BaseModel] = [
            SupervisorClassification(route="coding", topic="Sample"),
            ImplementationPlan(summary="Implement sample", steps=["Write sample_mod.py"]),
            CodeGenerationOutput(
                files=[
                    ProposedFilePatch(path="source/sample_mod.py", content=_DUMMY_IMPL),
                    ProposedFilePatch(path="tests/test_sample_mod.py", content=_DUMMY_TEST, is_test=True),
                ]
            ),
        ]

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        raise AssertionError("Unexpected generate() call")

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        item = self._responses.pop(0)
        assert isinstance(item, output_schema)
        return item


def _make_sample_pdf(pdf_path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "1 Sample Algorithm", fontsize=14)
    page.insert_text((72, 100), "add_one(x) returns x + 1.", fontsize=10)
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def _run_server_commands(
    service: AgentService,
    requests: list[dict[str, Any] | str],
) -> list[dict[str, Any]]:
    raw_lines = [
        req if isinstance(req, str) else json.dumps(req)
        for req in requests
    ]
    input_stream = io.StringIO("\n".join(raw_lines) + "\n")
    output_stream = io.StringIO()
    server = EngineServer(
        service,
        input_stream=input_stream,
        output_stream=output_stream,
        emit_ready=True,
    )
    exit_code = server.serve()
    assert exit_code == 0
    return [json.loads(line) for line in output_stream.getvalue().splitlines() if line.strip()]


def test_engine_lifecycle_projects_and_error_handling(tmp_path: Path) -> None:
    service = AgentService(workspace_base_dir=tmp_path, model_client=_FakeEngineModelClient())
    pdf_path = _make_sample_pdf(tmp_path / "sample.pdf")

    frames = _run_server_commands(
        service,
        [
            {"id": "1", "method": "ping"},
            {"id": "2", "method": "create_project", "params": {"project_id": "demo-paper", "name": "Demo"}},
            {"id": "3", "method": "list_projects"},
            {"id": "4", "method": "ingest_paper", "params": {"project_id": "demo-paper", "pdf_path": str(pdf_path)}},
            {"id": "4b", "method": "list_papers", "params": {"project_id": "demo-paper"}},
            {"id": "4c", "method": "search_papers", "params": {"project_id": "demo-paper", "query": "add_one"}},
            {"id": "4d", "method": "list_executions", "params": {"project_id": "demo-paper"}},
            {"id": "5", "method": "load_project", "params": {"project_id": "missing-project"}},
            "{not valid json",
            {"id": "6", "method": "unknown_method"},
            {"id": "7", "method": "shutdown"},
        ],
    )

    assert frames[0]["type"] == "ready"
    assert frames[0]["version"] == ENGINE_PROTOCOL_VERSION

    by_id = {f["id"]: f for f in frames if f["type"] == "response"}
    assert by_id["1"]["ok"] is True
    assert by_id["1"]["result"]["version"] == ENGINE_PROTOCOL_VERSION

    assert by_id["2"]["ok"] is True
    assert by_id["2"]["result"]["project"]["project_id"] == "demo-paper"

    assert by_id["3"]["ok"] is True
    assert [p["project_id"] for p in by_id["3"]["result"]["projects"]] == ["demo-paper"]

    assert by_id["4"]["ok"] is True
    assert by_id["4"]["result"]["paper"]["page_count"] == 1

    assert by_id["4b"]["ok"] is True
    assert len(by_id["4b"]["result"]["papers"]) == 1

    assert by_id["4c"]["ok"] is True
    assert len(by_id["4c"]["result"]["citations"]) >= 1

    assert by_id["4d"]["ok"] is True
    assert by_id["4d"]["result"]["executions"] == []

    assert by_id["5"]["ok"] is False
    assert by_id["5"]["error"]["code"] == "ToolError"

    invalid_frames = [f for f in frames if f["type"] == "response" and not f["ok"]]
    assert any(f["id"] == "unknown" and f["error"]["code"] == "invalid_request" for f in invalid_frames)
    assert by_id["6"]["ok"] is False
    assert by_id["6"]["error"]["code"] == "invalid_request"

    assert by_id["7"]["ok"] is True
    assert by_id["7"]["result"]["shutting_down"] is True


def test_engine_start_and_resume_streams_events_and_turns(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")

    def _run_without_bwrap(self: SandboxRunner, request: ExecutionRequest) -> ExecutionResult:
        cmd = [
            sys.executable if idx == 0 else arg.replace(SANDBOX_WORKSPACE, str(request.project_root))
            for idx, arg in enumerate(request.command)
        ]
        env = os.environ.copy()
        env["ATHENA_WORKSPACE"] = str(request.project_root)
        env["PYTHONPATH"] = f"{request.project_root / 'source'}:{request.project_root}"
        before = self._artifacts.snapshot(request.project_root)
        proc = subprocess.run(
            cmd,
            cwd=request.project_root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return ExecutionResult(
            execution_id=request.execution_id,
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            sandbox_backend="local-test",
            command=cmd,
            artifacts=self._artifacts.collect(request.project_root, before),
        )

    monkeypatch.setattr(SandboxRunner, "run", _run_without_bwrap)

    service = AgentService(workspace_base_dir=tmp_path, model_client=_FakeEngineModelClient())
    service.create_project("demo-paper", name="Demo")

    start_frames = _run_server_commands(
        service,
        [
            {
                "id": "start-1",
                "method": "start_task",
                "params": {
                    "project_id": "demo-paper",
                    "user_input": "Implement add_one",
                    "thread_id": "thread-1",
                },
            }
        ],
    )
    start_resp = next(f for f in start_frames if f["type"] == "response" and f["id"] == "start-1")
    assert start_resp["ok"] is True
    turn_1 = start_resp["result"]["turn"]
    assert turn_1["thread_id"] == "thread-1"
    assert turn_1["status"] == "awaiting_approval"
    assert turn_1["interrupt_payload"]["type"] == "coding_execution_approval"

    resume_frames = _run_server_commands(
        service,
        [
            {
                "id": "resume-1",
                "method": "resume_task",
                "params": {
                    "project_id": "demo-paper",
                    "thread_id": "thread-1",
                    "resume_value": {"approved": True},
                },
            }
        ],
    )
    event_frames = [f for f in resume_frames if f["type"] == "event"]
    assert event_frames, "Expected EventBus frames streamed during resume_task"
    event_types = [f["event"]["event_type"] for f in event_frames]
    assert "verification_completed" in event_types

    resume_resp = next(f for f in resume_frames if f["type"] == "response" and f["id"] == "resume-1")
    assert resume_resp["ok"] is True, resume_resp.get("error")
    turn_2 = resume_resp["result"]["turn"]
    assert turn_2["status"] == "completed"
    assert turn_2["verification_report"]["passed"] is True
    assert turn_2["evidence_record"] is not None


def test_engine_subprocess_stdio_and_stdout_isolation(tmp_path: Path) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "athena.engine", "--workspace", str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None and proc.stdout is not None

    commands = [
        {"id": "sub-1", "method": "ping"},
        {"id": "sub-2", "method": "create_project", "params": {"project_id": "rust-host-test"}},
        {"id": "sub-3", "method": "list_projects"},
        {"id": "sub-4", "method": "shutdown"},
    ]
    stdout_data, stderr_data = proc.communicate(
        input="\n".join(json.dumps(c) for c in commands) + "\n",
        timeout=20,
    )
    assert proc.returncode == 0, stderr_data

    frames = [json.loads(line) for line in stdout_data.splitlines() if line.strip()]
    assert frames[0]["type"] == "ready"
    responses = {f["id"]: f for f in frames if f["type"] == "response"}
    assert responses["sub-1"]["ok"] is True
    assert responses["sub-2"]["result"]["project"]["project_id"] == "rust-host-test"
    assert [p["project_id"] for p in responses["sub-3"]["result"]["projects"]] == ["rust-host-test"]
    assert responses["sub-4"]["result"]["shutting_down"] is True
