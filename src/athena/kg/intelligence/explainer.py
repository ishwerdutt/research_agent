from typing import Any, Protocol, Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate

from athena.kg.schemas import ContextualExplanation, EntityType, EvidencePassage

_EXPLAIN_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are Athena, an evidence-grounded research assistant.\n"
            "Explain the requested entity using ONLY the verified graph facts and paper passages below.\n"
            "Rules:\n"
            "1. Cite source paper titles and page numbers inline (e.g. [Paper Title, p. 3]).\n"
            "2. Never invent claims, metrics, or definitions not supported by the provided context.\n"
            "3. Explicitly state when evidence is incomplete or limited.",
        ),
        (
            "human",
            "Entity: {canonical_name} ({entity_type})\n"
            "Stored Description: {description}\n"
            "User Question: {question}\n\n"
            "Verified Graph Facts:\n{facts_text}\n\n"
            "Supporting Passages:\n{passages_text}",
        ),
    ]
)


class GraphEntityDetail(dict[str, Any]):
    """Typed alias for entity detail payload returned by GraphQueryPort."""


class GraphQueryPort(Protocol):
    """Read port for entity metadata and verified graph facts."""

    async def get_entity_summary(self, entity_id: str) -> dict[str, Any] | None: ...

    async def get_entity_facts(
        self, entity_id: str, *, paper_id: str | None = None, limit: int = 25
    ) -> list[dict[str, Any]]: ...


class PassageRetrievalPort(Protocol):
    """Semantic/lexical retrieval port over indexed paper chunks."""

    async def search_passages(
        self,
        query: str,
        *,
        document_ids: Sequence[str] | None = None,
        top_k: int = 5,
    ) -> list[EvidencePassage]: ...


class ContextualExplainer:
    """Produces evidence-first contextual explanations for clicked graph nodes."""

    def __init__(
        self,
        *,
        graph_port: GraphQueryPort,
        passage_port: PassageRetrievalPort,
        llm: BaseChatModel | None = None,
    ) -> None:
        self._graph = graph_port
        self._passages = passage_port
        self._chain = (
            _EXPLAIN_PROMPT | llm | StrOutputParser() if llm is not None else None
        )

    async def explain(
        self,
        entity_id: str,
        *,
        question: str | None = None,
        paper_id: str | None = None,
        synthesize: bool = True,
    ) -> ContextualExplanation | None:
        summary = await self._graph.get_entity_summary(entity_id)
        if summary is None:
            return None

        canonical_name = str(summary["canonical_name"])
        entity_type = EntityType(summary["entity_type"])
        description = str(summary.get("description") or "")

        facts = await self._graph.get_entity_facts(entity_id, paper_id=paper_id, limit=25)
        doc_filter = [paper_id] if paper_id else None
        passages = await self._passages.search_passages(
            f"{canonical_name} {question or ''}".strip(),
            document_ids=doc_filter,
            top_k=5,
        )

        uncertainty_notes: list[str] = []
        if entity_type == EntityType.PAPER and not summary.get("ingested", False):
            uncertainty_notes.append(
                "This cited paper has not been ingested yet; only citation metadata/abstract is available."
            )
        if not facts:
            uncertainty_notes.append("No verified graph relationships found for this entity.")
        if not passages:
            uncertainty_notes.append("No indexed full-text passages matched this entity.")

        generated: str | None = None
        if self._chain is not None and synthesize and (facts or passages or description):
            facts_text = "\n".join(
                f"- {f.get('source_name')} -[{f.get('relationship_type')}]-> {f.get('target_name')} "
                f"(doc={f.get('source_document_id')}, p. {f.get('page_number')}, {f.get('section')}, "
                f"conf={f.get('confidence')}, {'inferred' if f.get('is_inferred') else 'explicit'}): "
                f"{f.get('supporting_evidence')}"
                for f in facts
            ) or "None"
            passages_text = "\n".join(
                f"- [{p.paper_title or p.document_id}, p. {p.page_number}, {p.section}]: {p.excerpt}"
                for p in passages
            ) or "None"
            generated = await self._chain.ainvoke(
                {
                    "canonical_name": canonical_name,
                    "entity_type": entity_type.value,
                    "description": description or "None",
                    "question": question or f"Explain {canonical_name} and its role in the indexed papers.",
                    "facts_text": facts_text,
                    "passages_text": passages_text,
                }
            )
        elif self._chain is None and question:
            uncertainty_notes.append(
                "LLM synthesis is not configured; showing extracted graph facts and passages only."
            )

        return ContextualExplanation(
            entity_id=entity_id,
            canonical_name=canonical_name,
            entity_type=entity_type,
            extracted_facts=facts,
            passages=passages,
            generated_explanation=generated,
            uncertainty_notes=uncertainty_notes,
        )
