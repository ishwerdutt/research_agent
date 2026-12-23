from datetime import UTC, datetime
import hashlib
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from athena.api.dependencies import AppContainer, get_container
from athena.api.schemas import JobStatusResponse, UploadPaperResponse

router = APIRouter(tags=["papers-and-jobs"])


_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MiB
_PDF_MAGIC = b"%PDF-"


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


@router.post("/papers/upload", response_model=UploadPaperResponse, status_code=202)
async def upload_paper(
    file: UploadFile = File(...),
    container: AppContainer = Depends(get_container),
) -> UploadPaperResponse:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    content = await _read_upload_limited(file)
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if not content.startswith(_PDF_MAGIC):
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")

    sha256 = hashlib.sha256(content).hexdigest()
    for doc in container.store.documents.values():
        if doc.get("sha256") == sha256:
            return UploadPaperResponse(
                document_id=doc["id"],
                job_id=doc.get("last_job_id", ""),
                status=doc["ingest_status"],
                deduplicated=True,
            )

    doc_id = str(uuid4())
    dest_path = Path(container.pdf_dir) / f"{doc_id}.pdf"
    dest_path.write_bytes(content)
    safe_filename = Path(file.filename.replace("\\", "/")).name or f"{doc_id}.pdf"

    container.store.documents[doc_id] = {
        "id": doc_id,
        "sha256": sha256,
        "filename": safe_filename,
        "storage_path": str(dest_path),
        "file_size_bytes": len(content),
        "title": Path(safe_filename).stem,
        "doi": None,
        "publication_year": None,
        "ingest_status": "queued",
        "neo4j_paper_id": None,
        "error_message": None,
        "created_at": datetime.now(UTC).isoformat(),
    }
    job_id = container.worker.enqueue(document_id=doc_id, file_path=str(dest_path))
    container.store.documents[doc_id]["last_job_id"] = job_id

    return UploadPaperResponse(
        document_id=doc_id, job_id=job_id, status="queued", deduplicated=False
    )


@router.get("/papers")
async def list_papers(
    ingest_status: str | None = None,
    container: AppContainer = Depends(get_container),
) -> list[dict[str, Any]]:
    docs = list(container.store.documents.values())
    if ingest_status:
        docs = [d for d in docs if d.get("ingest_status") == ingest_status]
    return docs


@router.get("/papers/{document_id}")
async def get_paper(
    document_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    doc = container.store.documents.get(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    paper_id = doc.get("neo4j_paper_id")
    paper_node = container.store.nodes.get(paper_id) if paper_id else None
    return {
        **doc,
        "paper_node": paper_node.model_dump(mode="json") if paper_node else None,
    }


@router.get("/papers/{document_id}/pdf")
async def download_paper_pdf(
    document_id: str, container: AppContainer = Depends(get_container)
) -> FileResponse:
    doc = container.store.documents.get(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Paper not found")
    pdf_path = Path(doc["storage_path"]).resolve()
    allowed_pdf_dir = Path(container.pdf_dir).resolve()
    allowed_ws_dir = Path(container.workspace_base_dir).resolve()
    if not (
        pdf_path.is_relative_to(allowed_pdf_dir)
        or pdf_path.is_relative_to(allowed_ws_dir)
    ):
        raise HTTPException(status_code=403, detail="PDF path escapes allowed workspace.")
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="PDF file missing on disk")
    safe_name = Path(str(doc.get("filename") or pdf_path.name)).name
    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=safe_name,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/papers/{document_id}/highlights")
async def get_paper_highlights(
    document_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    if document_id not in container.store.documents:
        raise HTTPException(status_code=404, detail="Paper not found")

    highlights: list[dict[str, Any]] = []
    for edge in container.store.edges.values():
        if edge.source_document_id != document_id:
            continue
        target_node = container.store.nodes.get(edge.target_id)
        highlights.append(
            {
                "edge_id": edge.id,
                "relationship_type": edge.relationship_type.value,
                "entity_id": edge.target_id,
                "entity_name": target_node.canonical_name if target_node else edge.target_id,
                "entity_type": target_node.entity_type.value if target_node else None,
                "page_number": edge.page_number or 1,
                "section": edge.section,
                "supporting_evidence": edge.supporting_evidence,
                "citation_marker": edge.citation_marker,
            }
        )
    return {"document_id": document_id, "highlights": highlights}


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(
    job_id: str, container: AppContainer = Depends(get_container)
) -> JobStatusResponse:
    job = container.store.jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobStatusResponse(**job)


@router.get("/jobs/{job_id}/stream")
async def stream_job_progress(
    job_id: str, container: AppContainer = Depends(get_container)
) -> StreamingResponse:
    if job_id not in container.store.jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    return StreamingResponse(
        container.worker.subscribe(job_id), media_type="text/event-stream"
    )
