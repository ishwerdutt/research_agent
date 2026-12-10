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

    merge["decision"] = body.decision
    merge["decided_at"] = datetime.now(UTC).isoformat()

    job_id = merge["job_id"]
    job_merges = [
        m for m in container.store.pending_merges.values() if m["job_id"] == job_id
    ]
    still_pending = [m for m in job_merges if m["decision"] == "pending"]
    resumed = False
    if not still_pending:
        decisions = {m["id"]: m["decision"] for m in job_merges}
        await container.worker.resume(job_id, decisions)
        resumed = True

    return {
        "merge_id": merge_id,
        "decision": body.decision,
        "job_id": job_id,
        "job_resumed": resumed,
    }
