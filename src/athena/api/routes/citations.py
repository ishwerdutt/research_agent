from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from athena.api.dependencies import AppContainer, get_container
from athena.api.schemas import TriggerCitationIngestRequest
from athena.kg.schemas import PaperNode, RelationshipType

router = APIRouter(tags=["citations"])


@router.get("/papers/{document_id}/citations")
async def list_paper_citations(
    document_id: str, container: AppContainer = Depends(get_container)
) -> dict[str, Any]:
    doc = container.store.documents.get(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Paper not found")

    paper_id = doc.get("neo4j_paper_id")
    citations: list[dict[str, Any]] = []
    for edge in container.store.edges.values():
        if edge.relationship_type != RelationshipType.CITES:
            continue
        if edge.source_document_id != document_id and edge.source_id != paper_id:
            continue
        target = container.store.nodes.get(edge.target_id)
        citations.append(
            {
                "edge_id": edge.id,
                "target_paper_id": edge.target_id,
                "title": target.title if isinstance(target, PaperNode) else (target.canonical_name if target else edge.target_id),
                "doi": target.doi if isinstance(target, PaperNode) else None,
                "ingested": target.ingested if isinstance(target, PaperNode) else False,
                "citation_purpose": edge.citation_purpose.value if edge.citation_purpose else None,
                "citation_marker": edge.citation_marker,
                "supporting_evidence": edge.supporting_evidence,
                "page_number": edge.page_number,
                "section": edge.section,
            }
        )
    return {"document_id": document_id, "citations": citations}


@router.post("/citations/{target_paper_id}/ingest")
async def trigger_citation_ingestion(
    target_paper_id: str,
    body: TriggerCitationIngestRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    node = container.store.nodes.get(target_paper_id)
    if not isinstance(node, PaperNode):
        raise HTTPException(status_code=404, detail="Cited paper node not found")
    if node.ingested and node.document_id:
        return {
            "target_paper_id": target_paper_id,
            "status": "already_ingested",
            "document_id": node.document_id,
        }
    return {
        "target_paper_id": target_paper_id,
        "status": "awaiting_pdf_upload",
        "title": node.title,
        "doi": node.doi,
        "pdf_url": body.pdf_url,
    }
