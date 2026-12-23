from typing import Any, Literal

from pydantic import BaseModel, Field


class UploadPaperResponse(BaseModel):
    document_id: str
    job_id: str
    status: str
    deduplicated: bool = False


class JobStatusResponse(BaseModel):
    job_id: str
    document_id: str
    status: str
    current_stage: str
    progress_pct: int
    error_message: str | None = None
    pending_merge_ids: list[str] = Field(default_factory=list)
    parser_warnings: list[str] = Field(default_factory=list)


class ExpandGraphRequest(BaseModel):
    node_id: str = Field(min_length=1)
    exclude_ids: list[str] = Field(default_factory=list)
    entity_types: list[str] = Field(default_factory=list)
    relationship_types: list[str] = Field(default_factory=list)
    paper_id: str | None = None
    limit: int = Field(default=30, ge=1, le=200)


class ExplainEntityRequest(BaseModel):
    question: str | None = None
    paper_id: str | None = None
    synthesize: bool = True


class MergeDecisionRequest(BaseModel):
    decision: Literal["approved_merge", "rejected_new_entity"]


class TriggerCitationIngestRequest(BaseModel):
    pdf_url: str | None = None


class GraphSubgraphResponse(BaseModel):
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    has_more: bool = False
    next_cursor: str | None = None
