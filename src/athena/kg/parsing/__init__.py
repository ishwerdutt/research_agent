"""Stage 1 academic PDF ingestion, GROBID TEI XML parsing, and page-preserving chunking."""

from athena.kg.parsing.grobid_client import GrobidClient, GrobidParsedDocument, parse_tei_xml
from athena.kg.parsing.models import (
    ExtractedPaperMetadata,
    InlineCitationContext,
    LoadedPaperBundle,
    RawReference,
)
from athena.kg.parsing.pipeline_loader import DocumentIngestionLoader

__all__ = [
    "DocumentIngestionLoader",
    "ExtractedPaperMetadata",
    "GrobidClient",
    "GrobidParsedDocument",
    "InlineCitationContext",
    "LoadedPaperBundle",
    "RawReference",
    "parse_tei_xml",
]
