import re
from typing import Sequence
import unicodedata

from pydantic import BaseModel, Field

from athena.kg.schemas import ExtractedEntity, ExtractedRelationship
from athena.research.models import PaperPage

_HYPHEN_WRAP_RE = re.compile(r"-\s*\n\s*")
_NON_EVIDENCE_PUNCT_RE = re.compile(r"[^\w\s%+\-−<>=.,/]")
_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
        "been", "being", "have", "has", "had", "into", "over", "than", "then",
        "when", "where", "which", "while", "who", "whom", "whose", "both", "each",
        "more", "most", "such", "also", "very", "can", "could", "should", "would",
        "may", "might", "will", "shall", "our", "their", "its", "his", "her",
    }
)
_NEGATION_WORDS = frozenset({"not", "no", "never", "neither", "nor", "without", "fails", "failed", "cannot"})
_NUMBER_TOKEN_RE = re.compile(r"[+\-−]?\d+(?:\.\d+)?%?")


def normalize_for_evidence_match(text: str) -> str:
    """Normalize PDF ligatures, soft hyphens, line-wrap hyphens, and whitespace while keeping math signs/numbers."""
    normalized = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    unwrapped = _HYPHEN_WRAP_RE.sub("", normalized)
    collapsed = " ".join(unwrapped.split()).lower()
    collapsed = collapsed.replace("\u2212", "-")
    return _NON_EVIDENCE_PUNCT_RE.sub("", collapsed)


def _content_tokens(text_norm: str) -> list[str]:
    return [
        tok
        for tok in text_norm.split()
        if tok not in _STOP_WORDS and (len(tok) > 2 or any(ch.isdigit() for ch in tok) or tok in _NEGATION_WORDS)
    ]


def _negation_count(text_norm: str) -> int:
    return sum(1 for tok in re.findall(r"[a-z']+", text_norm) if tok in _NEGATION_WORDS)


def _has_leading_negation_flip(quote_norm: str, page_norm: str, match_idx: int) -> bool:
    prefix = page_norm[max(0, match_idx - 24) : match_idx]
    prefix_words = re.findall(r"[a-z']+", prefix)[-3:]
    if any(w in _NEGATION_WORDS for w in prefix_words) and _negation_count(quote_norm) == 0:
        return True
    return False


def _token_overlap_ratio(quote_norm: str, page_norm: str) -> float:
    quote_tokens = _content_tokens(quote_norm)
    if len(quote_tokens) < 3:
        return 0.0
    # Require numeric/sign literals present in quote to appear on page verbatim.
    quote_nums = set(_NUMBER_TOKEN_RE.findall(quote_norm))
    page_nums = set(_NUMBER_TOKEN_RE.findall(page_norm))
    if not quote_nums.issubset(page_nums):
        return 0.0
    unique_quote = list(dict.fromkeys(quote_tokens))
    page_tokens = page_norm.split()
    page_token_set = set(page_tokens)
    hits = sum(1 for tok in unique_quote if tok in page_token_set)
    score = hits / len(unique_quote)
    if score <= 0.0:
        return 0.0
    # Guard against negation polarity mismatch against the best local window on the page.
    if _negation_count(quote_norm) > 0 and _negation_count(page_norm) == 0:
        return 0.0
    window = max(len(quote_tokens) * 2, 16)
    if len(page_tokens) > window:
        best_local = 0.0
        for start in range(0, len(page_tokens) - window + 1, max(4, window // 4)):
            slice_tokens = page_tokens[start : start + window]
            slice_set = set(slice_tokens)
            local_hits = sum(1 for tok in unique_quote if tok in slice_set)
            local_score = local_hits / len(unique_quote)
            if local_score > best_local:
                slice_neg = _negation_count(" ".join(slice_tokens))
                if (_negation_count(quote_norm) > 0) == (slice_neg > 0):
                    best_local = local_score
        return best_local
    if (_negation_count(quote_norm) > 0) != (_negation_count(page_norm) > 0):
        return 0.0
    return score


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
        min_inferred_confidence: float = 0.65,
        min_token_overlap: float = 0.85,
    ) -> None:
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0.0 and 1.0")
        if not 0.0 <= min_inferred_confidence <= 1.0:
            raise ValueError("min_inferred_confidence must be between 0.0 and 1.0")
        if not 0.0 <= min_token_overlap <= 1.0:
            raise ValueError("min_token_overlap must be between 0.0 and 1.0")
        self._min_confidence = min_confidence
        self._min_inferred_confidence = min_inferred_confidence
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

            threshold = (
                self._min_inferred_confidence if rel.is_inferred else self._min_confidence
            )
            if rel.confidence < threshold:
                rejected.append(
                    RejectedRelationship(
                        relationship=rel,
                        reason=f"Confidence {rel.confidence:.2f} below threshold {threshold:.2f}.",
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
            idx = page_text.find(quote_norm)
            if idx != -1 and not _has_leading_negation_flip(quote_norm, page_text, idx):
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
