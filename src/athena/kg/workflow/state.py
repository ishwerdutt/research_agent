from collections.abc import Awaitable, Callable
from typing import Any, Protocol, Sequence, TypedDict

from athena.kg.extraction import StructuredEntityExtractor, StructuredRelationshipExtractor
from athena.kg.parsing import DocumentIngestionLoader
from athena.kg.parsing.models import (
    ExtractedPaperMetadata,
    InlineCitationContext,
    RawReference,
)
from athena.kg.resolution import (
    CitationResolver,
    EntityResolver,
    PendingMergeItem,
    ResolvedCitation,
    ResolvedEntity,
)
from athena.kg.schemas import ExtractedEntity, ExtractedRelationship, KGEdge, KGNode, PaperNode
from athena.kg.validation import EvidenceValidator, RejectedRelationship
from athena.research.models import DocumentChunk, PaperPage, PaperSection


class GraphPersisterProtocol(Protocol):
    """Persistence port called by graph_persister (Neo4j + Qdrant + Postgres status)."""

    async def persist_ingestion(
        self,
        *,
        document_id: str,
        paper_node: PaperNode,
        entities: Sequence[KGNode],
        edges: Sequence[KGEdge],
        cited_papers: Sequence[PaperNode],
        chunks: Sequence[DocumentChunk],
    ) -> str: ...


class IngestionDependencies:
    """Dependency bundle injected into the LangGraph ingestion workflow nodes."""

    def __init__(
        self,
        *,
        loader: DocumentIngestionLoader,
        entity_extractor: StructuredEntityExtractor,
        relationship_extractor: StructuredRelationshipExtractor,
        entity_resolver: EntityResolver,
        citation_resolver: CitationResolver,
        evidence_validator: EvidenceValidator,
        persister: GraphPersisterProtocol,
        max_chunks: int | None = None,
        on_chunk_progress: Callable[[str, str, int, int], Awaitable[None]] | None = None,
    ) -> None:
        self.loader = loader
        self.entity_extractor = entity_extractor
        self.relationship_extractor = relationship_extractor
        self.entity_resolver = entity_resolver
        self.citation_resolver = citation_resolver
        self.evidence_validator = evidence_validator
        self.persister = persister
        self.max_chunks = max_chunks
        self.on_chunk_progress = on_chunk_progress


class IngestionState(TypedDict, total=False):
    """Typed LangGraph state flowing through the 9-stage document ingestion pipeline."""

    job_id: str
    document_id: str
    file_path: str
    sha256: str
    # Stage 1 outputs
    pages: list[PaperPage]
    sections: list[PaperSection]
    chunks: list[DocumentChunk]
    paper_metadata: ExtractedPaperMetadata | None
    raw_references: list[RawReference]
    inline_contexts: list[InlineCitationContext]
    parser_warnings: list[str]
    # Stage 2 & 3 outputs
    extracted_entities: list[ExtractedEntity]
    extracted_relationships: list[ExtractedRelationship]
    # Stage 4 & 5 outputs
    resolved_entities: list[ResolvedEntity]
    pending_merges: list[PendingMergeItem]
    merge_decisions: dict[str, str]
    name_to_entity_id: dict[str, str]
    resolved_citations: list[ResolvedCitation]
    # Stage 8 & 9 outputs
    validated_relationships: list[ExtractedRelationship]
    rejected_relationships: list[RejectedRelationship]
    persisted_paper_id: str | None
    errors: list[str]
    stage_history: list[str]
