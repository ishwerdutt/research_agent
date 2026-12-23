from collections.abc import Sequence
import os
from pathlib import Path
import resource
import signal
import subprocess
import time

from athena.core.harness.errors import ToolError
from athena.sandbox.artifacts import ArtifactCollector
from athena.sandbox.environment import SandboxEnvironmentResolver
from athena.sandbox.isolation import SANDBOX_WORKSPACE, BwrapCommandBuilder
from athena.sandbox.result import ExecutionRequest, ExecutionResult
from athena.sandbox.workspace import resolve_workspace_path


class SandboxRunner:
    """Executes Python scripts and pytest inside an isolated bwrap Linux sandbox."""

    def __init__(
        self,
        *,
        command_builder: BwrapCommandBuilder | None = None,
        environment_resolver: SandboxEnvironmentResolver | None = None,
        artifact_collector: ArtifactCollector | None = None,
    ) -> None:
        self._builder = command_builder or BwrapCommandBuilder()
        self._env_resolver = environment_resolver or SandboxEnvironmentResolver()
        self._artifacts = artifact_collector or ArtifactCollector()

    def run(self, request: ExecutionRequest) -> ExecutionResult:
        """Run an ExecutionRequest inside bwrap with timeout and resource limits."""
        env = self._env_resolver.resolve(request.project_root)
        bwrap_cmd = self._builder.build(request, env)
        before_artifacts = self._artifacts.snapshot(request.project_root)
        started = time.monotonic()

        def _apply_limits() -> None:
            mem_bytes = request.memory_limit_mb * 1024 * 1024
            _, hard_as = resource.getrlimit(resource.RLIMIT_AS)
            if hard_as == resource.RLIM_INFINITY or mem_bytes <= hard_as:
                resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, hard_as))

            _, hard_cpu = resource.getrlimit(resource.RLIMIT_CPU)
            if hard_cpu == resource.RLIM_INFINITY or request.cpu_limit_seconds <= hard_cpu:
                resource.setrlimit(resource.RLIMIT_CPU, (request.cpu_limit_seconds, hard_cpu))

        proc = subprocess.Popen(
            bwrap_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            preexec_fn=_apply_limits,
        )

        timed_out = False
        error: str | None = None
        try:
            stdout, stderr = proc.communicate(timeout=request.timeout_seconds)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = proc.communicate()
            exit_code = -signal.SIGKILL
            error = f"Execution timed out after {request.timeout_seconds}s."

        duration = round(time.monotonic() - started, 4)
        artifacts = self._artifacts.collect(request.project_root, before_artifacts)
        return ExecutionResult(
            execution_id=request.execution_id,
            exit_code=exit_code,
            stdout=stdout or "",
            stderr=stderr or "",
            timed_out=timed_out,
            duration_seconds=duration,
            sandbox_backend="bwrap",
            command=bwrap_cmd,
            artifacts=artifacts,
            error=error,
        )

    def run_python_script(
        self,
        project_root: Path,
        *,
        script_path: str | None = None,
        inline_code: str | None = None,
        args: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        memory_limit_mb: int = 1536,
        allow_network: bool = False,
    ) -> ExecutionResult:
        """Execute a workspace Python script or inline snippet inside bwrap."""
        if bool(script_path) == bool(inline_code):
            raise ToolError("Provide exactly one of script_path or inline_code.")

        env = self._env_resolver.resolve(project_root)
        resolved_root = project_root.resolve()
        if script_path is not None:
            resolved_script = resolve_workspace_path(resolved_root, script_path)
            if not resolved_script.is_file():
                raise ToolError(f"Script '{script_path}' does not exist in workspace.")
            rel = resolved_script.relative_to(resolved_root).as_posix()
            cmd = [env.python_executable, f"{SANDBOX_WORKSPACE}/{rel}", *args]
        else:
            cmd = [env.python_executable, "-c", inline_code or "", *args]

        req = ExecutionRequest(
            project_root=resolved_root,
            command=cmd,
            timeout_seconds=timeout_seconds,
            memory_limit_mb=memory_limit_mb,
            cpu_limit_seconds=max(1, int(timeout_seconds)),
            allow_network=allow_network,
        )
        return self.run(req)

    def run_pytest(
        self,
        project_root: Path,
        *,
        paths: Sequence[str] = (),
        extra_args: Sequence[str] = (),
        timeout_seconds: float = 60.0,
        memory_limit_mb: int = 1536,
    ) -> ExecutionResult:
        """Execute pytest inside bwrap against workspace test paths."""
        env = self._env_resolver.resolve(project_root)
        resolved_root = project_root.resolve()

        target_args: list[str] = []
        if paths:
            for rel_path in paths:
                resolved_target = resolve_workspace_path(resolved_root, rel_path)
                rel = resolved_target.relative_to(resolved_root).as_posix()
                target_args.append(
                    SANDBOX_WORKSPACE if rel == "." else f"{SANDBOX_WORKSPACE}/{rel}"
                )
        elif (resolved_root / "tests").is_dir():
            target_args.append(f"{SANDBOX_WORKSPACE}/tests")
        else:
            target_args.append(SANDBOX_WORKSPACE)

        cmd = [
            env.python_executable,
            "-m",
            "pytest",
            "-o",
            "cache_dir=/tmp/.pytest_cache",
            *extra_args,
            "--",
            *target_args,
        ]
        req = ExecutionRequest(
            project_root=resolved_root,
            command=cmd,
            timeout_seconds=timeout_seconds,
            memory_limit_mb=memory_limit_mb,
            cpu_limit_seconds=max(1, int(timeout_seconds)),
            allow_network=False,
        )
        return self.run(req)
