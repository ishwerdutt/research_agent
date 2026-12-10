from typing import Literal, Protocol, Sequence
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from athena.kg.resolution.normalizer import (
    extract_parenthetical_aliases,
    normalize_entity_name,
)
from athena.kg.schemas import EntityType, ExtractedEntity

_DISAMBIGUATION_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are a knowledge-graph entity disambiguator.\n"
            "Decide whether a candidate entity extracted from a paper refers to the exact same "
            "real-world technical entity as an existing graph node.\n"
            "Only set same_entity=true when confident they are identical; do not merge distinct "
            "versions or merely related concepts.",
        ),
        (
            "human",
            "Candidate Name: {candidate_name}\n"
            "Candidate Type: {candidate_type}\n"
            "Candidate Description/Context: {candidate_context}\n\n"
            "Existing Node Name: {target_name}\n"
            "Existing Node Aliases: {target_aliases}\n"
            "Existing Node Description: {target_description}",
        ),
    ]
)


class ExistingEntityRecord(BaseModel):
    """Lightweight projection of an existing Neo4j entity used during resolution."""

    id: str
    entity_type: EntityType
    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    doi: str | None = None


class EntityCatalogProtocol(Protocol):
    """Lookup abstraction over Neo4j + Qdrant for candidate entity matching."""

    async def find_exact_or_alias(
        self, normalized_names: Sequence[str], entity_type: EntityType
    ) -> ExistingEntityRecord | None: ...

    async def search_similar_vectors(
        self, query_text: str, entity_type: EntityType, *, top_k: int = 5
    ) -> list[tuple[ExistingEntityRecord, float]]: ...


class MergeDisambiguationDecision(BaseModel):
    """Structured LLM disambiguation verdict."""

    same_entity: bool
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(min_length=1)


class ResolvedEntity(BaseModel):
    """Entity mapped either to an existing graph node ID or a newly assigned ID."""

    entity_id: str
    canonical_name: str
    entity_type: EntityType
    description: str = ""
    aliases: list[str] = Field(default_factory=list)
    source_text: str
    source_page: int = Field(ge=1)
    source_section: str
    action: Literal["create_new", "merge_existing"]


class PendingMergeItem(BaseModel):
    """Ambiguous candidate merge queued for human-in-the-loop approval."""

    merge_id: str = Field(default_factory=lambda: str(uuid4()))
    candidate_name: str
    candidate_type: EntityType
    candidate_context: str
    target_neo4j_id: str
    target_canonical_name: str
    similarity_score: float
    llm_rationale: str = ""


class EntityResolutionResult(BaseModel):
    """Output of Stage 4 entity resolution."""

    resolved_entities: list[ResolvedEntity] = Field(default_factory=list)
    pending_merges: list[PendingMergeItem] = Field(default_factory=list)
    name_to_entity_id: dict[str, str] = Field(default_factory=dict)


class EntityResolver:
    """Multi-stage entity resolver (normalization -> alias -> vector -> LLM -> HITL)."""

    def __init__(
        self,
        catalog: EntityCatalogProtocol,
        *,
        llm: BaseChatModel | None = None,
        auto_merge_threshold: float = 0.94,
        candidate_threshold: float = 0.78,
        llm_merge_confidence: float = 0.85,
    ) -> None:
        self._catalog = catalog
        self._disambiguator = (
            _DISAMBIGUATION_PROMPT | llm.with_structured_output(MergeDisambiguationDecision)
            if llm is not None
            else None
        )
        self._auto_merge_threshold = auto_merge_threshold
        self._candidate_threshold = candidate_threshold
        self._llm_merge_confidence = llm_merge_confidence

    async def resolve_batch(
        self,
        entities: Sequence[ExtractedEntity],
        *,
        document_texts: Sequence[str] = (),
    ) -> EntityResolutionResult:
        """Resolve extracted entities within a document and against the global catalog."""
        acronym_map: dict[str, str] = {}
        for text in document_texts:
            acronym_map.update(extract_parenthetical_aliases(text))

        # Step 1: In-batch deduplication (handles RAG vs Retrieval-Augmented Generation)
        grouped = self._dedupe_in_batch(entities, acronym_map)

        resolved: list[ResolvedEntity] = []
        pending_merges: list[PendingMergeItem] = []
        name_to_id: dict[str, str] = {}

        for rep, all_aliases in grouped:
            norm_names = list(
                dict.fromkeys(
                    [normalize_entity_name(rep.canonical_name)]
                    + [normalize_entity_name(a) for a in all_aliases if a.strip()]
                )
            )
            norm_names = [n for n in norm_names if n]

            # Step 2: Exact canonical / alias lookup in Neo4j
            exact = await self._catalog.find_exact_or_alias(norm_names, rep.entity_type)
            if exact is not None:
                self._record_resolved(
                    resolved, name_to_id, rep, all_aliases, exact.id, exact.canonical_name, "merge_existing"
                )
                continue

            # Step 3: Qdrant vector similarity candidate generation
            query_text = f"{rep.canonical_name}: {rep.description}".strip(": ")
            candidates = await self._catalog.search_similar_vectors(
                query_text, rep.entity_type, top_k=3
            )
            top_match, top_score = candidates[0] if candidates else (None, 0.0)

            if top_match is not None and top_score >= self._auto_merge_threshold:
                self._record_resolved(
                    resolved,
                    name_to_id,
                    rep,
                    all_aliases,
                    top_match.id,
                    top_match.canonical_name,
                    "merge_existing",
                )
                continue

            if top_match is not None and top_score >= self._candidate_threshold:
                decision = await self._disambiguate(rep, top_match)
                if (
                    decision is not None
                    and decision.same_entity
                    and decision.confidence >= self._llm_merge_confidence
                ):
                    self._record_resolved(
                        resolved,
                        name_to_id,
                        rep,
                        all_aliases,
                        top_match.id,
                        top_match.canonical_name,
                        "merge_existing",
                    )
                    continue

                if decision is None or (
                    decision.same_entity and decision.confidence < self._llm_merge_confidence
                ) or (not decision.same_entity and top_score >= 0.86):
                    # Ambiguous: allocate provisional entity and flag HITL merge review
                    new_id = str(uuid4())
                    self._record_resolved(
                        resolved,
                        name_to_id,
                        rep,
                        all_aliases,
                        new_id,
                        rep.canonical_name,
                        "create_new",
                    )
                    pending_merges.append(
                        PendingMergeItem(
                            candidate_name=rep.canonical_name,
                            candidate_type=rep.entity_type,
                            candidate_context=rep.source_text,
                            target_neo4j_id=top_match.id,
                            target_canonical_name=top_match.canonical_name,
                            similarity_score=top_score,
                            llm_rationale=decision.rationale if decision else "No LLM disambiguator configured.",
                        )
                    )
                    continue

            # Step 4: Clearly distinct entity -> create new node
            new_id = str(uuid4())
            self._record_resolved(
                resolved, name_to_id, rep, all_aliases, new_id, rep.canonical_name, "create_new"
            )

        return EntityResolutionResult(
            resolved_entities=resolved,
            pending_merges=pending_merges,
            name_to_entity_id=name_to_id,
        )

    def _dedupe_in_batch(
        self, entities: Sequence[ExtractedEntity], acronym_map: dict[str, str]
    ) -> list[tuple[ExtractedEntity, list[str]]]:
        buckets: dict[tuple[EntityType, str], tuple[ExtractedEntity, list[str]]] = {}

        for ent in entities:
            norm = normalize_entity_name(ent.canonical_name)
            # Map acronym to full term if detected in document text
            expanded = acronym_map.get(norm)
            key_name = normalize_entity_name(expanded) if expanded else norm
            key = (ent.entity_type, key_name)

            # Check if any alias already matches an existing bucket of same type
            matched_key: tuple[EntityType, str] | None = key if key in buckets else None
            if matched_key is None:
                alias_norms = {normalize_entity_name(a) for a in ent.aliases if a.strip()}
                alias_norms.add(norm)
                for existing_key, (existing_rep, existing_aliases) in buckets.items():
                    if existing_key[0] != ent.entity_type:
                        continue
                    existing_norms = {
                        normalize_entity_name(existing_rep.canonical_name),
                        *{normalize_entity_name(a) for a in existing_aliases},
                    }
                    if alias_norms & existing_norms:
                        matched_key = existing_key
                        break

            if matched_key is None:
                initial_aliases = list(dict.fromkeys([*ent.aliases]))
                if expanded and ent.canonical_name not in initial_aliases:
                    initial_aliases.append(ent.canonical_name)
                rep = (
                    ent.model_copy(update={"canonical_name": expanded})
                    if expanded
                    else ent
                )
                buckets[key] = (rep, initial_aliases)
            else:
                rep, aliases = buckets[matched_key]
                for candidate_name in [ent.canonical_name, *ent.aliases]:
                    if (
                        candidate_name
                        and normalize_entity_name(candidate_name)
                        != normalize_entity_name(rep.canonical_name)
                        and candidate_name not in aliases
                    ):
                        aliases.append(candidate_name)
                # Prefer longer/richer description
                if len(ent.description) > len(rep.description):
                    rep = rep.model_copy(update={"description": ent.description})
                    buckets[matched_key] = (rep, aliases)

        return list(buckets.values())

    async def _disambiguate(
        self, candidate: ExtractedEntity, target: ExistingEntityRecord
    ) -> MergeDisambiguationDecision | None:
        if self._disambiguator is None:
            return None
        result = await self._disambiguator.ainvoke(
            {
                "candidate_name": candidate.canonical_name,
                "candidate_type": candidate.entity_type.value,
                "candidate_context": f"{candidate.description} | Quote: {candidate.source_text}",
                "target_name": target.canonical_name,
                "target_aliases": ", ".join(target.aliases) or "None",
                "target_description": target.description or "None",
            }
        )
        return (
            result
            if isinstance(result, MergeDisambiguationDecision)
            else MergeDisambiguationDecision.model_validate(result)
        )

    @staticmethod
    def _record_resolved(
        resolved: list[ResolvedEntity],
        name_to_id: dict[str, str],
        rep: ExtractedEntity,
        aliases: list[str],
        entity_id: str,
        canonical_name: str,
        action: Literal["create_new", "merge_existing"],
    ) -> None:
        resolved.append(
            ResolvedEntity(
                entity_id=entity_id,
                canonical_name=canonical_name,
                entity_type=rep.entity_type,
                description=rep.description,
                aliases=aliases,
                source_text=rep.source_text,
                source_page=rep.source_page,
                source_section=rep.source_section,
                action=action,
            )
        )
        for name in [canonical_name, rep.canonical_name, *aliases]:
            cleaned = name.strip().lower()
            if cleaned:
                name_to_id[cleaned] = entity_id
