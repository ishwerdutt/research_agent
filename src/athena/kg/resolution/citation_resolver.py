import asyncio
from typing import Any, Protocol, Sequence
from urllib.parse import quote
from uuid import uuid4

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from athena.kg.parsing.models import InlineCitationContext, RawReference
from athena.kg.resolution.normalizer import normalize_entity_name
from athena.kg.schemas import CitationPurpose, PaperNode

_PURPOSE_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "Classify why the citing paper references the cited paper based on the inline context.\n"
            "Choose exactly one purpose:\n"
            "- Background\n"
            "- Methodology\n"
            "- Comparison\n"
            "- Extension\n"
            "- Criticism\n"
            "- Dataset or benchmark reference",
        ),
        (
            "human",
            "Citing Paper: {citing_title}\n"
            "Cited Paper: {cited_title}\n"
            "Section: {section}\n"
            "Citation Context: {context_text}",
        ),
    ]
)

_S2_FIELDS = "paperId,externalIds,title,abstract,year,venue,authors,citationCount"


class ExternalPaperMetadata(BaseModel):
    """Normalized metadata fetched from Semantic Scholar or Crossref."""

    title: str
    authors: list[str] = Field(default_factory=list)
    publication_year: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    semantic_scholar_id: str | None = None
    venue: str | None = None
    abstract: str = ""
    provider: str


class MetadataCacheProtocol(Protocol):
    """Cache abstraction backed by PostgreSQL external_metadata_cache or dict in tests."""

    async def get(self, lookup_key: str) -> dict[str, Any] | None: ...

    async def set(self, lookup_key: str, provider: str, payload: dict[str, Any]) -> None: ...


class PaperLookupProtocol(Protocol):
    """Lookup abstraction over Neo4j Paper nodes."""

    async def find_paper(
        self, *, doi: str | None, normalized_title: str
    ) -> PaperNode | None: ...


class CitationPurposeVerdict(BaseModel):
    """Structured LLM classification for citation intent."""

    purpose: CitationPurpose
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = ""


class ResolvedCitation(BaseModel):
    """Resolved citation ready to create a Paper stub (if new) and CITES edge."""

    ref_id: str
    target_paper: PaperNode
    already_in_graph: bool
    citation_purpose: CitationPurpose
    citation_marker: str | None = None
    supporting_evidence: str
    page_number: int = Field(ge=1)
    section: str = ""
    confidence: float = Field(ge=0.0, le=1.0)


def _classify_purpose_heuristic(context_text: str, section: str) -> CitationPurpose:
    lowered = f"{section} {context_text}".lower()
    if any(
        w in lowered
        for w in ("dataset", "benchmark", "corpus", "evaluated on", "evaluation")
    ):
        return CitationPurpose.DATASET_OR_BENCHMARK
    if any(w in lowered for w in ("limitation", "fail", "drawback", "however", "unlike", "critique")):
        return CitationPurpose.CRITICISM
    if any(
        w in lowered
        for w in ("extend", "build upon", "builds upon", "builds on", "adapted from", "inspired by")
    ):
        return CitationPurpose.EXTENSION
    if any(w in lowered for w in ("outperform", "compare", "baseline", "versus", "vs.")):
        return CitationPurpose.COMPARISON
    if any(w in lowered for w in ("method", "use ", "using ", "adopt", "architecture", "algorithm")):
        return CitationPurpose.METHODOLOGY
    return CitationPurpose.BACKGROUND


class CitationPurposeClassifier:
    """Classifies citation intent via LangChain structured output with deterministic fallback."""

    def __init__(self, llm: BaseChatModel | None = None) -> None:
        self._chain = (
            _PURPOSE_PROMPT | llm.with_structured_output(CitationPurposeVerdict)
            if llm is not None
            else None
        )

    async def classify(
        self,
        *,
        citing_title: str,
        cited_title: str,
        context_text: str,
        section: str,
    ) -> CitationPurposeVerdict:
        if self._chain is None:
            return CitationPurposeVerdict(
                purpose=_classify_purpose_heuristic(context_text, section),
                confidence=0.7,
                rationale="Deterministic keyword heuristic.",
            )
        result = await self._chain.ainvoke(
            {
                "citing_title": citing_title,
                "cited_title": cited_title,
                "context_text": context_text,
                "section": section,
            }
        )
        return (
            result
            if isinstance(result, CitationPurposeVerdict)
            else CitationPurposeVerdict.model_validate(result)
        )


class AcademicMetadataClient:
    """Async client resolving citation metadata via Semantic Scholar and Crossref."""

    def __init__(
        self,
        *,
        s2_api_key: str | None = None,
        crossref_mailto: str | None = None,
        cache: MetadataCacheProtocol | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._s2_api_key = s2_api_key
        self._crossref_mailto = crossref_mailto
        self._cache = cache
        self._http_client = http_client

    async def resolve(
        self,
        *,
        doi: str | None = None,
        title: str = "",
        http_client: httpx.AsyncClient | None = None,
    ) -> ExternalPaperMetadata | None:
        clean_doi = doi.strip() if doi else None
        clean_title = " ".join(title.split())
        cache_key = (
            f"doi:{clean_doi.lower()}"
            if clean_doi
            else f"title:{normalize_entity_name(clean_title)}"
        )
        if not clean_doi and not clean_title:
            return None

        if self._cache is not None:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                return ExternalPaperMetadata.model_validate(cached)

        resolved: ExternalPaperMetadata | None = None
        if clean_doi:
            resolved = await self._fetch_crossref_by_doi(clean_doi, http_client=http_client)
            if resolved is None or not resolved.abstract:
                s2 = await self._fetch_s2_by_doi(clean_doi, http_client=http_client)
                if s2 is not None:
                    resolved = self._merge_metadata(resolved, s2)
        elif clean_title:
            candidate = await self._fetch_s2_by_title(clean_title, http_client=http_client)
            if candidate is None:
                candidate = await self._fetch_crossref_by_title(clean_title, http_client=http_client)
            if candidate is not None and self._title_matches(clean_title, candidate.title):
                resolved = candidate

        if resolved is not None and self._cache is not None:
            await self._cache.set(
                cache_key, resolved.provider, resolved.model_dump(mode="json")
            )
        return resolved

    @staticmethod
    def _title_matches(query_title: str, returned_title: str) -> bool:
        q_toks = set(normalize_entity_name(query_title).split())
        r_toks = set(normalize_entity_name(returned_title).split())
        if not q_toks or not r_toks:
            return False
        overlap = len(q_toks & r_toks) / len(q_toks | r_toks)
        return overlap >= 0.6

    async def _get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any] | None:
        client = http_client or self._http_client
        try:
            if client is not None:
                resp = await client.get(url, params=params, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=4.0) as tmp_client:
                    resp = await tmp_client.get(url, params=params, headers=headers)
            if resp.status_code != 200:
                return None
            return resp.json()
        except httpx.HTTPError:
            return None

    async def _fetch_crossref_by_doi(
        self, doi: str, *, http_client: httpx.AsyncClient | None = None
    ) -> ExternalPaperMetadata | None:
        headers = (
            {"User-Agent": f"AthenaKG/0.1 (mailto:{self._crossref_mailto})"}
            if self._crossref_mailto
            else {}
        )
        encoded_doi = quote(doi, safe="")
        data = await self._get_json(
            f"https://api.crossref.org/works/{encoded_doi}",
            headers=headers,
            http_client=http_client,
        )
        msg = data.get("message") if isinstance(data, dict) else None
        if not isinstance(msg, dict):
            return None
        return self._parse_crossref_work(msg, fallback_doi=doi)

    async def _fetch_crossref_by_title(
        self, title: str, *, http_client: httpx.AsyncClient | None = None
    ) -> ExternalPaperMetadata | None:
        headers = (
            {"User-Agent": f"AthenaKG/0.1 (mailto:{self._crossref_mailto})"}
            if self._crossref_mailto
            else {}
        )
        data = await self._get_json(
            "https://api.crossref.org/works",
            params={"query.title": title, "rows": 1},
            headers=headers,
            http_client=http_client,
        )
        items = (data or {}).get("message", {}).get("items", [])
        if not items:
            return None
        return self._parse_crossref_work(items[0])

    @staticmethod
    def _parse_crossref_work(
        work: dict[str, Any], *, fallback_doi: str | None = None
    ) -> ExternalPaperMetadata | None:
        titles = work.get("title") or []
        title = str(titles[0]).strip() if titles else ""
        if not title:
            return None
        authors = [
            " ".join(part for part in (a.get("given", ""), a.get("family", "")) if part).strip()
            for a in work.get("author", [])
            if isinstance(a, dict)
        ]
        date_parts = (work.get("published", {}) or work.get("issued", {})).get("date-parts", [[]])
        year: int | None = None
        if date_parts and date_parts[0]:
            try:
                year = int(date_parts[0][0])
            except (TypeError, ValueError):
                year = None
        container = work.get("container-title") or []
        return ExternalPaperMetadata(
            title=title,
            authors=[a for a in authors if a],
            publication_year=year,
            doi=work.get("DOI") or fallback_doi,
            venue=str(container[0]).strip() if container else None,
            abstract=str(work.get("abstract") or "").strip(),
            provider="crossref",
        )

    async def _fetch_s2_by_doi(
        self, doi: str, *, http_client: httpx.AsyncClient | None = None
    ) -> ExternalPaperMetadata | None:
        headers = {"x-api-key": self._s2_api_key} if self._s2_api_key else {}
        encoded_doi = quote(doi, safe="")
        data = await self._get_json(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{encoded_doi}",
            params={"fields": _S2_FIELDS},
            headers=headers,
            http_client=http_client,
        )
        return self._parse_s2_paper(data) if isinstance(data, dict) else None

    async def _fetch_s2_by_title(
        self, title: str, *, http_client: httpx.AsyncClient | None = None
    ) -> ExternalPaperMetadata | None:
        headers = {"x-api-key": self._s2_api_key} if self._s2_api_key else {}
        data = await self._get_json(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params={"query": title, "limit": 1, "fields": _S2_FIELDS},
            headers=headers,
            http_client=http_client,
        )
        items = (data or {}).get("data", [])
        if not items:
            return None
        return self._parse_s2_paper(items[0])

    @staticmethod
    def _parse_s2_paper(paper: dict[str, Any]) -> ExternalPaperMetadata | None:
        title = str(paper.get("title") or "").strip()
        if not title:
            return None
        ext_ids = paper.get("externalIds") or {}
        authors = [
            str(a.get("name", "")).strip()
            for a in paper.get("authors", [])
            if isinstance(a, dict) and a.get("name")
        ]
        return ExternalPaperMetadata(
            title=title,
            authors=authors,
            publication_year=paper.get("year"),
            doi=ext_ids.get("DOI"),
            arxiv_id=ext_ids.get("ArXiv"),
            semantic_scholar_id=paper.get("paperId"),
            venue=paper.get("venue") or None,
            abstract=str(paper.get("abstract") or "").strip(),
            provider="semantic_scholar",
        )

    @staticmethod
    def _merge_metadata(
        primary: ExternalPaperMetadata | None, secondary: ExternalPaperMetadata
    ) -> ExternalPaperMetadata:
        if primary is None:
            return secondary
        return primary.model_copy(
            update={
                "abstract": primary.abstract or secondary.abstract,
                "authors": primary.authors or secondary.authors,
                "arxiv_id": primary.arxiv_id or secondary.arxiv_id,
                "semantic_scholar_id": primary.semantic_scholar_id or secondary.semantic_scholar_id,
                "venue": primary.venue or secondary.venue,
                "publication_year": primary.publication_year or secondary.publication_year,
            }
        )


class CitationResolver:
    """Resolves bibliography references against Neo4j and external academic APIs."""

    def __init__(
        self,
        *,
        paper_lookup: PaperLookupProtocol,
        metadata_client: AcademicMetadataClient,
        purpose_classifier: CitationPurposeClassifier,
    ) -> None:
        self._paper_lookup = paper_lookup
        self._metadata_client = metadata_client
        self._purpose_classifier = purpose_classifier

    async def resolve_citations(
        self,
        *,
        citing_title: str,
        references: Sequence[RawReference],
        inline_contexts: Sequence[InlineCitationContext],
    ) -> list[ResolvedCitation]:
        contexts_by_ref: dict[str, list[InlineCitationContext]] = {}
        for ctx in inline_contexts:
            contexts_by_ref.setdefault(ctx.ref_id, []).append(ctx)

        api_semaphore = asyncio.Semaphore(8)
        llm_semaphore = asyncio.Semaphore(6)

        async def _resolve_single_ref(
            ref: RawReference, client: httpx.AsyncClient | None
        ) -> list[ResolvedCitation]:
            preliminary_title = ref.title or ref.raw_text[:120] or f"Reference {ref.ref_id}"
            existing = await self._paper_lookup.find_paper(
                doi=ref.doi, normalized_title=normalize_entity_name(preliminary_title)
            )
            if existing is not None and existing.ingested:
                target_paper = existing
                already_in_graph = True
                title = existing.title
            else:
                async with api_semaphore:
                    ext = await self._metadata_client.resolve(
                        doi=ref.doi, title=ref.title, http_client=client
                    )
                title = (ext.title if ext else "") or preliminary_title
                doi = (ext.doi if ext else None) or ref.doi

                if existing is None:
                    existing = await self._paper_lookup.find_paper(
                        doi=doi, normalized_title=normalize_entity_name(title)
                    )
                if existing is not None:
                    target_paper = existing
                    already_in_graph = True
                else:
                    target_paper = PaperNode(
                        id=str(uuid4()),
                        canonical_name=title,
                        title=title,
                        abstract=ext.abstract if ext else "",
                        doi=doi,
                        arxiv_id=ext.arxiv_id if ext else None,
                        semantic_scholar_id=ext.semantic_scholar_id if ext else None,
                        publication_year=(ext.publication_year if ext else None) or ref.publication_year,
                        venue=(ext.venue if ext else None) or ref.venue,
                        ingested=False,  # Metadata/abstract alone never implies full ingestion
                        metadata={"authors": (ext.authors if ext else []) or ref.authors},
                    )
                    already_in_graph = False

            ref_contexts = contexts_by_ref.get(ref.ref_id)
            if not ref_contexts:
                fallback_evidence = ref.raw_text.strip() or f"Listed in References: {title}"
                return [
                    ResolvedCitation(
                        ref_id=ref.ref_id,
                        target_paper=target_paper,
                        already_in_graph=already_in_graph,
                        citation_purpose=CitationPurpose.BACKGROUND,
                        citation_marker=ref.citation_marker,
                        supporting_evidence=fallback_evidence,
                        page_number=1,
                        section="References",
                        confidence=0.65,
                    )
                ]

            async def _classify_ctx(ctx: InlineCitationContext) -> ResolvedCitation:
                async with llm_semaphore:
                    verdict = await self._purpose_classifier.classify(
                        citing_title=citing_title,
                        cited_title=title,
                        context_text=ctx.context_text,
                        section=ctx.section,
                    )
                return ResolvedCitation(
                    ref_id=ref.ref_id,
                    target_paper=target_paper,
                    already_in_graph=already_in_graph,
                    citation_purpose=verdict.purpose,
                    citation_marker=ctx.citation_marker or ref.citation_marker,
                    supporting_evidence=ctx.context_text,
                    page_number=ctx.page_number,
                    section=ctx.section,
                    confidence=verdict.confidence,
                )

            return list(await asyncio.gather(*(_classify_ctx(ctx) for ctx in ref_contexts)))

        if self._metadata_client._http_client is None:
            async with httpx.AsyncClient(timeout=4.0) as local_client:
                batches = await asyncio.gather(
                    *(_resolve_single_ref(ref, local_client) for ref in references)
                )
        else:
            batches = await asyncio.gather(
                *(_resolve_single_ref(ref, None) for ref in references)
            )

        return [item for batch in batches for item in batch]
