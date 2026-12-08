from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

from athena.sandbox.isolation import SANDBOX_WORKSPACE
from athena.sandbox.result import ExecutionResult
from athena.sandbox.runner import SandboxRunner
from athena.verification.report import VerificationReport, build_verification_report


class PytestVerifier:
    """Runs pytest inside the bwrap sandbox with JUnit XML capture and VerificationReport output."""

    def __init__(self, runner: SandboxRunner | None = None) -> None:
        self._runner = runner or SandboxRunner()

    def verify(
        self,
        project_root: Path,
        *,
        paths: Sequence[str] = (),
        extra_args: Sequence[str] = (),
        claims: Sequence[str] = (),
        timeout_seconds: float = 60.0,
        memory_limit_mb: int = 1536,
    ) -> tuple[ExecutionResult, VerificationReport]:
        """Run pytest inside bwrap and return both ExecutionResult and VerificationReport."""
        resolved_root = project_root.resolve()
        probe_id = uuid4().hex[:12]
        if (resolved_root / "outputs").is_dir():
            junit_rel = f"outputs/_junit_{probe_id}.xml"
        else:
            junit_rel = f"_junit_{probe_id}.xml"
        junit_host_path = resolved_root / junit_rel

        pytest_args = [
            f"--junitxml={SANDBOX_WORKSPACE}/{junit_rel}",
            *extra_args,
        ]
        execution = self._runner.run_pytest(
            resolved_root,
            paths=paths,
            extra_args=pytest_args,
            timeout_seconds=timeout_seconds,
            memory_limit_mb=memory_limit_mb,
        )

        junit_xml: str | None = None
        if junit_host_path.is_file():
            junit_xml = junit_host_path.read_text(encoding="utf-8")
            junit_host_path.unlink(missing_ok=True)

        filtered_artifacts = [a for a in execution.artifacts if a.path != junit_rel]
        clean_execution = execution.model_copy(update={"artifacts": filtered_artifacts})
        report = build_verification_report(
            clean_execution,
            junit_xml=junit_xml,
            claims=claims,
        )
        return clean_execution, report
