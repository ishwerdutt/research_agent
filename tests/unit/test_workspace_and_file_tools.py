from pathlib import Path
import sys

import pytest

from athena.core.harness import (
    ApprovalRequiredError,
    PolicyContext,
    PolicyDeniedError,
    ToolDispatcher,
    ToolError,
)
from athena.core.messages import ToolCallRequest
from athena.sandbox import PROJECT_SUBDIRS, ProjectWorkspaceManager
from athena.tools import ToolRegistry
from athena.tools.workspace import register_workspace_tools


def test_project_workspace_manager_create_load_list_and_containment(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "athena_workspace")
    ws = manager.create_project(
        "attention-2017",
        name="Attention Is All You Need",
        paper_title="Attention Is All You Need",
        paper_filename="vaswani_2017.pdf",
    )

    assert ws.root == (tmp_path / "athena_workspace/projects/attention-2017").resolve()
    assert ws.project_toml_path.is_file()
    for subdir in PROJECT_SUBDIRS:
        assert (ws.root / subdir).is_dir()

    loaded = manager.load_project("attention-2017")
    assert loaded.metadata.paper_title == "Attention Is All You Need"
    assert loaded.metadata.paper_filename == "vaswani_2017.pdf"

    with pytest.raises(ToolError, match="already exists"):
        manager.create_project("attention-2017")

    same = manager.get_or_create_project("attention-2017", name="Ignored")
    assert same.metadata.name == "Attention Is All You Need"

    manager.create_project("resnet-2015", name="ResNet")
    assert [p.project_id for p in manager.list_projects()] == ["attention-2017", "resnet-2015"]

    for bad_id in ("", "../escape", "/abs", "a/b"):
        with pytest.raises(ValueError, match="project_id"):
            manager.create_project(bad_id)

    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    symlink = ws.source_dir / "leak.txt"
    symlink.symlink_to(outside)

    assert ws.resolve_path("source/attention.py") == (ws.source_dir / "attention.py").resolve()
    for bad_path in ("../outside.txt", "/etc/passwd", "source/leak.txt", "  ", "a\x00b"):
        with pytest.raises(PolicyDeniedError):
            ws.resolve_path(bad_path)


def test_workspace_tools_lifecycle_diffs_and_safety(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("transformer-study")
    (ws.root / ".hidden").write_text("ignored", encoding="utf-8")
    pycache = ws.source_dir / "__pycache__"
    pycache.mkdir()
    (pycache / "mod.pyc").write_bytes(b"pyc")

    registry = register_workspace_tools(ToolRegistry(), ws.root)
    dispatcher = ToolDispatcher(registry=registry)
    base_ctx = PolicyContext(workspace_root=ws.root)

    # 1. Creating a file requires explicit approval
    create_call = ToolCallRequest(
        call_id="c_create_1",
        name="create_workspace_file",
        arguments={
            "path": "source/attention.py",
            "content": "def scale(d_k: int) -> float:\n    return d_k ** 0.5\n",
        },
    )
    with pytest.raises(ApprovalRequiredError):
        dispatcher.dispatch(create_call, base_ctx)
    assert not (ws.source_dir / "attention.py").exists()

    # 2. Preview diff BEFORE writing (never writes to disk)
    diff_new = dispatcher.dispatch(
        ToolCallRequest(
            call_id="c_diff_1",
            name="inspect_file_diff",
            arguments={
                "path": "source/attention.py",
                "proposed_content": "def scale(d_k: int) -> float:\n    return d_k ** 0.5\n",
            },
        ),
        base_ctx,
    )
    assert diff_new.output.exists is False
    assert diff_new.output.has_changes is True
    assert "+def scale(d_k: int) -> float:" in diff_new.output.diff
    assert not (ws.source_dir / "attention.py").exists()

    # 3. Execute creation with approval
    created = dispatcher.dispatch(
        create_call,
        PolicyContext(workspace_root=ws.root, approved_call_ids=frozenset({"c_create_1"})),
    )
    assert created.output.created is True
    assert created.output.overwritten is False

    # Non-destructive default refuses overwriting existing file unless overwrite=True
    with pytest.raises(ToolError, match="already exists"):
        dispatcher.dispatch(
            ToolCallRequest(
                call_id="c_create_dup",
                name="create_workspace_file",
                arguments={"path": "source/attention.py", "content": "other"},
            ),
            PolicyContext(workspace_root=ws.root, approved_call_ids=frozenset({"c_create_dup"})),
        )

    # 4. List & read workspace files (with line slicing)
    listed = dispatcher.dispatch(
        ToolCallRequest(call_id="c_list", name="list_workspace_files", arguments={}),
        base_ctx,
    )
    assert "project.toml" in listed.output.files
    assert "source/attention.py" in listed.output.files
    assert ".hidden" not in listed.output.files
    assert "source/__pycache__/mod.pyc" not in listed.output.files

    read_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="c_read",
            name="read_workspace_file",
            arguments={"path": "source/attention.py", "start_line": 2, "end_line": 2},
        ),
        base_ctx,
    )
    assert read_res.output.content == "    return d_k ** 0.5"
    assert read_res.output.line_count == 2

    # 5. Preview targeted patch diff and apply patch with approval
    patch_diff = dispatcher.dispatch(
        ToolCallRequest(
            call_id="c_diff_2",
            name="inspect_file_diff",
            arguments={
                "path": "source/attention.py",
                "search_text": "return d_k ** 0.5",
                "replace_text": "return float(d_k) ** 0.5",
            },
        ),
        base_ctx,
    )
    assert patch_diff.output.exists is True
    assert "-    return d_k ** 0.5" in patch_diff.output.diff
    assert "+    return float(d_k) ** 0.5" in patch_diff.output.diff

    patch_call = ToolCallRequest(
        call_id="c_patch_1",
        name="apply_file_patch",
        arguments={
            "path": "source/attention.py",
            "search_text": "return d_k ** 0.5",
            "replace_text": "return float(d_k) ** 0.5",
        },
    )
    with pytest.raises(ApprovalRequiredError):
        dispatcher.dispatch(patch_call, base_ctx)

    patched = dispatcher.dispatch(
        patch_call,
        PolicyContext(workspace_root=ws.root, approved_call_ids=frozenset({"c_patch_1"})),
    )
    assert patched.output.applied is True
    assert patched.output.replacements == 1
    assert "float(d_k)" in (ws.source_dir / "attention.py").read_text(encoding="utf-8")


def test_workspace_tools_reject_ambiguous_patch_and_path_escape(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("safety-check")
    (ws.source_dir / "dup.py").write_text("x = 1\nx = 1\n", encoding="utf-8")

    registry = register_workspace_tools(ToolRegistry(), ws.root)
    dispatcher = ToolDispatcher(registry=registry)

    with pytest.raises(ToolError, match="matched 2 times"):
        dispatcher.dispatch(
            ToolCallRequest(
                call_id="p_ambig",
                name="apply_file_patch",
                arguments={"path": "source/dup.py", "search_text": "x = 1", "replace_text": "x = 2"},
            ),
            PolicyContext(workspace_root=ws.root, approved_call_ids=frozenset({"p_ambig"})),
        )

    all_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="p_all",
            name="apply_file_patch",
            arguments={
                "path": "source/dup.py",
                "search_text": "x = 1",
                "replace_text": "x = 2",
                "replace_all": True,
            },
        ),
        PolicyContext(workspace_root=ws.root, approved_call_ids=frozenset({"p_all"})),
    )
    assert all_res.output.replacements == 2

    with pytest.raises(PolicyDeniedError):
        dispatcher.dispatch(
            ToolCallRequest(
                call_id="p_esc",
                name="read_workspace_file",
                arguments={"path": "../../etc/passwd"},
            ),
            PolicyContext(workspace_root=ws.root),
        )

    assert not any(name.startswith("PySide6") for name in sys.modules)
