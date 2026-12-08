from datetime import datetime, timezone
import difflib
from pathlib import Path
import re
import tomllib
from typing import Any

from pydantic import BaseModel, Field

from athena.core.harness.errors import PolicyDeniedError, ToolError

PROJECT_SUBDIRS: tuple[str, ...] = (
    "paper",
    "source",
    "tests",
    "experiments",
    "environments",
    "outputs",
    "artifacts",
)

_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def validate_project_id(project_id: str) -> str:
    """Validate that project_id is a safe directory slug."""
    if not _PROJECT_ID_RE.match(project_id):
        raise ValueError(
            "project_id must match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ "
            f"(got {project_id!r})."
        )
    return project_id


def resolve_workspace_path(workspace_root: Path, relative_path: str | Path) -> Path:
    """Resolve relative_path inside workspace_root or raise PolicyDeniedError on escape."""
    raw_str = str(relative_path)
    if not raw_str.strip() or "\x00" in raw_str:
        raise PolicyDeniedError(f"Invalid workspace path: {raw_str!r}.")

    resolved_root = workspace_root.resolve()
    candidate = (resolved_root / Path(raw_str)).resolve()
    if not candidate.is_relative_to(resolved_root):
        raise PolicyDeniedError(
            f"Path '{raw_str}' escapes workspace root '{resolved_root}'."
        )
    return candidate


def build_unified_diff(path: str, old_content: str, new_content: str) -> str:
    """Build a unified diff string comparing old_content and new_content."""
    old_lines = old_content.splitlines(keepends=True)
    new_lines = new_content.splitlines(keepends=True)
    diff_lines = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
    )
    return "".join(diff_lines)


def _toml_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


class ProjectMetadata(BaseModel):
    """Metadata persisted in a paper project's project.toml."""

    project_id: str
    name: str
    paper_title: str = ""
    paper_filename: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def to_toml(self) -> str:
        """Serialize metadata to deterministic TOML text."""
        return (
            "[project]\n"
            f"project_id = {_toml_quote(self.project_id)}\n"
            f"name = {_toml_quote(self.name)}\n"
            f"paper_title = {_toml_quote(self.paper_title)}\n"
            f"paper_filename = {_toml_quote(self.paper_filename)}\n"
            f"created_at = {_toml_quote(self.created_at.isoformat())}\n"
        )


class ProjectWorkspace(BaseModel):
    """Isolated paper-project directory layout and path resolver."""

    project_id: str
    root: Path
    metadata: ProjectMetadata

    @property
    def paper_dir(self) -> Path:
        return self.root / "paper"

    @property
    def source_dir(self) -> Path:
        return self.root / "source"

    @property
    def tests_dir(self) -> Path:
        return self.root / "tests"

    @property
    def experiments_dir(self) -> Path:
        return self.root / "experiments"

    @property
    def environments_dir(self) -> Path:
        return self.root / "environments"

    @property
    def outputs_dir(self) -> Path:
        return self.root / "outputs"

    @property
    def artifacts_dir(self) -> Path:
        return self.root / "artifacts"

    @property
    def project_toml_path(self) -> Path:
        return self.root / "project.toml"

    def resolve_path(self, relative_path: str | Path) -> Path:
        """Resolve a path strictly within this project's root directory."""
        return resolve_workspace_path(self.root, relative_path)


class ProjectWorkspaceManager:
    """Creates, loads, and lists isolated paper workspaces under athena_workspace/projects/."""

    def __init__(self, base_dir: str | Path = "athena_workspace") -> None:
        self._base_dir = Path(base_dir).resolve()
        self._projects_dir = self._base_dir / "projects"

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    @property
    def projects_dir(self) -> Path:
        return self._projects_dir

    def create_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        paper_title: str = "",
        paper_filename: str = "",
        exist_ok: bool = False,
    ) -> ProjectWorkspace:
        """Create a new paper project directory tree and project.toml."""
        slug = validate_project_id(project_id)
        project_root = resolve_workspace_path(self._projects_dir, slug)

        if project_root.exists() and not exist_ok:
            raise ToolError(f"Project '{slug}' already exists at '{project_root}'.")

        project_root.mkdir(parents=True, exist_ok=True)
        for subdir in PROJECT_SUBDIRS:
            (project_root / subdir).mkdir(parents=True, exist_ok=True)

        toml_path = project_root / "project.toml"
        if toml_path.exists() and exist_ok:
            return self.load_project(slug)

        metadata = ProjectMetadata(
            project_id=slug,
            name=name or slug,
            paper_title=paper_title,
            paper_filename=paper_filename,
        )
        toml_path.write_text(metadata.to_toml(), encoding="utf-8")
        return ProjectWorkspace(project_id=slug, root=project_root, metadata=metadata)

    def load_project(self, project_id: str) -> ProjectWorkspace:
        """Load an existing paper project and validate its project.toml."""
        slug = validate_project_id(project_id)
        project_root = resolve_workspace_path(self._projects_dir, slug)
        toml_path = project_root / "project.toml"
        if not project_root.is_dir() or not toml_path.is_file():
            raise ToolError(f"Project '{slug}' not found under '{self._projects_dir}'.")

        raw: dict[str, Any] = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        section = raw.get("project")
        if not isinstance(section, dict):
            raise ToolError(f"Invalid project.toml in '{project_root}': missing [project] table.")
        metadata = ProjectMetadata.model_validate(section)
        return ProjectWorkspace(project_id=slug, root=project_root, metadata=metadata)

    def get_or_create_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        paper_title: str = "",
        paper_filename: str = "",
    ) -> ProjectWorkspace:
        """Load an existing project or create it if absent."""
        return self.create_project(
            project_id,
            name=name,
            paper_title=paper_title,
            paper_filename=paper_filename,
            exist_ok=True,
        )

    def list_projects(self) -> list[ProjectWorkspace]:
        """Return all valid projects sorted by project_id."""
        if not self._projects_dir.exists():
            return []
        projects: list[ProjectWorkspace] = []
        for entry in sorted(self._projects_dir.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and (entry / "project.toml").is_file():
                projects.append(self.load_project(entry.name))
        return projects
