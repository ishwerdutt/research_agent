import asyncio
from typing import Sequence

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from athena.kg.extraction.prompts import (
    ENTITY_EXTRACTION_PROMPT,
    RELATIONSHIP_EXTRACTION_PROMPT,
)
from athena.kg.schemas import (
    EntityType,
    ExtractedEntity,
    ExtractedRelationship,
    RelationshipType,
)
from athena.research.models import DocumentChunk

_SKIPPED_SECTION_KEYWORDS = ("references", "bibliography", "acknowledgments", "acknowledgements")


class _ChunkEntityItem(BaseModel):
    canonical_name: str = Field(min_length=1)
    entity_type: EntityType
    description: str = ""
    aliases: list[str] = Field(default_factory=list)
    source_text: str = Field(min_length=1)


class EntityBatchOutput(BaseModel):
    """Structured-output envelope for entities extracted from a single chunk."""

    entities: list[_ChunkEntityItem] = Field(default_factory=list)


class _ChunkRelationshipItem(BaseModel):
    source_entity: str = Field(min_length=1)
    target_entity: str = Field(min_length=1)
    relationship_type: RelationshipType
    supporting_evidence: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    is_inferred: bool = False


class RelationshipBatchOutput(BaseModel):
    """Structured-output envelope for relationships extracted from a single chunk."""

    relationships: list[_ChunkRelationshipItem] = Field(default_factory=list)


def is_extractable_chunk(chunk: DocumentChunk) -> bool:
    """Return False for bibliography/acknowledgment sections handled outside entity extraction."""
    lowered = chunk.section.strip().lower()
    return not any(keyword in lowered for keyword in _SKIPPED_SECTION_KEYWORDS)


class StructuredEntityExtractor:
    """Extracts typed entities from DocumentChunks using LangChain structured output."""

    def __init__(self, llm: BaseChatModel) -> None:
        self._chain = ENTITY_EXTRACTION_PROMPT | llm.with_structured_output(EntityBatchOutput)

    async def extract_from_chunk(
        self, chunk: DocumentChunk, *, paper_title: str
    ) -> list[ExtractedEntity]:
        if not is_extractable_chunk(chunk) or not chunk.text.strip():
            return []

        result = await self._chain.ainvoke(
            {
                "paper_title": paper_title,
                "section": chunk.section,
                "page_number": chunk.page_number,
                "chunk_text": chunk.text,
            }
        )
        batch = (
            result
            if isinstance(result, EntityBatchOutput)
            else EntityBatchOutput.model_validate(result)
        )
        return [
            ExtractedEntity(
                canonical_name=item.canonical_name,
                entity_type=item.entity_type,
                description=item.description,
                aliases=item.aliases,
                source_text=item.source_text,
                source_page=chunk.page_number,
                source_section=chunk.section,
            )
            for item in batch.entities
        ]

    async def extract_from_chunks(
        self,
        chunks: Sequence[DocumentChunk],
        *,
        paper_title: str,
        max_concurrency: int = 6,
    ) -> list[ExtractedEntity]:
        semaphore = asyncio.Semaphore(max(1, max_concurrency))

        async def _run(chunk: DocumentChunk) -> list[ExtractedEntity]:
            async with semaphore:
                return await self.extract_from_chunk(chunk, paper_title=paper_title)

        batches = await asyncio.gather(*(_run(chunk) for chunk in chunks))
        return [entity for batch in batches for entity in batch]


class StructuredRelationshipExtractor:
    """Extracts evidence-backed relationships anchored to chunk entities and text."""

    def __init__(self, llm: BaseChatModel) -> None:
        self._chain = RELATIONSHIP_EXTRACTION_PROMPT | llm.with_structured_output(
            RelationshipBatchOutput
        )

    async def extract_from_chunk(
        self,
        chunk: DocumentChunk,
        *,
        paper_title: str,
        entities: Sequence[ExtractedEntity],
    ) -> list[ExtractedRelationship]:
        if not is_extractable_chunk(chunk) or len(entities) < 2 or not chunk.text.strip():
            return []

        entity_lines = "\n".join(
            f"- {e.canonical_name} ({e.entity_type.value})" for e in entities
        )
        result = await self._chain.ainvoke(
            {
                "paper_title": paper_title,
                "section": chunk.section,
                "page_number": chunk.page_number,
                "entity_list": entity_lines,
                "chunk_text": chunk.text,
            }
        )
        batch = (
            result
            if isinstance(result, RelationshipBatchOutput)
            else RelationshipBatchOutput.model_validate(result)
        )
        return [
            ExtractedRelationship(
                source_entity=item.source_entity,
                target_entity=item.target_entity,
                relationship_type=item.relationship_type,
                supporting_evidence=item.supporting_evidence,
                page_number=chunk.page_number,
                section=chunk.section,
                confidence=item.confidence,
                is_inferred=item.is_inferred,
            )
            for item in batch.relationships
        ]
