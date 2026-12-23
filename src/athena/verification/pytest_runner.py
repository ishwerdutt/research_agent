from collections.abc import Sequence
import os
from pathlib import Path
from uuid import uuid4

from athena.core.harness.errors import PolicyDeniedError
from athena.sandbox.isolation import SANDBOX_WORKSPACE
from athena.sandbox.result import ExecutionResult
from athena.sandbox.runner import SandboxRunner
from athena.verification.report import VerificationReport, build_verification_report

_MAX_JUNIT_XML_BYTES = 5 * 1024 * 1024  # 5 MiB
_ALLOWED_PYTEST_FLAGS = frozenset(
    {
        "-q", "-v", "-vv", "-x", "-s", "-ra", "-rA", "-rP", "-rs", "-rf", "-rfE",
        "--lf", "--ff", "--maxfail", "--tb", "-k", "-m", "--no-header",
    }
)


def _validate_extra_args(extra_args: Sequence[str]) -> list[str]:
    validated: list[str] = []
    skip_next = False
    for arg in extra_args:
        if skip_next:
            skip_next = False
            validated.append(arg)
            continue
        if not arg.startswith("-"):
            raise PolicyDeniedError(
                f"Positional pytest extra_arg '{arg}' is not permitted; use 'paths'."
            )
        flag = arg.split("=", 1)[0]
        if flag not in _ALLOWED_PYTEST_FLAGS:
            raise PolicyDeniedError(
                f"Pytest flag '{flag}' is not permitted in verification runs."
            )
        if "=" not in arg and flag in {"--maxfail", "--tb", "-k", "-m"}:
            skip_next = True
        validated.append(arg)
    return validated


def _read_junit_xml_safe(path: Path) -> str | None:
    if path.is_symlink():
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None
    try:
        data = os.read(fd, _MAX_JUNIT_XML_BYTES + 1)
        if len(data) > _MAX_JUNIT_XML_BYTES:
            return None
        return data.decode("utf-8", errors="replace")
    finally:
        os.close(fd)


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

        safe_extra = _validate_extra_args(extra_args)
        # Put --junitxml last so user/model args cannot override the report target.
        pytest_args = [
            *safe_extra,
            f"--junitxml={SANDBOX_WORKSPACE}/{junit_rel}",
        ]
        execution = self._runner.run_pytest(
            resolved_root,
            paths=paths,
            extra_args=pytest_args,
            timeout_seconds=timeout_seconds,
            memory_limit_mb=memory_limit_mb,
        )

        junit_xml = _read_junit_xml_safe(junit_host_path)
        if not junit_host_path.is_symlink():
            junit_host_path.unlink(missing_ok=True)

        filtered_artifacts = [a for a in execution.artifacts if a.path != junit_rel]
        clean_execution = execution.model_copy(update={"artifacts": filtered_artifacts})
        report = build_verification_report(
            clean_execution,
            junit_xml=junit_xml,
            claims=claims,
        )
        return clean_execution, report
