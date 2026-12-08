from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from athena.sandbox.runner import SandboxRunner
from athena.tools.base import Permission, ToolDefinition
from athena.tools.registry import ToolRegistry
from athena.verification.pytest_runner import PytestVerifier


class RunPythonScriptInput(BaseModel):
    script_path: str | None = Field(
        default=None,
        description="Workspace-relative path to a Python script to execute.",
    )
    inline_code: str | None = Field(
        default=None,
        description="Inline Python snippet to execute if script_path is not provided.",
    )
    args: list[str] = Field(default_factory=list, description="CLI arguments for the script.")
    timeout_seconds: float = Field(default=30.0, gt=0, le=300.0)
    memory_limit_mb: int = Field(default=1536, ge=128, le=8192)


class RunExecutionOutput(BaseModel):
    execution_id: str
    passed: bool
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_seconds: float
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None


class RunPytestInput(BaseModel):
    paths: list[str] = Field(
        default_factory=list,
        description="Optional workspace-relative test paths (defaults to tests/).",
    )
    extra_args: list[str] = Field(default_factory=list, description="Extra pytest CLI flags.")
    timeout_seconds: float = Field(default=60.0, gt=0, le=300.0)
    memory_limit_mb: int = Field(default=1536, ge=128, le=8192)


class PytestToolOutput(BaseModel):
    execution_id: str
    passed: bool
    total: int
    passed_count: int
    failed_count: int
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_seconds: float
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    verified_claims: list[str] = Field(default_factory=list)
    unverified_claims: list[str] = Field(default_factory=list)
    output: str = ""
    error: str | None = None


def create_execution_tools(
    workspace_root: Path,
    *,
    runner: SandboxRunner | None = None,
) -> list[ToolDefinition]:
    """Build approval-gated bwrap sandbox execution tools for a project workspace."""
    resolved_root = workspace_root.resolve()
    active_runner = runner or SandboxRunner()
    verifier = PytestVerifier(active_runner)

    def run_python_script(args: RunPythonScriptInput) -> RunExecutionOutput:
        result = active_runner.run_python_script(
            resolved_root,
            script_path=args.script_path,
            inline_code=args.inline_code,
            args=args.args,
            timeout_seconds=args.timeout_seconds,
            memory_limit_mb=args.memory_limit_mb,
            allow_network=False,
        )
        return RunExecutionOutput(
            execution_id=result.execution_id,
            passed=(result.exit_code == 0 and not result.timed_out),
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            timed_out=result.timed_out,
            duration_seconds=result.duration_seconds,
            artifacts=[a.model_dump(mode="json") for a in result.artifacts],
            error=result.error,
        )

    def run_pytest(args: RunPytestInput) -> PytestToolOutput:
        result, report = verifier.verify(
            resolved_root,
            paths=args.paths,
            extra_args=args.extra_args,
            timeout_seconds=args.timeout_seconds,
            memory_limit_mb=args.memory_limit_mb,
        )
        combined = f"{result.stdout}\n{result.stderr}".strip()
        return PytestToolOutput(
            execution_id=result.execution_id,
            passed=report.success,
            total=report.total,
            passed_count=report.passed,
            failed_count=report.failed,
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            timed_out=result.timed_out,
            duration_seconds=result.duration_seconds,
            artifacts=[a.model_dump(mode="json") for a in report.artifacts],
            verified_claims=report.verified_claims,
            unverified_claims=report.unverified_claims,
            output=combined,
            error=result.error,
        )

    return [
        ToolDefinition(
            name="run_python_script",
            description="Execute a Python script or snippet inside the isolated bwrap sandbox (requires explicit approval).",
            input_schema=RunPythonScriptInput,
            output_schema=RunExecutionOutput,
            handler=run_python_script,
            permission=Permission.EXECUTE,
            timeout_seconds=300.0,
            requires_approval=True,
            path_fields=("script_path",),
        ),
        ToolDefinition(
            name="run_pytest",
            description="Run pytest inside the isolated bwrap sandbox (requires explicit approval).",
            input_schema=RunPytestInput,
            output_schema=PytestToolOutput,
            handler=run_pytest,
            permission=Permission.EXECUTE,
            timeout_seconds=300.0,
            requires_approval=True,
            path_fields=("paths",),
        ),
    ]


def register_execution_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    *,
    runner: SandboxRunner | None = None,
) -> ToolRegistry:
    """Register Day 6 bwrap execution tools onto an existing ToolRegistry."""
    for tool in create_execution_tools(workspace_root, runner=runner):
        registry.register(tool)
    return registry
