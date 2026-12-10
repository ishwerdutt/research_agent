from pydantic import BaseModel, Field

from athena.research.models import DocumentChunk, ResearchPaper


class ExtractedPaperMetadata(BaseModel):
    """Academic metadata extracted from GROBID TEI XML or PyMuPDF/heuristic fallback."""

    title: str = Field(min_length=1)
    abstract: str = ""
    authors: list[str] = Field(default_factory=list)
    publication_year: int | None = Field(default=None, ge=1800, le=2100)
    doi: str | None = None
    venue: str | None = None
    extraction_source: str = "pymupdf"


class RawReference(BaseModel):
    """Bibliography entry parsed from a paper's reference list."""

    ref_id: str = Field(min_length=1)
    raw_text: str = ""
    title: str = ""
    authors: list[str] = Field(default_factory=list)
    publication_year: int | None = Field(default=None, ge=1800, le=2100)
    doi: str | None = None
    venue: str | None = None
    citation_marker: str | None = None


class InlineCitationContext(BaseModel):
    """Exact in-text passage where a bibliography entry is cited."""

    ref_id: str = Field(min_length=1)
    citation_marker: str = ""
    context_text: str = Field(min_length=1)
    page_number: int = Field(ge=1)
    section: str = ""


class LoadedPaperBundle(BaseModel):
    """Stage 1 output combining PyMuPDF page/chunk structure with academic metadata and refs."""

    paper: ResearchPaper
    chunks: list[DocumentChunk] = Field(default_factory=list)
    metadata: ExtractedPaperMetadata
    references: list[RawReference] = Field(default_factory=list)
    citation_contexts: list[InlineCitationContext] = Field(default_factory=list)
    parser_warnings: list[str] = Field(default_factory=list)
