import asyncio
from datetime import UTC, datetime
import difflib
import hashlib
import json
import mimetypes
from pathlib import Path
import re
import shutil
import socket
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from athena.api.dependencies import AppContainer, get_container
from athena.core.harness.errors import AthenaError, PolicyDeniedError, ToolError
from athena.engine.protocol import (
    serialize_paper,
    serialize_project,
    serialize_turn_result,
)
from athena.memory import EvidenceStore
from athena.sandbox.workspace import ProjectWorkspace

router = APIRouter(prefix="/workbench", tags=["workbench"])

_WORKSPACE_ROOT_DIRS: tuple[str, ...] = (
    "paper",
    "source",
    "tests",
    "experiments",
    "outputs",
    "artifacts",
)
_EDITABLE_ROOT_DIRS: frozenset[str] = frozenset({"source", "tests", "experiments"})
_INLINE_SAFE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf"})
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MiB
_MAX_TEXT_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB
_PDF_MAGIC = b"%PDF-"
_EXECUTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


async def _read_upload_limited(file: UploadFile, max_bytes: int = _MAX_UPLOAD_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MiB).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _ensure_editable_path(project: ProjectWorkspace, rel_path: str) -> Path:
    target = _resolve_contained(project, rel_path)
    rel = target.relative_to(project.root.resolve())
    if not rel.parts or rel.parts[0] not in _EDITABLE_ROOT_DIRS:
        raise HTTPException(
            status_code=403,
            detail=f"Writes are only permitted under {sorted(_EDITABLE_ROOT_DIRS)}.",
        )
    if target.name.lower().endswith((".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal")):
        raise HTTPException(status_code=403, detail="SQLite database files cannot be overwritten via API.")
    return target


class CreateProjectRequest(BaseModel):
    project_id: str = Field(min_length=1)
    name: str | None = None
    paper_title: str = ""
    paper_filename: str = ""
    exist_ok: bool = True


class SearchPapersRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=6, ge=1, le=30)


class WriteFileRequest(BaseModel):
    path: str = Field(min_length=1)
    content: str


class StartTaskRequest(BaseModel):
    user_input: str = Field(min_length=1)
    thread_id: str | None = None
    max_repairs: int = Field(default=2, ge=0, le=5)
    mode_hint: str | None = None
    active_file: str | None = None
    selected_node_id: str | None = None


class ResumeTaskRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    resume_value: Any


class DiffRequest(BaseModel):
    path: str = Field(min_length=1)
    proposed_content: str


def _resolve_contained(project: ProjectWorkspace, rel_path: str) -> Path:
    cleaned = rel_path.strip()
    if not cleaned or "\x00" in cleaned:
        raise HTTPException(status_code=400, detail="Path must be non-empty.")
    root = project.root.resolve()
    raw_target = root / cleaned
    candidate = raw_target.resolve()
    if not candidate.is_relative_to(root):
        raise HTTPException(
            status_code=403, detail=f"Path '{rel_path}' escapes project root."
        )
    return candidate


def _collect_tree(root: Path, directory: Path, *, _depth: int = 0) -> list[dict[str, Any]]:
    if _depth > 12 or not directory.is_dir():
        return []
    entries = sorted(
        directory.iterdir(),
        key=lambda p: (not p.is_dir(), p.name.lower()),
    )
    items: list[dict[str, Any]] = []
    for entry in entries:
        if entry.is_symlink() or entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if not entry.resolve().is_relative_to(root):
            continue
        rel = entry.relative_to(root).as_posix()
        is_dir = entry.is_dir()
        items.append(
            {
                "name": entry.name,
                "rel_path": rel,
                "is_dir": is_dir,
                "children": _collect_tree(root, entry, _depth=_depth + 1) if is_dir else [],
            }
        )
    return items


def _load_project_or_404(container: AppContainer, project_id: str) -> ProjectWorkspace:
    service = container.get_agent_service()
    try:
        return service.load_project(project_id)
    except (ToolError, ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _tcp_reachable(url: str, default_port: int, timeout: float = 0.2) -> bool:
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or default_port
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


@router.get("/status")
async def get_workbench_status(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    service = container.get_agent_service()
    cfg = container.kg_config
    grobid_reachable = await asyncio.to_thread(_tcp_reachable, cfg.grobid_url, 8070) if cfg.use_grobid else False
    return {
        "connected": True,
        "version": "0.2.0",
        "workspace_base_dir": str(service.workspace_manager.base_dir),
        "model_name": service.config.model_name,
        "api_mode": service.config.api_mode,
        "backend": "fastapi",
        "storage": {
            "kg_storage": "in_memory_json",
            "kg_nodes": len(container.store.nodes),
            "kg_edges": len(container.store.edges),
            "kg_documents": len(container.store.documents),
            "semantic_embeddings": False,
            "neo4j_connected": False,
            "postgres_connected": False,
            "qdrant_connected": False,
        },
        "services": {
            "grobid_configured": bool(cfg.use_grobid),
            "grobid_reachable": grobid_reachable,
            "s2_api_key_set": bool(cfg.semantic_scholar_api_key),
            "crossref_mailto_set": bool(cfg.crossref_mailto),
            "max_chunks": cfg.max_chunks,
        },
    }


@router.get("/projects")
async def list_projects(
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    service = container.get_agent_service()
    projects = service.list_projects()
    return {"projects": [serialize_project(p) for p in projects]}


@router.post("/projects", status_code=201)
async def create_project(
    body: CreateProjectRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    service = container.get_agent_service()
    try:
        project = service.create_project(
            body.project_id,
            name=body.name or body.project_id,
            paper_title=body.paper_title,
            paper_filename=body.paper_filename,
            exist_ok=body.exist_ok,
        )
    except (AthenaError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"project": serialize_project(project)}


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    project = _load_project_or_404(container, project_id)
    return {"project": serialize_project(project)}


@router.get("/projects/{project_id}/papers")
async def list_project_papers(
    project_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    service = container.get_agent_service()
    project = _load_project_or_404(container, project_id)
    index = service.get_paper_index(project)
    return {"papers": [serialize_paper(p) for p in index.list_papers()]}


@router.post("/projects/{project_id}/papers/upload", status_code=201)
async def upload_project_paper(
    project_id: str,
    file: UploadFile = File(...),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
    content = await _read_upload_limited(file)
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
    if not content.startswith(_PDF_MAGIC):
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")

    service = container.get_agent_service()
    project = _load_project_or_404(container, project_id)
    safe_name = Path(file.filename).name
    dest = _resolve_contained(project, f"paper/{safe_name}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)

    try:
        paper = await asyncio.to_thread(service.ingest_paper, project, dest)
    except (AthenaError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"paper": serialize_paper(paper)}


@router.get("/projects/{project_id}/papers/{document_id}/pdf")
async def serve_project_paper_pdf(
    project_id: str,
    document_id: str,
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    service = container.get_agent_service()
    project = _load_project_or_404(container, project_id)
    index = service.get_paper_index(project)
    matched = next(
        (p for p in index.list_papers() if p.document_id == document_id), None
    )
    if matched is None:
        raise HTTPException(status_code=404, detail="Paper not found in project.")
    pdf_path = Path(matched.source_path).resolve()
    if not pdf_path.is_relative_to(project.root.resolve()) or not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="PDF file missing on disk.")
    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=pdf_path.name,
    )


@router.post("/projects/{project_id}/papers/{document_id}/ingest-kg", status_code=202)
async def ingest_project_paper_into_kg(
    project_id: str,
    document_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Bridge a project paper PDF into the shared Knowledge Graph ingestion worker."""
    service = container.get_agent_service()
    project = _load_project_or_404(container, project_id)
    index = service.get_paper_index(project)
    matched = next((p for p in index.list_papers() if p.document_id == document_id), None)
    if matched is None:
        raise HTTPException(status_code=404, detail="Paper not found in project.")
    src_pdf = Path(matched.source_path).resolve()
    if not src_pdf.is_relative_to(project.root.resolve()) or not src_pdf.is_file():
        raise HTTPException(status_code=404, detail="PDF file missing on disk.")

    if src_pdf.stat().st_size > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"PDF exceeds maximum allowed size ({_MAX_UPLOAD_BYTES // (1024 * 1024)} MiB).",
        )
    content = src_pdf.read_bytes()
    sha256 = hashlib.sha256(content).hexdigest()
    for doc in container.store.documents.values():
        if doc.get("sha256") == sha256:
            return {
                "document_id": doc["id"],
                "job_id": doc.get("last_job_id", ""),
                "status": doc["ingest_status"],
                "deduplicated": True,
            }

    kg_doc_id = matched.document_id or str(uuid4())
    if kg_doc_id in container.store.documents:
        kg_doc_id = str(uuid4())
    dest_path = Path(container.pdf_dir) / f"{kg_doc_id}.pdf"
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_pdf, dest_path)

    container.store.documents[kg_doc_id] = {
        "id": kg_doc_id,
        "project_id": project_id,
        "sha256": sha256,
        "filename": src_pdf.name,
        "storage_path": str(dest_path),
        "file_size_bytes": len(content),
        "title": matched.title or src_pdf.stem,
        "doi": None,
        "publication_year": None,
        "ingest_status": "queued",
        "neo4j_paper_id": None,
        "error_message": None,
        "created_at": datetime.now(UTC).isoformat(),
    }
    job_id = container.worker.enqueue(document_id=kg_doc_id, file_path=str(dest_path))
    container.store.documents[kg_doc_id]["last_job_id"] = job_id
    return {
        "document_id": kg_doc_id,
        "job_id": job_id,
        "status": "queued",
        "deduplicated": False,
    }


@router.post("/projects/{project_id}/papers/search")
async def search_project_papers(
    project_id: str,
    body: SearchPapersRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    service = container.get_agent_service()
    project = _load_project_or_404(container, project_id)
    index = service.get_paper_index(project)
    refs = index.search(body.query, top_k=body.top_k) if index.list_papers() else []
    return {"citations": [r.model_dump(mode="json") for r in refs]}


@router.get("/projects/{project_id}/files")
async def list_project_files(
    project_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    project = _load_project_or_404(container, project_id)
    root = project.root.resolve()
    tree: list[dict[str, Any]] = []
    for name in _WORKSPACE_ROOT_DIRS:
        subdir = root / name
        if subdir.is_dir():
            tree.append(
                {
                    "name": name,
                    "rel_path": name,
                    "is_dir": True,
                    "children": _collect_tree(root, subdir),
                }
            )
    return {"files": tree}


@router.get("/projects/{project_id}/files/content")
async def read_project_file(
    project_id: str,
    path: str = Query(min_length=1),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    project = _load_project_or_404(container, project_id)
    target = _resolve_contained(project, path)
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: '{path}'.")
    if target.stat().st_size > _MAX_TEXT_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum text read size ({_MAX_TEXT_FILE_BYTES // (1024 * 1024)} MiB).",
        )
    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=415, detail="Binary files cannot be read as UTF-8 text."
        ) from exc
    return {"path": path, "content": content}


@router.put("/projects/{project_id}/files/content")
async def write_project_file(
    project_id: str,
    body: WriteFileRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    project = _load_project_or_404(container, project_id)
    target = _ensure_editable_path(project, body.path)
    encoded = body.content.encode("utf-8")
    if len(encoded) > _MAX_TEXT_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Content exceeds maximum allowed file size ({_MAX_TEXT_FILE_BYTES // (1024 * 1024)} MiB).",
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encoded)
    return {"path": body.path, "bytes": len(encoded)}


@router.get("/projects/{project_id}/files/raw")
async def read_project_file_raw(
    project_id: str,
    path: str = Query(min_length=1),
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    project = _load_project_or_404(container, project_id)
    target = _resolve_contained(project, path)
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: '{path}'.")
    if target.name.lower().endswith(
        (".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal")
    ):
        raise HTTPException(status_code=403, detail="SQLite files cannot be downloaded directly.")
    media_type, _ = mimetypes.guess_type(target.name)
    headers: dict[str, str] = {"X-Content-Type-Options": "nosniff"}
    disposition = "inline" if target.suffix.lower() in _INLINE_SAFE_EXTS else "attachment"
    return FileResponse(
        path=target,
        media_type=media_type or "application/octet-stream",
        filename=target.name,
        content_disposition_type=disposition,
        headers=headers,
    )


@router.get("/projects/{project_id}/executions")
async def list_project_executions(
    project_id: str,
    limit: int = Query(default=30, ge=1, le=200),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    project = _load_project_or_404(container, project_id)
    db_path = project.outputs_dir / "evidence.sqlite"
    if not db_path.is_file():
        return {"executions": []}
    store = EvidenceStore(db_path)
    records = store.list_executions(project_id=project.project_id, limit=limit)
    return {"executions": [r.model_dump(mode="json") for r in records]}


@router.get("/projects/{project_id}/executions/{execution_id}")
async def get_project_execution_detail(
    project_id: str,
    execution_id: str,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not _EXECUTION_ID_RE.match(execution_id):
        raise HTTPException(status_code=400, detail="Invalid execution_id.")
    project = _load_project_or_404(container, project_id)
    bundle_dir = _resolve_contained(project, f"outputs/execution_{execution_id}")
    if not bundle_dir.is_dir():
        raise HTTPException(status_code=404, detail="Execution bundle not found.")

    def _read_opt(name: str) -> str:
        p = bundle_dir / name
        if p.is_symlink() or not p.is_file():
            return ""
        if not p.resolve().is_relative_to(bundle_dir.resolve()):
            return ""
        if p.stat().st_size > _MAX_TEXT_FILE_BYTES:
            return f"[Truncated: file exceeds {_MAX_TEXT_FILE_BYTES // (1024 * 1024)} MiB]"
        return p.read_text(encoding="utf-8", errors="replace")

    raw_json = _read_opt("execution.json")
    parsed_json: Any = None
    if raw_json.strip():
        try:
            parsed_json = json.loads(raw_json)
        except json.JSONDecodeError:
            parsed_json = raw_json

    return {
        "execution_id": execution_id,
        "stdout": _read_opt("stdout.log"),
        "stderr": _read_opt("stderr.log"),
        "execution": parsed_json,
    }


@router.post("/projects/{project_id}/assistant/start")
async def start_assistant_task(
    project_id: str,
    body: StartTaskRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    service = container.get_agent_service()
    project = _load_project_or_404(container, project_id)
    extra_context: str | None = None
    if body.selected_node_id:
        node = container.store.nodes.get(body.selected_node_id)
        if node is not None:
            desc = (node.description or "").strip()
            extra_context = (
                f"[Selected KG entity: {node.canonical_name} ({node.entity_type.value}, id={node.id})"
                + (f" — {desc[:300]}" if desc else "")
                + "]"
            )
    lock = container.get_project_lock(project.root)
    try:
        async with lock:
            result = await asyncio.to_thread(
                service.start_task,
                project,
                body.user_input,
                thread_id=body.thread_id,
                max_repairs=body.max_repairs,
                mode_hint=body.mode_hint,
                active_file=body.active_file,
                extra_context=extra_context,
            )
    except PolicyDeniedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AthenaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"turn": serialize_turn_result(result)}


@router.post("/projects/{project_id}/assistant/resume")
async def resume_assistant_task(
    project_id: str,
    body: ResumeTaskRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    service = container.get_agent_service()
    project = _load_project_or_404(container, project_id)
    lock = container.get_project_lock(project.root)
    try:
        async with lock:
            result = await asyncio.to_thread(
                service.resume_task,
                project,
                body.resume_value,
                thread_id=body.thread_id,
            )
    except PolicyDeniedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AthenaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"turn": serialize_turn_result(result)}


@router.post("/projects/{project_id}/assistant/diff")
async def preview_patch_diff(
    project_id: str,
    body: DiffRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    project = _load_project_or_404(container, project_id)
    target = _resolve_contained(project, body.path)
    if len(body.proposed_content.encode("utf-8")) > _MAX_TEXT_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Proposed content exceeds maximum size ({_MAX_TEXT_FILE_BYTES // (1024 * 1024)} MiB).",
        )
    if target.is_file() and target.stat().st_size > _MAX_TEXT_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Existing file exceeds maximum diff size ({_MAX_TEXT_FILE_BYTES // (1024 * 1024)} MiB).",
        )
    try:
        original = target.read_text(encoding="utf-8") if target.is_file() else ""
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=415, detail="Binary files cannot be diffed as UTF-8 text."
        ) from exc
    diff_lines = list(
        difflib.unified_diff(
            original.splitlines(),
            body.proposed_content.splitlines(),
            fromfile=f"a/{body.path}",
            tofile=f"b/{body.path}",
            lineterm="",
        )
    )
    additions = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    deletions = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
    return {
        "path": body.path,
        "exists": target.is_file(),
        "diff": "\n".join(diff_lines),
        "additions": additions,
        "deletions": deletions,
    }
