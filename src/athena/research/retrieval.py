from collections import Counter
from collections.abc import Sequence
import math
from pathlib import Path
import re

from athena.core.harness.errors import ToolError
from athena.research.chunking import SectionChunker
from athena.research.models import (
    DocumentChunk,
    EvidenceReference,
    PaperPage,
    PaperSection,
    ResearchPaper,
)
from athena.research.parser import PyMuPDFParser

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    """Deterministic lowercase lexical tokenizer preserving identifiers and math symbols."""
    return _TOKEN_RE.findall(text.lower())


class BM25Retriever:
    """Pure-Python Okapi BM25 + section-aware retriever returning cited EvidenceReferences."""

    def __init__(
        self,
        chunks: Sequence[DocumentChunk] = (),
        *,
        k1: float = 1.5,
        b: float = 0.75,
        section_weight: float = 2.0,
    ) -> None:
        self._k1 = k1
        self._b = b
        self._section_weight = section_weight
        self._chunks: list[DocumentChunk] = []
        self._doc_freqs: list[Counter[str]] = []
        self._doc_lengths: list[int] = []
        self._df: Counter[str] = Counter()
        self._avgdl: float = 0.0
        if chunks:
            self.add_chunks(chunks)

    def add_chunks(self, chunks: Sequence[DocumentChunk]) -> None:
        """Index additional DocumentChunks into the BM25 corpus."""
        repeat_section = max(1, int(round(self._section_weight)))
        for chunk in chunks:
            body_tokens = tokenize(chunk.text)
            section_tokens = tokenize(chunk.section) * repeat_section
            tokens = body_tokens + section_tokens
            tf = Counter(tokens)
            self._chunks.append(chunk)
            self._doc_freqs.append(tf)
            self._doc_lengths.append(len(tokens))
            for term in tf:
                self._df[term] += 1

        total_len = sum(self._doc_lengths)
        self._avgdl = (total_len / len(self._chunks)) if self._chunks else 0.0

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        document_id: str | None = None,
        section: str | None = None,
    ) -> list[EvidenceReference]:
        """Search indexed chunks and return top_k page/section-cited EvidenceReferences."""
        query_tokens = tokenize(query)
        if not query_tokens or not self._chunks:
            return []

        n_docs = len(self._chunks)
        avgdl = self._avgdl or 1.0
        section_filter = section.lower().strip() if section else None

        scored: list[tuple[float, DocumentChunk]] = []
        for idx, chunk in enumerate(self._chunks):
            if document_id is not None and chunk.document_id != document_id:
                continue
            if section_filter is not None and section_filter not in chunk.section.lower():
                continue

            tf = self._doc_freqs[idx]
            dl = self._doc_lengths[idx]
            score = 0.0
            for term in query_tokens:
                freq = tf.get(term, 0)
                if freq == 0:
                    continue
                df = self._df[term]
                idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                denom = freq + self._k1 * (1.0 - self._b + self._b * (dl / avgdl))
                score += idf * (freq * (self._k1 + 1.0) / denom)

            if score > 0.0:
                scored.append((score, chunk))

        scored.sort(key=lambda item: (-item[0], item[1].page_number, item[1].chunk_index))
        return [
            EvidenceReference(
                document_id=chunk.document_id,
                page_number=chunk.page_number,
                section=chunk.section,
                excerpt=chunk.text,
                score=round(score, 4),
                chunk_id=chunk.chunk_id,
                untrusted_data=True,
            )
            for score, chunk in scored[:top_k]
        ]


class PaperIndex:
    """In-memory repository + BM25 index for parsed ResearchPaper documents."""

    def __init__(
        self,
        *,
        parser: PyMuPDFParser | None = None,
        chunker: SectionChunker | None = None,
    ) -> None:
        self._parser = parser or PyMuPDFParser()
        self._chunker = chunker or SectionChunker()
        self._papers: dict[str, ResearchPaper] = {}
        self._retriever = BM25Retriever()

    def ingest_pdf(
        self,
        pdf_path: str | Path,
        *,
        document_id: str | None = None,
    ) -> ResearchPaper:
        """Parse and index a PDF file, returning its ResearchPaper model."""
        paper = self._parser.parse(pdf_path, document_id=document_id)
        if paper.document_id not in self._papers:
            self._papers[paper.document_id] = paper
            chunks = self._chunker.chunk_paper(paper)
            self._retriever.add_chunks(chunks)
        return self._papers[paper.document_id]

    def resolve_paper(self, document_id: str | None = None) -> ResearchPaper:
        """Return the requested paper or the sole indexed paper if document_id is omitted."""
        if not self._papers:
            raise ToolError("No research papers have been ingested.")
        if document_id is None:
            if len(self._papers) == 1:
                return next(iter(self._papers.values()))
            raise ToolError(
                f"Multiple papers indexed ({list(self._papers)}); specify document_id."
            )
        if document_id not in self._papers:
            raise ToolError(f"Unknown document_id '{document_id}'.")
        return self._papers[document_id]

    def get_page(self, page_number: int, *, document_id: str | None = None) -> PaperPage:
        paper = self.resolve_paper(document_id)
        if page_number < 1 or page_number > len(paper.pages):
            raise ToolError(
                f"Page {page_number} out of range for paper '{paper.document_id}' "
                f"(1..{len(paper.pages)})."
            )
        return paper.pages[page_number - 1]

    def read_section(
        self,
        section: str,
        *,
        document_id: str | None = None,
    ) -> PaperSection:
        paper = self.resolve_paper(document_id)
        needle = section.strip().lower()
        for sec in paper.sections:
            if sec.section_id.lower() == needle or sec.title.lower() == needle:
                return sec
        for sec in paper.sections:
            if needle in sec.title.lower():
                return sec
        raise ToolError(
            f"Section '{section}' not found in paper '{paper.document_id}'."
        )

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        document_id: str | None = None,
        section: str | None = None,
    ) -> list[EvidenceReference]:
        return self._retriever.search(
            query,
            top_k=top_k,
            document_id=document_id,
            section=section,
        )

    def list_papers(self) -> list[ResearchPaper]:
        return list(self._papers.values())
