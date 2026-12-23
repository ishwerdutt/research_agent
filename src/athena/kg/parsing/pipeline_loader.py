from pathlib import Path
import re

from athena.kg.parsing.grobid_client import GrobidClient, GrobidInlineMention, parse_tei_xml
from athena.kg.parsing.models import (
    ExtractedPaperMetadata,
    InlineCitationContext,
    LoadedPaperBundle,
    RawReference,
)
from athena.research.chunking import SectionChunker
from athena.research.models import PaperPage, ResearchPaper
from athena.research.parser import PyMuPDFParser

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_REF_LINE_RE = re.compile(r"^\[(\d+)\]\s+(.+)$")
_INLINE_BRACKET_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def _norm_tokens(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _locate_page_for_snippet(
    pages: list[PaperPage], snippet: str, default_page: int = 1
) -> int:
    """Find the 1-indexed page containing the best overlap with a GROBID paragraph."""
    needle = _norm_tokens(snippet)[:80]
    if not needle:
        return default_page
    probe = needle[:40]
    for page in pages:
        if probe and probe in _norm_tokens(page.text):
            return page.page_number
    # Fallback: token overlap score across pages
    words = {w for w in needle.split() if len(w) > 4}
    if not words:
        return default_page
    best_page = default_page
    best_hits = 0
    for page in pages:
        page_norm = _norm_tokens(page.text)
        hits = sum(1 for w in words if w in page_norm)
        if hits > best_hits:
            best_hits = hits
            best_page = page.page_number
    return best_page


def _extract_fallback_metadata(paper: ResearchPaper) -> ExtractedPaperMetadata:
    abstract = ""
    for sec in paper.sections:
        if "abstract" in sec.title.lower():
            abstract = sec.content.strip()
            break

    first_page_text = paper.pages[0].text if paper.pages else ""
    doi_match = _DOI_RE.search(first_page_text)
    year_match = _YEAR_RE.search(first_page_text)
    year = int(year_match.group(1)) if year_match else None

    return ExtractedPaperMetadata(
        title=paper.title,
        abstract=abstract,
        authors=paper.authors,
        publication_year=year,
        doi=doi_match.group(1).rstrip(".,;") if doi_match else None,
        venue=None,
        extraction_source="pymupdf_fallback",
    )


def _is_bibliography_section(title: str) -> bool:
    cleaned = re.sub(r"^\s*(?:\d+(?:\.\d+)*|[IVX]+)\.?\s*", "", title.strip()).lower()
    return cleaned in {"references", "bibliography", "works cited"}


def _infer_reference_title(raw_text: str) -> str:
    """Heuristically extract the title segment from 'Authors. Title. Venue/Year.' without splitting initials."""
    # Split on 'et al. ' or '. ' NOT preceded by a single capital initial (e.g., 'A. Vaswani').
    parts = [
        p.strip(" .")
        for p in re.split(r"(?:et al\.\s+|(?<!\b[A-Z])\.\s+)", raw_text)
        if p.strip(" .")
    ]
    if len(parts) >= 2:
        for candidate in parts[1:]:
            if len(candidate) >= 6 and not re.match(r"^(?:19|20)\d{2}$", candidate):
                return candidate
        return parts[1]
    return ""


def _extract_fallback_references(paper: ResearchPaper) -> list[RawReference]:
    """Best-effort parser for numbered '[1] Author...' entries in a References section."""
    ref_text_parts = [
        sec.content
        for sec in paper.sections
        if _is_bibliography_section(sec.title)
    ]
    if not ref_text_parts:
        return []

    combined = "\n".join(ref_text_parts)
    entries: list[tuple[str, str]] = []
    current_id: str | None = None
    buffer: list[str] = []

    for line in combined.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _REF_LINE_RE.match(stripped)
        if match:
            if current_id is not None and buffer:
                entries.append((current_id, " ".join(buffer)))
            current_id = f"b{int(match.group(1))}"
            buffer = [match.group(2).strip()]
        elif current_id is not None:
            buffer.append(stripped)

    if current_id is not None and buffer:
        entries.append((current_id, " ".join(buffer)))

    refs: list[RawReference] = []
    for ref_id, raw_text in entries:
        doi_match = _DOI_RE.search(raw_text)
        year_match = _YEAR_RE.search(raw_text)
        refs.append(
            RawReference(
                ref_id=ref_id,
                raw_text=raw_text,
                title=_infer_reference_title(raw_text),
                publication_year=int(year_match.group(1)) if year_match else None,
                doi=doi_match.group(1).rstrip(".,;") if doi_match else None,
                citation_marker=f"[{ref_id.removeprefix('b')}]",
            )
        )
    return refs


def _extract_fallback_citation_contexts(
    paper: ResearchPaper,
    references: list[RawReference],
) -> list[InlineCitationContext]:
    valid_ids = {r.ref_id for r in references}
    contexts: list[InlineCitationContext] = []
    for sec in paper.sections:
        if _is_bibliography_section(sec.title):
            continue
        sentences = re.split(r"(?<=[.!?])\s+", sec.content.strip())
        for sentence in sentences:
            for match in _INLINE_BRACKET_RE.finditer(sentence):
                for num_str in match.group(1).split(","):
                    num = num_str.strip()
                    ref_id = f"b{num}"
                    if ref_id in valid_ids:
                        page_num = _locate_page_for_snippet(
                            paper.pages, sentence, default_page=sec.page_start
                        )
                        contexts.append(
                            InlineCitationContext(
                                ref_id=ref_id,
                                citation_marker=f"[{num}]",
                                context_text=sentence.strip(),
                                page_number=page_num,
                                section=sec.title,
                            )
                        )
    return contexts


def _map_grobid_mentions(
    paper: ResearchPaper, mentions: list[GrobidInlineMention]
) -> list[InlineCitationContext]:
    contexts: list[InlineCitationContext] = []
    for mention in mentions:
        page_num = _locate_page_for_snippet(paper.pages, mention.paragraph_text, default_page=1)
        contexts.append(
            InlineCitationContext(
                ref_id=mention.ref_id,
                citation_marker=mention.citation_marker,
                context_text=mention.paragraph_text,
                page_number=page_num,
                section=mention.section or "Document",
            )
        )
    return contexts


class DocumentIngestionLoader:
    """Stage 1 loader combining PyMuPDF page/chunk extraction with GROBID academic parsing."""

    def __init__(
        self,
        *,
        grobid_client: GrobidClient | None = None,
        use_grobid: bool = True,
        max_chunk_chars: int = 4500,
        overlap_chars: int = 300,
    ) -> None:
        self._pdf_parser = PyMuPDFParser()
        self._chunker = SectionChunker(
            max_chunk_chars=max_chunk_chars, overlap_chars=overlap_chars
        )
        self._grobid_client = grobid_client
        self._use_grobid = use_grobid

    async def load(
        self, pdf_path: str | Path, *, document_id: str | None = None
    ) -> LoadedPaperBundle:
        """Load a PDF into page-preserving chunks, academic metadata, and citation contexts."""
        paper = self._pdf_parser.parse(pdf_path, document_id=document_id)
        chunks = self._chunker.chunk_paper(paper)
        warnings: list[str] = []

        if self._use_grobid and self._grobid_client is not None:
            try:
                is_alive_fn = getattr(self._grobid_client, "is_alive", None)
                if callable(is_alive_fn) and not await is_alive_fn():
                    raise RuntimeError("GROBID service not reachable on /api/isalive")
                tei_xml = await self._grobid_client.process_fulltext(pdf_path)
                grobid_doc = parse_tei_xml(tei_xml, fallback_title=paper.title)
                contexts = _map_grobid_mentions(paper, grobid_doc.inline_mentions)
                return LoadedPaperBundle(
                    paper=paper,
                    chunks=chunks,
                    metadata=grobid_doc.metadata,
                    references=grobid_doc.references,
                    citation_contexts=contexts,
                    parser_warnings=warnings,
                )
            except Exception as exc:
                warnings.append(f"GROBID parsing failed, using PyMuPDF fallback: {exc}")

        metadata = _extract_fallback_metadata(paper)
        references = _extract_fallback_references(paper)
        contexts = _extract_fallback_citation_contexts(paper, references)
        return LoadedPaperBundle(
            paper=paper,
            chunks=chunks,
            metadata=metadata,
            references=references,
            citation_contexts=contexts,
            parser_warnings=warnings,
        )
