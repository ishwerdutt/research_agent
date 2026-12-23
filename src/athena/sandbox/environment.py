from pathlib import Path
import sys

from pydantic import BaseModel, Field

from athena.core.harness.errors import ToolError
from athena.sandbox.workspace import resolve_workspace_path

SANDBOX_VENV_MOUNT = "/venv"


class SandboxEnvironment(BaseModel):
    """Resolved Python runtime mounted into the bwrap sandbox."""

    venv_root: Path | None = None
    python_executable: str
    extra_ro_binds: list[tuple[Path, str]] = Field(default_factory=list)


class SandboxEnvironmentResolver:
    """Resolves a read-only Python/venv environment for sandboxed execution."""

    def __init__(self, fallback_venv_root: Path | None = None) -> None:
        self._fallback_venv_root = fallback_venv_root

    def resolve(
        self,
        project_root: Path,
        *,
        environment_name: str | None = None,
    ) -> SandboxEnvironment:
        """Select project venv if present, otherwise active/fallback venv or system python."""
        resolved_project = project_root.resolve()

        if environment_name:
            envs_root = (resolved_project / "environments").resolve()
            env_dir = resolve_workspace_path(
                resolved_project, Path("environments") / environment_name
            )
            if not env_dir.is_relative_to(envs_root) or env_dir == envs_root:
                raise ToolError(
                    f"Invalid environment name '{environment_name}': escapes environments/."
                )
            if not (env_dir / "bin" / "python").exists():
                raise ToolError(
                    f"Project environment '{environment_name}' not found in '{env_dir}'."
                )
            return SandboxEnvironment(
                venv_root=env_dir,
                python_executable=f"{SANDBOX_VENV_MOUNT}/bin/python",
            )

        default_proj_env = resolved_project / "environments" / "default"
        if (default_proj_env / "bin" / "python").exists():
            return SandboxEnvironment(
                venv_root=default_proj_env,
                python_executable=f"{SANDBOX_VENV_MOUNT}/bin/python",
            )

        if self._fallback_venv_root is not None:
            fb = self._fallback_venv_root.resolve()
            if (fb / "bin" / "python").exists():
                return SandboxEnvironment(
                    venv_root=fb,
                    python_executable=f"{SANDBOX_VENV_MOUNT}/bin/python",
                )

        if Path(sys.prefix) != Path(sys.base_prefix):
            active_venv = Path(sys.prefix).resolve()
            if (active_venv / "bin" / "python").exists():
                return SandboxEnvironment(
                    venv_root=active_venv,
                    python_executable=f"{SANDBOX_VENV_MOUNT}/bin/python",
                )

        return SandboxEnvironment(
            venv_root=None,
            python_executable="/usr/bin/python3",
        )
