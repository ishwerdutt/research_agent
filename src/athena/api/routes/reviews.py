from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from athena.api.dependencies import AppContainer, get_container
from athena.api.schemas import MergeDecisionRequest

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.get("/merges")
async def list_pending_merges(
    status: str = "pending", container: AppContainer = Depends(get_container)
) -> list[dict[str, Any]]:
    items = list(container.store.pending_merges.values())
    if status != "all":
        items = [m for m in items if m.get("decision") == status]
    return items


@router.post("/merges/{merge_id}/decide")
async def decide_entity_merge(
    merge_id: str,
    body: MergeDecisionRequest,
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    merge = container.store.pending_merges.get(merge_id)
    if merge is None:
        raise HTTPException(status_code=404, detail="Pending merge not found")
    if merge.get("decision") != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Merge '{merge_id}' was already decided ({merge.get('decision')}).",
        )

    job_id = merge["job_id"]
    job_merges = [
        m for m in container.store.pending_merges.values() if m["job_id"] == job_id
    ]
    still_pending = [
        m for m in job_merges if m["id"] != merge_id and m["decision"] == "pending"
    ]
    resumed = False
    if not still_pending:
        decisions = {
            m["id"]: (body.decision if m["id"] == merge_id else m["decision"])
            for m in job_merges
        }
        try:
            await container.worker.resume(job_id, decisions)
            resumed = True
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    merge["decision"] = body.decision
    merge["decided_at"] = datetime.now(UTC).isoformat()

    return {
        "merge_id": merge_id,
        "decision": body.decision,
        "job_id": job_id,
        "job_resumed": resumed,
    }
