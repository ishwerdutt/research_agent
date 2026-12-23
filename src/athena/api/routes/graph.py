from typing import Any

from fastapi import APIRouter, Depends, Query

from athena.api.dependencies import AppContainer, get_container
from athena.api.schemas import ExpandGraphRequest, GraphSubgraphResponse

router = APIRouter(prefix="/graph", tags=["graph"])


@router.get("/neighborhood", response_model=GraphSubgraphResponse)
async def get_graph_neighborhood(
    seed_id: str | None = None,
    paper_id: str | None = None,
    depth: int = Query(default=1, ge=1, le=2),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None,
    entity_types: list[str] = Query(default=[]),
    relationship_types: list[str] = Query(default=[]),
    container: AppContainer = Depends(get_container),
) -> GraphSubgraphResponse:
    offset = int(cursor) if cursor and cursor.isascii() and cursor.isdigit() else 0
    result = await container.store.get_neighborhood(
        seed_id=seed_id,
        paper_id=paper_id,
        depth=depth,
        limit=limit,
        offset=offset,
        entity_types=set(entity_types) if entity_types else None,
        relationship_types=set(relationship_types) if relationship_types else None,
    )
    return GraphSubgraphResponse(**result)


@router.post("/expand", response_model=GraphSubgraphResponse)
async def expand_graph_node(
    body: ExpandGraphRequest,
    container: AppContainer = Depends(get_container),
) -> GraphSubgraphResponse:
    result = await container.store.get_neighborhood(
        seed_id=body.node_id,
        paper_id=body.paper_id,
        depth=1,
        limit=body.limit,
        entity_types=set(body.entity_types) if body.entity_types else None,
        relationship_types=set(body.relationship_types) if body.relationship_types else None,
    )
    excluded = set(body.exclude_ids)
    filtered_nodes = [n for n in result["nodes"] if n["id"] not in excluded]
    return GraphSubgraphResponse(
        nodes=filtered_nodes,
        edges=result["edges"],
        has_more=result["has_more"],
        next_cursor=result["next_cursor"],
    )


@router.get("/search")
async def search_graph_entities(
    q: str = "",
    entity_types: list[str] = Query(default=[]),
    limit: int = Query(default=20, ge=1, le=100),
    container: AppContainer = Depends(get_container),
) -> list[dict[str, Any]]:
    return await container.store.search_entities(
        q,
        entity_types=set(entity_types) if entity_types else None,
        limit=limit,
    )


@router.get("/path")
async def find_graph_path(
    source_id: str,
    target_id: str,
    max_hops: int = Query(default=4, ge=1, le=6),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.store.find_shortest_path(
        source_id, target_id, max_hops=max_hops
    )
