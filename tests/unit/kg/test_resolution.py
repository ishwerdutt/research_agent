from typing import Any, Sequence

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
import pytest

from athena.kg.parsing.models import InlineCitationContext, RawReference
from athena.kg.resolution import (
    AcademicMetadataClient,
    CitationPurposeClassifier,
    CitationResolver,
    EntityResolver,
    ExistingEntityRecord,
    MergeDisambiguationDecision,
    extract_parenthetical_aliases,
    normalize_entity_name,
)
from athena.kg.schemas import CitationPurpose, EntityType, ExtractedEntity, PaperNode


class _FakeCatalog:
    def __init__(
        self,
        *,
        exact_map: dict[tuple[EntityType, str], ExistingEntityRecord] | None = None,
        vector_results: dict[str, list[tuple[ExistingEntityRecord, float]]] | None = None,
    ) -> None:
        self._exact_map = exact_map or {}
        self._vector_results = vector_results or {}

    async def find_exact_or_alias(
        self, normalized_names: Sequence[str], entity_type: EntityType
    ) -> ExistingEntityRecord | None:
        for name in normalized_names:
            hit = self._exact_map.get((entity_type, name))
            if hit is not None:
                return hit
        return None

    async def search_similar_vectors(
        self, query_text: str, entity_type: EntityType, *, top_k: int = 5
    ) -> list[tuple[ExistingEntityRecord, float]]:
        for key, matches in self._vector_results.items():
            if key in query_text.lower():
                return matches[:top_k]
        return []


class _FakeLLM(BaseChatModel):
    decision: MergeDisambiguationDecision

    @property
    def _llm_type(self) -> str:
        return "fake-disambiguator"

    def _generate(self, messages: list[Any], stop: Any = None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="{}"))])

    def with_structured_output(self, schema: type[Any], **kwargs: Any) -> Any:
        async def _invoke(_: Any) -> Any:
            return self.decision

        return RunnableLambda(_invoke)


class _InMemoryCache:
    def __init__(self) -> None:
        self.store: dict[str, dict[str, Any]] = {}

    async def get(self, lookup_key: str) -> dict[str, Any] | None:
        return self.store.get(lookup_key)

    async def set(self, lookup_key: str, provider: str, payload: dict[str, Any]) -> None:
        self.store[lookup_key] = payload


class _FakePaperLookup:
    def __init__(self, existing: dict[str, PaperNode]) -> None:
        self._existing = existing

    async def find_paper(
        self, *, doi: str | None, normalized_title: str
    ) -> PaperNode | None:
        if doi and doi.lower() in self._existing:
            return self._existing[doi.lower()]
        return self._existing.get(normalized_title)


def test_normalizer_and_parenthetical_acronym_extraction() -> None:
    assert normalize_entity_name("Retrieval-Augmented Generation") == "retrieval augmented generation"
    assert normalize_entity_name("Retrieval  Augmented_Generation!") == "retrieval augmented generation"

    aliases = extract_parenthetical_aliases(
        "We introduce Retrieval-Augmented Generation (RAG) in Lewis et al. (2020)."
    )
    assert aliases == {"rag": "Retrieval-Augmented Generation"}


@pytest.mark.anyio
async def test_entity_resolver_dedupes_in_batch_and_queues_ambiguous_hitl() -> None:
    existing_faiss = ExistingEntityRecord(
        id="node-faiss",
        entity_type=EntityType.TECHNOLOGY,
        canonical_name="FAISS",
        aliases=["Facebook AI Similarity Search"],
    )
    existing_dense = ExistingEntityRecord(
        id="node-dense-ret",
        entity_type=EntityType.METHOD,
        canonical_name="Dense Retrieval",
        description="Neural bi-encoder passage retrieval",
    )
    catalog = _FakeCatalog(
        exact_map={(EntityType.TECHNOLOGY, "faiss"): existing_faiss},
        vector_results={"dense passage": [(existing_dense, 0.84)]},
    )

    entities = [
        ExtractedEntity(
            canonical_name="RAG",
            entity_type=EntityType.CONCEPT,
            description="",
            source_text="RAG combines retrieval with generation.",
            source_page=1,
            source_section="1 Intro",
        ),
        ExtractedEntity(
            canonical_name="Retrieval-Augmented Generation",
            entity_type=EntityType.CONCEPT,
            description="Hybrid parametric and non-parametric memory model.",
            source_text="Retrieval-Augmented Generation (RAG) improves factual accuracy.",
            source_page=1,
            source_section="1 Intro",
        ),
        ExtractedEntity(
            canonical_name="FAISS",
            entity_type=EntityType.TECHNOLOGY,
            source_text="MIPS uses FAISS.",
            source_page=2,
            source_section="2 Methods",
        ),
        ExtractedEntity(
            canonical_name="Dense Passage Indexing",
            entity_type=EntityType.METHOD,
            description="Dense passage index method",
            source_text="Dense Passage Indexing builds on bi-encoders.",
            source_page=2,
            source_section="2 Methods",
        ),
    ]

    # Without an LLM disambiguator, 0.84 similarity must NOT auto-merge; it queues HITL review
    resolver = EntityResolver(catalog=catalog, llm=None)
    result = await resolver.resolve_batch(
        entities,
        document_texts=["Retrieval-Augmented Generation (RAG) improves factual accuracy."],
    )

    assert len(result.resolved_entities) == 3  # RAG + Retrieval-Augmented Generation collapsed to 1
    assert result.name_to_entity_id["rag"] == result.name_to_entity_id["retrieval-augmented generation"]
    assert result.name_to_entity_id["faiss"] == "node-faiss"
    assert len(result.pending_merges) == 1
    assert result.pending_merges[0].target_neo4j_id == "node-dense-ret"

    # With confident LLM disambiguation, the same 0.84 candidate merges cleanly
    confident_resolver = EntityResolver(
        catalog=catalog,
        llm=_FakeLLM(
            decision=MergeDisambiguationDecision(
                same_entity=True, confidence=0.93, rationale="Equivalent method"
            )
        ),
    )
    res2 = await confident_resolver.resolve_batch([entities[3]])
    assert res2.resolved_entities[0].action == "merge_existing"
    assert res2.resolved_entities[0].entity_id == "node-dense-ret"
    assert res2.pending_merges == []


@pytest.mark.anyio
async def test_citation_resolver_merges_apis_caches_and_preserves_ingested_flag() -> None:
    http_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        if "crossref.org/works/10.18653/dpr" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "title": ["Dense Passage Retrieval for Open-Domain Question Answering"],
                        "author": [{"given": "Vladimir", "family": "Karpukhin"}],
                        "published": {"date-parts": [[2020]]},
                        "container-title": ["EMNLP"],
                        "DOI": "10.18653/dpr",
                    }
                },
            )
        if "semanticscholar.org" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "paperId": "s2-dpr-id",
                    "title": "Dense Passage Retrieval for Open-Domain Question Answering",
                    "abstract": "Retrieval in open-domain QA using dense representations.",
                    "year": 2020,
                    "venue": "EMNLP",
                    "externalIds": {"DOI": "10.18653/dpr", "ArXiv": "2004.04906"},
                    "authors": [{"name": "Vladimir Karpukhin"}],
                },
            )
        return httpx.Response(404)

    cache = _InMemoryCache()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        meta_client = AcademicMetadataClient(cache=cache, http_client=http_client)
        existing_bm25 = PaperNode(
            id="paper-bm25",
            canonical_name="BM25",
            title="Okapi BM25",
            doi="10.1000/bm25",
            ingested=True,
        )
        resolver = CitationResolver(
            paper_lookup=_FakePaperLookup({"10.1000/bm25": existing_bm25}),
            metadata_client=meta_client,
            purpose_classifier=CitationPurposeClassifier(llm=None),
        )

        refs = [
            RawReference(ref_id="b0", doi="10.18653/dpr", title="DPR"),
            RawReference(ref_id="b1", doi="10.1000/bm25", title="BM25"),
        ]
        contexts = [
            InlineCitationContext(
                ref_id="b0",
                citation_marker="[1]",
                context_text="We build upon DPR [1] for dense passage indexing.",
                page_number=2,
                section="2 Methods",
            ),
            InlineCitationContext(
                ref_id="b1",
                citation_marker="[2]",
                context_text="RAG outperforms BM25 [2] baseline on Natural Questions.",
                page_number=4,
                section="4 Results",
            ),
        ]

        resolved = await resolver.resolve_citations(
            citing_title="RAG", references=refs, inline_contexts=contexts
        )
        # Re-resolving same DOI hits Postgres/memory cache -> zero extra HTTP calls
        await meta_client.resolve(doi="10.18653/dpr")

    assert http_calls == 2  # Crossref + S2 for b0; b1 short-circuited on existing ingested paper; 0 on cached repeat
    assert len(resolved) == 2

    dpr_cit, bm25_cit = resolved
    assert dpr_cit.already_in_graph is False
    assert dpr_cit.target_paper.ingested is False  # Stub only!
    assert "dense representations" in dpr_cit.target_paper.abstract
    assert dpr_cit.citation_purpose == CitationPurpose.EXTENSION

    assert bm25_cit.already_in_graph is True
    assert bm25_cit.target_paper.id == "paper-bm25"
    assert bm25_cit.target_paper.ingested is True
    assert bm25_cit.citation_purpose == CitationPurpose.COMPARISON
