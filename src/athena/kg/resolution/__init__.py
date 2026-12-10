"""Stage 4 & 5 Entity Resolution and Citation Intelligence components."""

from athena.kg.resolution.citation_resolver import (
    AcademicMetadataClient,
    CitationPurposeClassifier,
    CitationPurposeVerdict,
    CitationResolver,
    ExternalPaperMetadata,
    MetadataCacheProtocol,
    PaperLookupProtocol,
    ResolvedCitation,
)
from athena.kg.resolution.entity_resolver import (
    EntityCatalogProtocol,
    EntityResolutionResult,
    EntityResolver,
    ExistingEntityRecord,
    MergeDisambiguationDecision,
    PendingMergeItem,
    ResolvedEntity,
)
from athena.kg.resolution.normalizer import (
    extract_parenthetical_aliases,
    jaccard_token_similarity,
    normalize_entity_name,
)

__all__ = [
    "AcademicMetadataClient",
    "CitationPurposeClassifier",
    "CitationPurposeVerdict",
    "CitationResolver",
    "EntityCatalogProtocol",
    "EntityResolutionResult",
    "EntityResolver",
    "ExistingEntityRecord",
    "ExternalPaperMetadata",
    "MergeDisambiguationDecision",
    "MetadataCacheProtocol",
    "PaperLookupProtocol",
    "PendingMergeItem",
    "ResolvedCitation",
    "ResolvedEntity",
    "extract_parenthetical_aliases",
    "jaccard_token_similarity",
    "normalize_entity_name",
]
