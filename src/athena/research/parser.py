import hashlib
from pathlib import Path
import re
import statistics
from typing import Any

import pymupdf

from athena.core.harness.errors import ToolError
from athena.research.models import PaperPage, PaperSection, ResearchPaper

_NUMBERED_HEADING_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z][^\n]{1,90}|"
    r"(?:Abstract|Introduction|Background|Related Work|Method|Methodology|"
    r"Architecture|Experiments|Results|Discussion|Conclusion|Conclusions|References))$",
    re.IGNORECASE,
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _infer_heading_level(title: str) -> int:
    match = re.match(r"^(\d+(?:\.\d+)*)", title.strip())
    if not match:
        return 1
    return min(4, match.group(1).count(".") + 1)


def _extract_page_lines_and_sizes(page_dict: dict[str, Any]) -> tuple[list[str], list[tuple[str, float, bool]]]:
    blocks: list[str] = []
    lines_meta: list[tuple[str, float, bool]] = []

    for block in page_dict.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        block_lines: list[str] = []
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = "".join(str(s.get("text", "")) for s in spans).strip()
            if not text:
                continue
            sizes = [float(s.get("size", 10.0)) for s in spans if str(s.get("text", "")).strip()]
            flags = [int(s.get("flags", 0)) for s in spans if str(s.get("text", "")).strip()]
            avg_size = sum(sizes) / len(sizes) if sizes else 10.0
            is_bold = any(bool(f & 16) for f in flags)
            lines_meta.append((text, avg_size, is_bold))
            block_lines.append(text)
        if block_lines:
            blocks.append("\n".join(block_lines))

    return blocks, lines_meta


class PyMuPDFParser:
    """Ingests academic PDFs with PyMuPDF, extracting SHA-256, pages, headings, and sections."""

    def parse(
        self,
        pdf_path: str | Path,
        *,
        document_id: str | None = None,
    ) -> ResearchPaper:
        """Parse a PDF file into a structured ResearchPaper model."""
        path = Path(pdf_path).resolve()
        if not path.is_file():
            raise ToolError(f"PDF file not found: '{path}'.")

        sha256 = _sha256_file(path)
        doc_id = document_id or sha256[:16]

        try:
            doc = pymupdf.open(str(path))
        except Exception as exc:
            raise ToolError(f"Failed to open PDF '{path}': {exc}") from exc

        try:
            raw_meta = dict(doc.metadata or {})
            toc_entries = doc.get_toc(simple=True) or []
            toc_by_page: dict[int, list[tuple[int, str]]] = {}
            for level, title, page_num in toc_entries:
                clean_title = str(title).strip()
                if clean_title and int(page_num) >= 1:
                    toc_by_page.setdefault(int(page_num), []).append((int(level), clean_title))

            raw_pages_lines: list[tuple[int, list[str], list[tuple[str, float, bool]], str]] = []
            all_font_sizes: list[float] = []

            for idx in range(len(doc)):
                page = doc[idx]
                page_number = idx + 1
                page_dict = page.get_text("dict")
                blocks, lines_meta = _extract_page_lines_and_sizes(page_dict)
                plain_text = "\n\n".join(blocks) if blocks else page.get_text("text").strip()
                raw_pages_lines.append((page_number, blocks, lines_meta, plain_text))
                for text, size, _ in lines_meta:
                    if len(text) > 15:
                        all_font_sizes.append(size)

            median_size = statistics.median(all_font_sizes) if all_font_sizes else 10.0

            pages: list[PaperPage] = []
            page_line_headings: list[tuple[int, list[tuple[str, bool, int]]]] = []

            for page_number, blocks, lines_meta, plain_text in raw_pages_lines:
                toc_titles = {t.lower(): lvl for lvl, t in toc_by_page.get(page_number, [])}
                detected_headings: list[str] = []
                annotated_lines: list[tuple[str, bool, int]] = []

                for text, size, is_bold in lines_meta:
                    lowered = text.lower()
                    is_toc_match = lowered in toc_titles
                    is_numbered = bool(_NUMBERED_HEADING_RE.match(text)) and len(text) <= 100
                    is_large = (size >= median_size * 1.15) and len(text) <= 100 and not text.endswith(".")
                    is_bold_short = is_bold and len(text) <= 80 and bool(_NUMBERED_HEADING_RE.match(text))

                    if is_toc_match or is_numbered or is_large or is_bold_short:
                        level = toc_titles.get(lowered, _infer_heading_level(text))
                        if text not in detected_headings:
                            detected_headings.append(text)
                        annotated_lines.append((text, True, level))
                    else:
                        annotated_lines.append((text, False, 1))

                # Include any TOC entries on this page not matched verbatim in text lines
                for lvl, toc_title in toc_by_page.get(page_number, []):
                    if toc_title not in detected_headings:
                        detected_headings.insert(0, toc_title)

                pages.append(
                    PaperPage(
                        page_number=page_number,
                        text=plain_text,
                        blocks=blocks,
                        headings=detected_headings,
                    )
                )
                page_line_headings.append((page_number, annotated_lines))

            sections = self._build_sections(page_line_headings, pages)

            meta_title = str(raw_meta.get("title") or "").strip()
            fallback_title = sections[0].title if sections else path.stem
            title = meta_title or fallback_title or path.stem

            author_raw = str(raw_meta.get("author") or "").strip()
            authors = [a.strip() for a in re.split(r"[;,]", author_raw) if a.strip()]

            return ResearchPaper(
                document_id=doc_id,
                title=title,
                authors=authors,
                source_path=str(path),
                sha256=sha256,
                page_count=len(pages),
                metadata={k: str(v) for k, v in raw_meta.items() if v},
                pages=pages,
                sections=sections,
            )
        finally:
            doc.close()

    @staticmethod
    def _build_sections(
        page_line_headings: list[tuple[int, list[tuple[str, bool, int]]]],
        pages: list[PaperPage],
    ) -> list[PaperSection]:
        sections: list[PaperSection] = []
        current_title = "Preamble"
        current_level = 1
        current_page_start = 1
        current_page_end = 1
        current_lines: list[str] = []

        def _flush() -> None:
            nonlocal current_lines
            text = "\n".join(current_lines).strip()
            if not text and current_title == "Preamble":
                current_lines = []
                return
            sec_idx = len(sections) + 1
            sections.append(
                PaperSection(
                    section_id=f"sec_{sec_idx}",
                    title=current_title,
                    level=current_level,
                    page_start=current_page_start,
                    page_end=current_page_end,
                    content=text,
                )
            )
            current_lines = []

        for page_number, lines in page_line_headings:
            if not lines and pages[page_number - 1].text:
                current_page_end = page_number
                current_lines.append(pages[page_number - 1].text)
                continue

            for text, is_heading, level in lines:
                if is_heading:
                    if current_lines or current_title != "Preamble":
                        _flush()
                    current_title = text
                    current_level = level
                    current_page_start = page_number
                    current_page_end = page_number
                else:
                    if not current_lines and current_title == "Preamble":
                        current_page_start = page_number
                    current_page_end = page_number
                    current_lines.append(text)

        if current_lines or current_title != "Preamble":
            _flush()

        return sections
