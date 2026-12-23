import os
from pathlib import Path
import sys

import pytest

from athena.core.harness import (
    ApprovalRequiredError,
    PolicyContext,
    PolicyDeniedError,
    ToolDispatcher,
)
from athena.core.messages import ToolCallRequest
from athena.sandbox import (
    ArtifactCollector,
    BwrapCommandBuilder,
    ExecutionRequest,
    ProjectWorkspaceManager,
    SandboxEnvironmentResolver,
    SandboxRunner,
)
from athena.tools import ToolRegistry
from athena.tools.execution import register_execution_tools


def test_bwrap_command_builder_hardening_and_environment(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("bwrap-cmd-test")

    # Create a project-local environment under environments/default
    proj_env = ws.environments_dir / "default"
    (proj_env / "bin").mkdir(parents=True)
    (proj_env / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")

    resolver = SandboxEnvironmentResolver()
    env = resolver.resolve(ws.root)
    assert env.venv_root == proj_env.resolve()
    assert env.python_executable == "/venv/bin/python"

    builder = BwrapCommandBuilder()
    req = ExecutionRequest(
        project_root=ws.root,
        command=[env.python_executable, "-c", "print(1)"],
        working_dir="source",
    )
    argv = builder.build(req, env)

    assert argv[0] == "/usr/bin/bwrap"
    assert "--unshare-net" in argv
    assert "--unshare-pid" in argv
    assert "--die-with-parent" in argv
    assert "--clearenv" in argv
    assert "--ro-bind" in argv
    assert str(ws.paper_dir) in argv
    assert str(ws.source_dir) in argv
    assert str(proj_env.resolve()) in argv
    assert "--chdir" in argv
    assert argv[argv.index("--chdir") + 1] == "/workspace/source"

    # Reject working directory escape and dangerous env overrides
    with pytest.raises(PolicyDeniedError):
        builder.build(
            ExecutionRequest(
                project_root=ws.root,
                command=["/venv/bin/python", "-V"],
                working_dir="../../etc",
            ),
            env,
        )

    with pytest.raises(PolicyDeniedError):
        builder.build(
            ExecutionRequest(
                project_root=ws.root,
                command=["/venv/bin/python", "-V"],
                env_vars={"LD_PRELOAD": "/tmp/evil.so"},
            ),
            env,
        )


def test_artifact_collector_detects_new_and_updated_files(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("artifact-test")
    collector = ArtifactCollector()

    before = collector.snapshot(ws.root)
    (ws.outputs_dir / "heatmap.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (ws.artifacts_dir / "summary.json").write_text('{"ok": true}', encoding="utf-8")
    (ws.outputs_dir / "run.log").write_text("done\n", encoding="utf-8")
    # SQLite DBs, WAL/SHM sidecars, and prior execution_* bundles must be ignored
    (ws.outputs_dir / "checkpoints.sqlite").write_bytes(b"sqlite")
    (ws.outputs_dir / "checkpoints.sqlite-wal").write_bytes(b"wal")
    (ws.outputs_dir / "evidence.sqlite-shm").write_bytes(b"shm")
    exec_dir = ws.outputs_dir / "execution_prev123"
    exec_dir.mkdir()
    (exec_dir / "stdout.log").write_text("old\n", encoding="utf-8")

    collected = collector.collect(ws.root, before)
    by_path = {item.path: item for item in collected}
    assert set(by_path) == {
        "artifacts/summary.json",
        "outputs/heatmap.png",
        "outputs/run.log",
    }
    assert by_path["outputs/heatmap.png"].artifact_type == "plot"
    assert by_path["artifacts/summary.json"].artifact_type == "data"
    assert by_path["outputs/run.log"].artifact_type == "log"
    assert len(by_path["outputs/heatmap.png"].sha256) == 64


def test_execution_tools_require_approval_and_validate_paths(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("approval-exec-test")
    registry = register_execution_tools(ToolRegistry(), ws.root)
    dispatcher = ToolDispatcher(registry=registry)

    with pytest.raises(ApprovalRequiredError):
        dispatcher.dispatch(
            ToolCallRequest(
                call_id="exec_py",
                name="run_python_script",
                arguments={"inline_code": "print('hi')"},
            ),
            PolicyContext(workspace_root=ws.root),
        )

    with pytest.raises(ApprovalRequiredError):
        dispatcher.dispatch(
            ToolCallRequest(
                call_id="exec_pt",
                name="run_pytest",
                arguments={},
            ),
            PolicyContext(workspace_root=ws.root),
        )

    with pytest.raises(PolicyDeniedError):
        dispatcher.dispatch(
            ToolCallRequest(
                call_id="exec_escape",
                name="run_python_script",
                arguments={"script_path": "../../escape.py"},
            ),
            PolicyContext(
                workspace_root=ws.root,
                approved_call_ids=frozenset({"exec_escape"}),
            ),
        )


def test_real_bwrap_blocks_home_and_host_env(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("bwrap-isolation")

    host_home = Path.home()
    host_env_file = Path(__file__).resolve().parents[2] / ".env"

    script = (
        "import os\n"
        "from pathlib import Path\n"
        f"home_exists = Path({str(host_home)!r}).exists()\n"
        f"env_exists = Path({str(host_env_file)!r}).exists()\n"
        "has_openai = 'OPENAI_API_KEY' in os.environ\n"
        "print(f'home={home_exists}|env={env_exists}|key={has_openai}|cur_home={os.environ.get(\"HOME\")}')\n"
    )
    runner = SandboxRunner()
    res = runner.run_python_script(ws.root, inline_code=script, timeout_seconds=15.0)

    assert res.timed_out is False
    assert res.exit_code == 0, f"stderr: {res.stderr}"
    assert "home=False|env=False|key=False|cur_home=/tmp" in res.stdout


def test_real_bwrap_blocks_network_and_kills_infinite_loop_timeout(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("bwrap-net-timeout")
    runner = SandboxRunner()

    net_script = (
        "import socket\n"
        "try:\n"
        "    s = socket.create_connection(('1.1.1.1', 80), timeout=1.0)\n"
        "    s.close()\n"
        "    print('NETWORK_REACHABLE')\n"
        "except OSError as exc:\n"
        "    print(f'NETWORK_BLOCKED:{exc.errno}')\n"
    )
    net_res = runner.run_python_script(ws.root, inline_code=net_script, timeout_seconds=15.0)
    assert net_res.timed_out is False
    assert net_res.exit_code == 0, f"stderr: {net_res.stderr}"
    assert "NETWORK_BLOCKED:" in net_res.stdout
    assert "NETWORK_REACHABLE" not in net_res.stdout

    timeout_res = runner.run_python_script(
        ws.root,
        inline_code="import time\nwhile True:\n    time.sleep(0.05)\n",
        timeout_seconds=0.4,
    )
    assert timeout_res.timed_out is True
    assert timeout_res.exit_code == -9
    assert timeout_res.duration_seconds < 5.0


def test_real_bwrap_runs_pytest_tool_and_collects_artifacts(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("bwrap-pytest")

    (ws.source_dir / "math_ops.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (ws.tests_dir / "test_math_ops.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "from math_ops import add\n\n"
        "def test_add_and_write_artifact():\n"
        "    assert add(2, 3) == 5\n"
        "    out = Path(os.environ['ATHENA_WORKSPACE']) / 'outputs' / 'result.txt'\n"
        "    out.write_text('verified\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )

    registry = register_execution_tools(ToolRegistry(), ws.root)
    dispatcher = ToolDispatcher(registry=registry)

    res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="pytest_real_1",
            name="run_pytest",
            arguments={"extra_args": ["-q"]},
        ),
        PolicyContext(
            workspace_root=ws.root,
            approved_call_ids=frozenset({"pytest_real_1"}),
        ),
    )

    assert res.success is True
    assert res.output.passed is True
    assert res.output.passed_count == 1
    assert res.output.failed_count == 0
    assert (ws.outputs_dir / "result.txt").read_text(encoding="utf-8") == "verified\n"
    assert any(a["path"] == "outputs/result.txt" for a in res.output.artifacts)
