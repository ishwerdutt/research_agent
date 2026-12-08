from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field


class ExecutionRequest(BaseModel):
    """Specification for executing Python or pytest inside the bwrap sandbox."""

    execution_id: str = Field(default_factory=lambda: uuid4().hex)
    project_root: Path
    command: list[str]
    working_dir: str = "."
    timeout_seconds: float = Field(default=30.0, gt=0)
    memory_limit_mb: int = Field(default=1536, gt=0)
    cpu_limit_seconds: int = Field(default=30, gt=0)
    allow_network: bool = False
    env_vars: dict[str, str] = Field(default_factory=dict)


class ArtifactRecord(BaseModel):
    """Metadata for an artifact produced inside a sandboxed run."""

    path: str
    size_bytes: int
    sha256: str
    artifact_type: str = "file"


class ExecutionResult(BaseModel):
    """Structured outcome returned by SandboxRunner.run()."""

    execution_id: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_seconds: float = 0.0
    sandbox_backend: str = "bwrap"
    command: list[str] = Field(default_factory=list)
    artifacts: list[ArtifactRecord] = Field(default_factory=list)
    error: str | None = None
