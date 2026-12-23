import os
from pathlib import Path

from athena.core.harness.errors import PolicyDeniedError, ToolError
from athena.sandbox.environment import SANDBOX_VENV_MOUNT, SandboxEnvironment
from athena.sandbox.result import ExecutionRequest
from athena.sandbox.workspace import resolve_workspace_path

SANDBOX_WORKSPACE = "/workspace"
_ALLOWED_ENV_KEYS = frozenset(
    {
        "SEED",
        "PYTHONHASHSEED",
        "OPENBLAS_NUM_THREADS",
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "TQDM_DISABLE",
        "NO_COLOR",
        "TERM",
    }
)
_STRUCTURED_MARKERS = ("project.toml", "source", "tests", "experiments", "outputs")


class BwrapCommandBuilder:
    """Builds hardened /usr/bin/bwrap command lines for isolated Linux execution."""

    def __init__(self, bwrap_path: str = "/usr/bin/bwrap") -> None:
        self._bwrap_path = bwrap_path

    @property
    def bwrap_path(self) -> str:
        return self._bwrap_path

    def build(
        self,
        request: ExecutionRequest,
        environment: SandboxEnvironment,
    ) -> list[str]:
        """Construct the full bwrap argv list for an ExecutionRequest."""
        if not Path(self._bwrap_path).is_file():
            raise ToolError(f"Bubblewrap binary not found at '{self._bwrap_path}'.")
        if not request.command:
            raise ToolError("ExecutionRequest.command must be non-empty.")

        project_root = request.project_root.resolve()
        if not project_root.is_dir():
            raise ToolError(f"Project root directory does not exist: '{project_root}'.")

        resolved_cwd = resolve_workspace_path(project_root, request.working_dir)
        if not resolved_cwd.is_dir():
            raise ToolError(f"Working directory does not exist: '{request.working_dir}'.")

        cmd: list[str] = [self._bwrap_path]
        self._append_system_mounts(cmd)
        self._append_isolation_flags(cmd, allow_network=request.allow_network)
        self._append_venv_mounts(cmd, environment)
        self._append_workspace_mounts(cmd, project_root)
        self._append_clean_env(cmd, environment, request.env_vars)

        rel_cwd = resolved_cwd.relative_to(project_root).as_posix()
        sandbox_cwd = (
            SANDBOX_WORKSPACE if rel_cwd == "." else f"{SANDBOX_WORKSPACE}/{rel_cwd}"
        )
        cmd.extend(["--chdir", sandbox_cwd])
        cmd.extend(request.command)
        return cmd

    @staticmethod
    def _append_system_mounts(cmd: list[str]) -> None:
        cmd.extend(["--ro-bind", "/usr", "/usr"])
        for sys_path in ("/bin", "/lib", "/lib64"):
            p = Path(sys_path)
            if p.is_symlink():
                target = os.readlink(p).lstrip("/")
                cmd.extend(["--symlink", target, sys_path])
            elif p.is_dir():
                cmd.extend(["--ro-bind", sys_path, sys_path])
        cmd.extend(["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"])

    @staticmethod
    def _append_isolation_flags(cmd: list[str], *, allow_network: bool) -> None:
        cmd.extend(
            [
                "--unshare-pid",
                "--unshare-ipc",
                "--unshare-uts",
                "--new-session",
                "--die-with-parent",
                "--clearenv",
            ]
        )
        if not allow_network:
            cmd.append("--unshare-net")

    @staticmethod
    def _append_venv_mounts(cmd: list[str], environment: SandboxEnvironment) -> None:
        if environment.venv_root is not None:
            cmd.extend(["--ro-bind", str(environment.venv_root.resolve()), SANDBOX_VENV_MOUNT])
        for host_path, mount_path in environment.extra_ro_binds:
            cmd.extend(["--ro-bind", str(host_path.resolve()), mount_path])

    @staticmethod
    def _append_workspace_mounts(cmd: list[str], project_root: Path) -> None:
        is_structured = any((project_root / name).exists() for name in _STRUCTURED_MARKERS)
        if is_structured:
            cmd.extend(["--tmpfs", SANDBOX_WORKSPACE])
            paper_dir = project_root / "paper"
            if paper_dir.is_dir():
                cmd.extend(["--ro-bind", str(paper_dir), f"{SANDBOX_WORKSPACE}/paper"])
            for subdir in (
                "source",
                "tests",
                "experiments",
                "outputs",
                "artifacts",
            ):
                sub_path = project_root / subdir
                if sub_path.is_dir():
                    cmd.extend(["--bind", str(sub_path), f"{SANDBOX_WORKSPACE}/{subdir}"])
            envs_dir = project_root / "environments"
            if envs_dir.is_dir():
                cmd.extend(["--ro-bind", str(envs_dir), f"{SANDBOX_WORKSPACE}/environments"])
            outputs_dir = project_root / "outputs"
            if outputs_dir.is_dir():
                for protected in sorted(outputs_dir.iterdir(), key=lambda p: p.name):
                    if protected.is_symlink():
                        continue
                    if protected.is_dir() and protected.name.startswith("execution_"):
                        cmd.extend(
                            ["--ro-bind", str(protected), f"{SANDBOX_WORKSPACE}/outputs/{protected.name}"]
                        )
                    elif protected.is_file() and (
                        protected.name.startswith("evidence.sqlite")
                        or protected.name.startswith("checkpoints.sqlite")
                    ):
                        cmd.extend(
                            ["--ro-bind", "/dev/null", f"{SANDBOX_WORKSPACE}/outputs/{protected.name}"]
                        )
            for cfg_file in ("project.toml", "pyproject.toml"):
                cfg_path = project_root / cfg_file
                if cfg_path.is_file():
                    cmd.extend(["--ro-bind", str(cfg_path), f"{SANDBOX_WORKSPACE}/{cfg_file}"])
            return

        cmd.extend(["--bind", str(project_root), SANDBOX_WORKSPACE])
        for entry in sorted(project_root.rglob("*"), key=lambda p: p.as_posix()):
            if entry.is_symlink():
                continue
            rel = entry.relative_to(project_root).as_posix()
            if entry.is_file() and (
                entry.name == ".env"
                or entry.name.startswith(".env.")
                or rel == ".git/config"
            ):
                cmd.extend(["--ro-bind", "/dev/null", f"{SANDBOX_WORKSPACE}/{rel}"])

    @staticmethod
    def _append_clean_env(
        cmd: list[str],
        environment: SandboxEnvironment,
        extra_env: dict[str, str],
    ) -> None:
        path_val = (
            f"{SANDBOX_VENV_MOUNT}/bin:/usr/bin:/bin"
            if environment.venv_root is not None
            else "/usr/bin:/bin"
        )
        defaults = {
            "PATH": path_val,
            "HOME": "/tmp",
            "TMPDIR": "/tmp",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "PYTHONPATH": f"{SANDBOX_WORKSPACE}/source:{SANDBOX_WORKSPACE}",
            "ATHENA_WORKSPACE": SANDBOX_WORKSPACE,
            "MPLBACKEND": "Agg",
        }
        for key, value in defaults.items():
            cmd.extend(["--setenv", key, value])
        for key, value in sorted(extra_env.items()):
            if key not in _ALLOWED_ENV_KEYS or "\x00" in key or "\x00" in value:
                raise PolicyDeniedError(f"Sandbox environment variable '{key}' is not permitted.")
            cmd.extend(["--setenv", key, value])
