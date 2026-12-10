from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from athena.api.dependencies import AppContainer, get_container
from athena.api.schemas import ExplainEntityRequest
from athena.kg.schemas import ContextualExplanation

router = APIRouter(prefix="/entities", tags=["entities"])


@router.get("/{entity_id}")
async def get_entity_detail(
    entity_id: str,
    paper_id: str | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    summary = await container.store.get_entity_summary(entity_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    facts = await container.store.get_entity_facts(entity_id, paper_id=paper_id, limit=50)
    return {"entity": summary, "relationships": facts}


@router.get("/{entity_id}/evidence")
async def get_entity_evidence(
    entity_id: str,
    paper_id: str | None = None,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    summary = await container.store.get_entity_summary(entity_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    facts = await container.store.get_entity_facts(entity_id, paper_id=paper_id, limit=50)
    passages = await container.store.search_passages(
        summary["canonical_name"],
        document_ids=[paper_id] if paper_id else None,
        top_k=8,
    )
    return {
        "entity_id": entity_id,
        "facts": facts,
        "passages": [p.model_dump(mode="json") for p in passages],
    }


@router.post("/{entity_id}/explain", response_model=ContextualExplanation)
async def explain_entity(
    entity_id: str,
    body: ExplainEntityRequest,
    container: AppContainer = Depends(get_container),
) -> ContextualExplanation:
    explanation = await container.explainer.explain(
        entity_id,
        question=body.question,
        paper_id=body.paper_id,
        synthesize=body.synthesize,
    )
    if explanation is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return explanation
