import re
from typing import Sequence

from pydantic import BaseModel, Field

from athena.kg.schemas import ExtractedEntity, ExtractedRelationship
from athena.research.models import PaperPage

_HYPHEN_WRAP_RE = re.compile(r"-\s*\n\s*")
_NON_ALNUM_SPACE_RE = re.compile(r"[^\w\s-]")


def normalize_for_evidence_match(text: str) -> str:
    """Normalize PDF line-wrap hyphens, punctuation spacing, and case for quote verification."""
    unwrapped = _HYPHEN_WRAP_RE.sub("-", text)
    collapsed = " ".join(unwrapped.split()).lower()
    return _NON_ALNUM_SPACE_RE.sub("", collapsed)


def _token_overlap_ratio(quote_norm: str, page_norm: str) -> float:
    quote_tokens = [tok for tok in quote_norm.split() if len(tok) > 2]
    if not quote_tokens:
        return 0.0
    page_token_set = set(page_norm.split())
    hits = sum(1 for tok in quote_tokens if tok in page_token_set)
    return hits / len(quote_tokens)


class RejectedRelationship(BaseModel):
    """Candidate relationship dropped by deterministic evidence validation."""

    relationship: ExtractedRelationship
    reason: str


class EvidenceValidationResult(BaseModel):
    """Result of deterministic validation over candidate relationships."""

    validated: list[ExtractedRelationship] = Field(default_factory=list)
    rejected: list[RejectedRelationship] = Field(default_factory=list)


class EvidenceValidator:
    """Deterministic Stage 8 gate ensuring edges are grounded in actual paper text."""

    def __init__(
        self,
        *,
        min_confidence: float = 0.45,
        min_token_overlap: float = 0.85,
    ) -> None:
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0.0 and 1.0")
        if not 0.0 <= min_token_overlap <= 1.0:
            raise ValueError("min_token_overlap must be between 0.0 and 1.0")
        self._min_confidence = min_confidence
        self._min_token_overlap = min_token_overlap

    def validate(
        self,
        relationships: Sequence[ExtractedRelationship],
        *,
        entities: Sequence[ExtractedEntity],
        pages: Sequence[PaperPage],
    ) -> EvidenceValidationResult:
        """Validate endpoints, confidence, and supporting_evidence presence in paper pages."""
        known_names = self._build_entity_lookup(entities)
        normalized_pages = {
            p.page_number: normalize_for_evidence_match(p.text) for p in pages
        }

        validated: list[ExtractedRelationship] = []
        rejected: list[RejectedRelationship] = []

        for rel in relationships:
            src_key = rel.source_entity.strip().lower()
            dst_key = rel.target_entity.strip().lower()

            if src_key == dst_key:
                rejected.append(
                    RejectedRelationship(
                        relationship=rel, reason="Self-referential relationship rejected."
                    )
                )
                continue

            if src_key not in known_names or dst_key not in known_names:
                rejected.append(
                    RejectedRelationship(
                        relationship=rel,
                        reason="Source or target entity not present in extracted entities.",
                    )
                )
                continue

            if rel.confidence < self._min_confidence:
                rejected.append(
                    RejectedRelationship(
                        relationship=rel,
                        reason=f"Confidence {rel.confidence:.2f} below threshold {self._min_confidence:.2f}.",
                    )
                )
                continue

            matched_page = self._find_grounded_page(
                rel.supporting_evidence,
                claimed_page=rel.page_number,
                normalized_pages=normalized_pages,
            )
            if matched_page is None:
                rejected.append(
                    RejectedRelationship(
                        relationship=rel,
                        reason="supporting_evidence could not be verified in paper text.",
                    )
                )
                continue

            if matched_page != rel.page_number:
                rel = rel.model_copy(update={"page_number": matched_page})
            validated.append(rel)

        return EvidenceValidationResult(validated=validated, rejected=rejected)

    @staticmethod
    def _build_entity_lookup(entities: Sequence[ExtractedEntity]) -> set[str]:
        names: set[str] = set()
        for ent in entities:
            names.add(ent.canonical_name.strip().lower())
            for alias in ent.aliases:
                cleaned = alias.strip().lower()
                if cleaned:
                    names.add(cleaned)
        return names

    def _find_grounded_page(
        self,
        evidence: str,
        *,
        claimed_page: int,
        normalized_pages: dict[int, str],
    ) -> int | None:
        quote_norm = normalize_for_evidence_match(evidence)
        if not quote_norm:
            return None

        # 1. Exact normalized substring check on claimed page first, then any page
        ordered_pages = [claimed_page] + [
            p for p in sorted(normalized_pages) if p != claimed_page
        ]
        for page_num in ordered_pages:
            page_text = normalized_pages.get(page_num, "")
            if quote_norm in page_text:
                return page_num

        # 2. High token-overlap fallback (handles minor OCR/formatting artifacts)
        best_page: int | None = None
        best_score = 0.0
        for page_num in ordered_pages:
            page_text = normalized_pages.get(page_num, "")
            score = _token_overlap_ratio(quote_norm, page_text)
            if score >= self._min_token_overlap and score > best_score:
                best_score = score
                best_page = page_num
        return best_page
