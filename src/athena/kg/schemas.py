from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid4())


class EntityType(StrEnum):
    """Supported heterogeneous node labels in the Athena Knowledge Graph."""

    PAPER = "Paper"
    CONCEPT = "Concept"
    METHOD = "Method"
    ALGORITHM = "Algorithm"
    RESEARCHER = "Researcher"
    DATASET = "Dataset"
    INSTITUTION = "Institution"
    TECHNOLOGY = "Technology"
    BENCHMARK = "Benchmark"


class RelationshipType(StrEnum):
    """Supported directed relationship types with mandatory evidence provenance."""

    MENTIONS = "MENTIONS"
    CITES = "CITES"
    AUTHORED_BY = "AUTHORED_BY"
    USES_METHOD = "USES_METHOD"
    INTRODUCES = "INTRODUCES"
    EXTENDS = "EXTENDS"
    IMPROVES = "IMPROVES"
    COMPARES_WITH = "COMPARES_WITH"
    EVALUATES_ON = "EVALUATES_ON"
    RELATED_TO = "RELATED_TO"
    DEFINED_IN = "DEFINED_IN"
    CRITIQUES = "CRITIQUES"


class CitationPurpose(StrEnum):
    """Classification of why a paper cites another paper."""

    BACKGROUND = "Background"
    METHODOLOGY = "Methodology"
    COMPARISON = "Comparison"
    EXTENSION = "Extension"
    CRITICISM = "Criticism"
    DATASET_OR_BENCHMARK = "Dataset or benchmark reference"


class KGNode(BaseModel):
    """Canonical node representation stored in Neo4j."""

    id: str = Field(default_factory=_new_id)
    entity_type: EntityType
    canonical_name: str = Field(min_length=1)
    description: str = ""
    aliases: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)

    @field_validator("canonical_name")
    @classmethod
    def _strip_canonical_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("canonical_name must not be blank")
        return cleaned

    @field_validator("aliases")
    @classmethod
    def _dedupe_aliases(cls, values: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in values:
            cleaned = " ".join(item.split())
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                result.append(cleaned)
        return result


class PaperNode(KGNode):
    """Specialized node for ingested papers and cited-paper stubs."""

    entity_type: EntityType = EntityType.PAPER
    document_id: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    semantic_scholar_id: str | None = None
    title: str = Field(default="", min_length=1)
    abstract: str = ""
    publication_year: int | None = Field(default=None, ge=1800, le=2100)
    venue: str | None = None
    ingested: bool = False
    key_contributions: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _backfill_title_from_canonical(cls, data: Any) -> Any:
        if isinstance(data, dict):
            raw_title = str(data.get("title") or "").strip()
            if not raw_title:
                fallback = str(data.get("canonical_name") or "").strip()
                if fallback:
                    data = {**data, "title": fallback}
        return data


class KGEdge(BaseModel):
    """Directed knowledge graph edge with strict provenance and evidence attribution."""

    id: str = Field(default_factory=_new_id)
    source_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    relationship_type: RelationshipType
    source_document_id: str = Field(min_length=1)
    supporting_evidence: str = Field(min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    section: str = ""
    confidence: float = Field(ge=0.0, le=1.0)
    is_inferred: bool = False
    extraction_method: str = Field(min_length=1)
    citation_purpose: CitationPurpose | None = None
    citation_marker: str | None = None
    created_at: datetime = Field(default_factory=_utc_now)

    @field_validator("supporting_evidence")
    @classmethod
    def _require_non_blank_evidence(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("supporting_evidence must contain non-whitespace text")
        return cleaned

    @model_validator(mode="after")
    def _validate_endpoints_and_citation_fields(self) -> "KGEdge":
        if self.source_id == self.target_id:
            raise ValueError("Self-referential edges are not permitted")
        if self.citation_purpose is not None and self.relationship_type != RelationshipType.CITES:
            raise ValueError("citation_purpose may only be set on CITES relationships")
        return self


class ExtractedEntity(BaseModel):
    """LLM-extracted candidate entity anchored to a specific paper location."""

    canonical_name: str = Field(min_length=1)
    entity_type: EntityType
    description: str = ""
    aliases: list[str] = Field(default_factory=list)
    source_text: str = Field(min_length=1)
    source_page: int = Field(ge=1)
    source_section: str = Field(min_length=1)


class ExtractedRelationship(BaseModel):
    """LLM-extracted candidate relationship requiring evidence validation."""

    source_entity: str = Field(min_length=1)
    target_entity: str = Field(min_length=1)
    relationship_type: RelationshipType
    supporting_evidence: str = Field(min_length=1)
    page_number: int = Field(ge=1)
    section: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    is_inferred: bool = False


class EvidencePassage(BaseModel):
    """Retrieved verbatim passage linked to a paper, page, and section."""

    document_id: str
    paper_title: str = ""
    page_number: int = Field(ge=1)
    section: str = ""
    excerpt: str
    score: float = 0.0


class ContextualExplanation(BaseModel):
    """Response contract strictly separating verified graph facts from LLM synthesis."""

    entity_id: str
    canonical_name: str
    entity_type: EntityType
    extracted_facts: list[dict[str, Any]] = Field(default_factory=list)
    passages: list[EvidencePassage] = Field(default_factory=list)
    generated_explanation: str | None = None
    uncertainty_notes: list[str] = Field(default_factory=list)
