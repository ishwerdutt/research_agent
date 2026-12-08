from athena.research.models import DocumentChunk, ResearchPaper


class SectionChunker:
    """Splits parsed papers into page- and section-preserving DocumentChunks."""

    def __init__(self, *, max_chunk_chars: int = 900, overlap_chars: int = 120) -> None:
        if max_chunk_chars <= 0:
            raise ValueError("max_chunk_chars must be positive.")
        if overlap_chars < 0 or overlap_chars >= max_chunk_chars:
            raise ValueError("overlap_chars must satisfy 0 <= overlap_chars < max_chunk_chars.")
        self._max_chunk_chars = max_chunk_chars
        self._overlap_chars = overlap_chars

    def chunk_paper(self, paper: ResearchPaper) -> list[DocumentChunk]:
        """Generate DocumentChunks while preserving exact page_number and active section."""
        chunks: list[DocumentChunk] = []
        active_section = paper.sections[0].title if paper.sections else "Document"
        chunk_counter = 0

        for page in paper.pages:
            segments = self._split_page_by_headings(
                page_text=page.text,
                headings=page.headings,
                initial_section=active_section,
            )
            for section_title, segment_text in segments:
                active_section = section_title
                for piece in self._split_text(segment_text):
                    chunks.append(
                        DocumentChunk(
                            chunk_id=f"{paper.document_id}:p{page.page_number}:{chunk_counter}",
                            document_id=paper.document_id,
                            page_number=page.page_number,
                            section=section_title,
                            text=piece,
                            chunk_index=chunk_counter,
                        )
                    )
                    chunk_counter += 1

        return chunks

    @staticmethod
    def _split_page_by_headings(
        *,
        page_text: str,
        headings: list[str],
        initial_section: str,
    ) -> list[tuple[str, str]]:
        if not page_text.strip():
            return []
        heading_set = {h.strip() for h in headings if h.strip()}
        segments: list[tuple[str, str]] = []
        current_section = initial_section
        buffer: list[str] = []

        for raw_line in page_text.splitlines():
            stripped = raw_line.strip()
            if stripped in heading_set:
                body = "\n".join(buffer).strip()
                if body:
                    segments.append((current_section, body))
                    buffer = []
                current_section = stripped
            else:
                buffer.append(raw_line)

        trailing = "\n".join(buffer).strip()
        if trailing:
            segments.append((current_section, trailing))
        elif headings and not segments:
            segments.append((headings[-1], page_text.strip()))
        return segments

    def _split_text(self, text: str) -> list[str]:
        cleaned = text.strip()
        if not cleaned:
            return []
        if len(cleaned) <= self._max_chunk_chars:
            return [cleaned]

        results: list[str] = []
        start = 0
        length = len(cleaned)
        while start < length:
            end = min(length, start + self._max_chunk_chars)
            if end < length:
                split_at = cleaned.rfind("\n", start, end)
                if split_at <= start + self._max_chunk_chars // 3:
                    split_at = cleaned.rfind(" ", start, end)
                if split_at > start + self._max_chunk_chars // 3:
                    end = split_at
            piece = cleaned[start:end].strip()
            if piece:
                results.append(piece)
            if end >= length:
                break
            next_start = max(end - self._overlap_chars, start + 1)
            start = next_start
        return results
