from typing import Any

from pydantic import BaseModel, Field


class PaperPage(BaseModel):
    """Extracted text blocks and detected headings for a single PDF page (1-indexed)."""

    page_number: int = Field(ge=1)
    text: str = ""
    blocks: list[str] = Field(default_factory=list)
    headings: list[str] = Field(default_factory=list)


class PaperSection(BaseModel):
    """Logical section extracted from a paper with page span metadata."""

    section_id: str
    title: str
    level: int = Field(default=1, ge=1)
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    content: str = ""


class ResearchPaper(BaseModel):
    """Parsed academic paper representation preserving structure and SHA-256 identity."""

    document_id: str
    title: str
    authors: list[str] = Field(default_factory=list)
    source_path: str = ""
    sha256: str
    page_count: int = Field(ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)
    pages: list[PaperPage] = Field(default_factory=list)
    sections: list[PaperSection] = Field(default_factory=list)


class DocumentChunk(BaseModel):
    """Page- and section-tagged text chunk indexed for lexical retrieval."""

    chunk_id: str
    document_id: str
    page_number: int = Field(ge=1)
    section: str
    text: str
    chunk_index: int = 0


class EvidenceReference(BaseModel):
    """Page-cited excerpt returned by paper retrieval (strictly untrusted data)."""

    document_id: str
    page_number: int = Field(ge=1)
    section: str
    excerpt: str
    score: float = 0.0
    chunk_id: str = ""
    untrusted_data: bool = True
