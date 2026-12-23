from pathlib import Path

from pydantic import BaseModel, Field

from athena.core.harness.errors import ToolError
from athena.sandbox.workspace import build_unified_diff, resolve_workspace_path
from athena.tools.base import Permission, ToolDefinition
from athena.tools.registry import ToolRegistry

_SKIPPED_DIR_NAMES = frozenset({".git", "__pycache__", ".pytest_cache", ".venv", "venv", "environments"})
_PROTECTED_ROOT_DIRS = frozenset({"paper", "environments"})
_PROTECTED_FILES = frozenset({"project.toml", "pyproject.toml"})


def _ensure_writable_workspace_path(resolved_root: Path, raw_path: str) -> Path:
    target = resolve_workspace_path(resolved_root, raw_path)
    rel = target.relative_to(resolved_root)
    if rel.parts and rel.parts[0] in _PROTECTED_ROOT_DIRS:
        raise ToolError(f"Path '{raw_path}' is read-only and cannot be modified.")
    if rel.as_posix() in _PROTECTED_FILES:
        raise ToolError(f"Path '{raw_path}' is protected metadata and cannot be modified.")
    if len(rel.parts) >= 2 and rel.parts[0] == "outputs" and rel.parts[1].startswith("execution_"):
        raise ToolError(f"Path '{raw_path}' is inside an immutable evidence bundle.")
    if target.name.lower().endswith(
        (".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal")
    ):
        raise ToolError(f"SQLite file '{raw_path}' cannot be modified directly.")
    return target


class ListWorkspaceFilesInput(BaseModel):
    path: str = Field(default=".", description="Workspace-relative directory path to list.")
    include_hidden: bool = Field(default=False, description="Include dotfiles and hidden directories.")


class ListWorkspaceFilesOutput(BaseModel):
    files: list[str]
    total: int


class ReadWorkspaceFileInput(BaseModel):
    path: str = Field(description="Workspace-relative file path to read.")
    start_line: int | None = Field(default=None, ge=1, description="Optional 1-indexed start line.")
    end_line: int | None = Field(default=None, ge=1, description="Optional 1-indexed end line.")


class ReadWorkspaceFileOutput(BaseModel):
    path: str
    content: str
    line_count: int


class CreateWorkspaceFileInput(BaseModel):
    path: str = Field(description="Workspace-relative path for the file to create.")
    content: str = Field(description="Full UTF-8 file content to write.")
    overwrite: bool = Field(default=False, description="Allow overwriting an existing file.")


class CreateWorkspaceFileOutput(BaseModel):
    path: str
    created: bool
    overwritten: bool
    bytes_written: int
    diff: str


class InspectFileDiffInput(BaseModel):
    path: str = Field(description="Workspace-relative file path to diff.")
    proposed_content: str | None = Field(
        default=None,
        description="Proposed full file content to compare against disk.",
    )
    search_text: str | None = Field(
        default=None,
        description="Exact existing snippet to replace when previewing a patch.",
    )
    replace_text: str | None = Field(
        default=None,
        description="Replacement snippet paired with search_text.",
    )
    replace_all: bool = Field(
        default=False,
        description="Replace all occurrences of search_text when previewing a patch.",
    )


class InspectFileDiffOutput(BaseModel):
    path: str
    exists: bool
    has_changes: bool
    diff: str


class ApplyFilePatchInput(BaseModel):
    path: str = Field(description="Workspace-relative file path to patch.")
    search_text: str | None = Field(
        default=None,
        description="Exact existing snippet to replace inside the file.",
    )
    replace_text: str | None = Field(
        default=None,
        description="Replacement snippet paired with search_text.",
    )
    new_content: str | None = Field(
        default=None,
        description="Full replacement content if not using search_text/replace_text.",
    )
    replace_all: bool = Field(
        default=False,
        description="Replace all occurrences of search_text (defaults to requiring a unique match).",
    )


class ApplyFilePatchOutput(BaseModel):
    path: str
    applied: bool
    replacements: int
    diff: str


def _apply_search_replace(
    current: str,
    *,
    path: str,
    search_text: str,
    replace_text: str,
    replace_all: bool,
) -> tuple[str, int]:
    if not search_text:
        raise ToolError("search_text must be non-empty when patching a file.")
    count = current.count(search_text)
    if count == 0:
        raise ToolError(f"Patch target text not found in '{path}'.")
    if count > 1 and not replace_all:
        raise ToolError(
            f"Patch target text matched {count} times in '{path}'; "
            "provide more context or set replace_all=True."
        )
    updated = (
        current.replace(search_text, replace_text)
        if replace_all
        else current.replace(search_text, replace_text, 1)
    )
    return updated, (count if replace_all else 1)


def _compute_target_content(
    *,
    path: str,
    current: str | None,
    proposed_content: str | None,
    search_text: str | None,
    replace_text: str | None,
    replace_all: bool,
) -> tuple[str, int]:
    if proposed_content is not None:
        if search_text is not None or replace_text is not None:
            raise ToolError("Provide either proposed/new content OR search_text/replace_text, not both.")
        return proposed_content, 1

    if search_text is not None and replace_text is not None:
        if current is None:
            raise ToolError(f"Cannot patch missing file '{path}'.")
        return _apply_search_replace(
            current,
            path=path,
            search_text=search_text,
            replace_text=replace_text,
            replace_all=replace_all,
        )

    raise ToolError("Provide either full content or both search_text and replace_text.")


def _read_existing_file(target: Path, rel_path: str) -> str:
    if not target.exists():
        raise ToolError(f"File '{rel_path}' does not exist.")
    if not target.is_file():
        raise ToolError(f"Path '{rel_path}' is not a regular file.")
    try:
        return target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ToolError(f"File '{rel_path}' is not valid UTF-8 text: {exc}") from exc


def create_workspace_tools(workspace_root: Path) -> list[ToolDefinition]:
    """Build the Day 5 workspace inspection, reading, diffing, and safe patch tools."""
    resolved_root = workspace_root.resolve()

    def list_workspace_files(args: ListWorkspaceFilesInput) -> ListWorkspaceFilesOutput:
        target = resolve_workspace_path(resolved_root, args.path)
        if not target.exists():
            raise ToolError(f"Directory '{args.path}' does not exist.")
        if not target.is_dir():
            raise ToolError(f"Path '{args.path}' is not a directory.")

        collected: list[str] = []
        for entry in target.rglob("*"):
            rel_parts = entry.relative_to(resolved_root).parts
            if any(part in _SKIPPED_DIR_NAMES for part in rel_parts):
                continue
            if not args.include_hidden and any(part.startswith(".") for part in rel_parts):
                continue
            if entry.is_file():
                collected.append(entry.relative_to(resolved_root).as_posix())

        collected.sort()
        return ListWorkspaceFilesOutput(files=collected, total=len(collected))

    def read_workspace_file(args: ReadWorkspaceFileInput) -> ReadWorkspaceFileOutput:
        target = resolve_workspace_path(resolved_root, args.path)
        content = _read_existing_file(target, args.path)
        lines = content.splitlines()
        total_lines = len(lines)

        if args.start_line is not None or args.end_line is not None:
            start = (args.start_line or 1) - 1
            end = args.end_line if args.end_line is not None else total_lines
            if args.end_line is not None and start >= end:
                raise ToolError("start_line must be less than or equal to end_line.")
            selected = "\n".join(lines[start:end])
        else:
            selected = content

        rel = target.relative_to(resolved_root).as_posix()
        return ReadWorkspaceFileOutput(path=rel, content=selected, line_count=total_lines)

    def create_workspace_file(args: CreateWorkspaceFileInput) -> CreateWorkspaceFileOutput:
        target = _ensure_writable_workspace_path(resolved_root, args.path)
        existed = target.exists()
        if existed:
            if not target.is_file():
                raise ToolError(f"Path '{args.path}' exists and is not a file.")
            if not args.overwrite:
                raise ToolError(
                    f"File '{args.path}' already exists; pass overwrite=True or use apply_file_patch."
                )
            previous = _read_existing_file(target, args.path)
        else:
            previous = ""

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(args.content, encoding="utf-8")
        rel = target.relative_to(resolved_root).as_posix()
        diff = build_unified_diff(rel, previous, args.content)
        return CreateWorkspaceFileOutput(
            path=rel,
            created=not existed,
            overwritten=existed,
            bytes_written=len(args.content.encode("utf-8")),
            diff=diff,
        )

    def inspect_file_diff(args: InspectFileDiffInput) -> InspectFileDiffOutput:
        target = resolve_workspace_path(resolved_root, args.path)
        exists = target.exists()
        if exists and not target.is_file():
            raise ToolError(f"Path '{args.path}' exists and is not a file.")

        current = _read_existing_file(target, args.path) if exists else None
        proposed, _ = _compute_target_content(
            path=args.path,
            current=current,
            proposed_content=args.proposed_content,
            search_text=args.search_text,
            replace_text=args.replace_text,
            replace_all=args.replace_all,
        )
        rel = target.relative_to(resolved_root).as_posix()
        baseline = current or ""
        diff = build_unified_diff(rel, baseline, proposed)
        return InspectFileDiffOutput(
            path=rel,
            exists=exists,
            has_changes=baseline != proposed,
            diff=diff,
        )

    def apply_file_patch(args: ApplyFilePatchInput) -> ApplyFilePatchOutput:
        target = _ensure_writable_workspace_path(resolved_root, args.path)
        exists = target.exists()
        if exists and not target.is_file():
            raise ToolError(f"Path '{args.path}' exists and is not a file.")

        current = _read_existing_file(target, args.path) if exists else None
        updated, replacements = _compute_target_content(
            path=args.path,
            current=current,
            proposed_content=args.new_content,
            search_text=args.search_text,
            replace_text=args.replace_text,
            replace_all=args.replace_all,
        )
        if not exists and args.new_content is None:
            raise ToolError(f"Cannot patch missing file '{args.path}'.")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(updated, encoding="utf-8")
        rel = target.relative_to(resolved_root).as_posix()
        diff = build_unified_diff(rel, current or "", updated)
        return ApplyFilePatchOutput(
            path=rel,
            applied=True,
            replacements=replacements,
            diff=diff,
        )

    return [
        ToolDefinition(
            name="list_workspace_files",
            description="List files inside the active project workspace.",
            input_schema=ListWorkspaceFilesInput,
            output_schema=ListWorkspaceFilesOutput,
            handler=list_workspace_files,
            permission=Permission.READ,
            requires_approval=False,
            path_fields=("path",),
        ),
        ToolDefinition(
            name="read_workspace_file",
            description="Read a UTF-8 text file from the active project workspace.",
            input_schema=ReadWorkspaceFileInput,
            output_schema=ReadWorkspaceFileOutput,
            handler=read_workspace_file,
            permission=Permission.READ,
            requires_approval=False,
            path_fields=("path",),
        ),
        ToolDefinition(
            name="inspect_file_diff",
            description="Preview a unified diff for a proposed workspace file edit without writing to disk.",
            input_schema=InspectFileDiffInput,
            output_schema=InspectFileDiffOutput,
            handler=inspect_file_diff,
            permission=Permission.READ,
            requires_approval=False,
            path_fields=("path",),
        ),
        ToolDefinition(
            name="create_workspace_file",
            description="Create a new file inside the active project workspace (requires explicit approval).",
            input_schema=CreateWorkspaceFileInput,
            output_schema=CreateWorkspaceFileOutput,
            handler=create_workspace_file,
            permission=Permission.WRITE,
            requires_approval=True,
            path_fields=("path",),
        ),
        ToolDefinition(
            name="apply_file_patch",
            description="Apply a targeted non-destructive patch to a workspace file (requires explicit approval).",
            input_schema=ApplyFilePatchInput,
            output_schema=ApplyFilePatchOutput,
            handler=apply_file_patch,
            permission=Permission.WRITE,
            requires_approval=True,
            path_fields=("path",),
        ),
    ]


def register_workspace_tools(registry: ToolRegistry, workspace_root: Path) -> ToolRegistry:
    """Register all Day 5 workspace tools onto an existing ToolRegistry."""
    for tool in create_workspace_tools(workspace_root):
        registry.register(tool)
    return registry
