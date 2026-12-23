import asyncio
from collections.abc import Awaitable, Callable
import logging
import re
from typing import Sequence

logger = logging.getLogger(__name__)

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

_SKIPPED_SECTION_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*|[IVX]+)?\.?\s*(?:references|bibliography|works cited|acknowledgm?ents|acknowledgements)\s*$",
    re.IGNORECASE,
)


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
    return not _SKIPPED_SECTION_RE.match(chunk.section.strip())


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
        if result is None:
            return []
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
        on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    ) -> list[ExtractedEntity]:
        semaphore = asyncio.Semaphore(max(1, max_concurrency))
        total = len(chunks)
        completed = 0

        async def _run(chunk: DocumentChunk) -> list[ExtractedEntity]:
            nonlocal completed
            async with semaphore:
                extracted = await self.extract_from_chunk(chunk, paper_title=paper_title)
            completed += 1
            if on_progress is not None:
                await on_progress(completed, total)
            return extracted

        raw_batches = await asyncio.gather(
            *(_run(chunk) for chunk in chunks), return_exceptions=True
        )
        entities: list[ExtractedEntity] = []
        for idx, batch in enumerate(raw_batches):
            if isinstance(batch, BaseException):
                logger.warning("Entity extraction failed on chunk %d: %s", idx, batch)
                continue
            entities.extend(batch)
        return entities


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
        if result is None:
            return []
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
