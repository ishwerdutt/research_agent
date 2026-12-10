from pathlib import Path
import re
import xml.etree.ElementTree as ET

import httpx
from pydantic import BaseModel, Field

from athena.kg.parsing.models import ExtractedPaperMetadata, RawReference

_TEI_NS = "http://www.tei-c.org/ns/1.0"
_XML_ID_ATTR = "{http://www.w3.org/XML/1998/namespace}id"
_NS = {"tei": _TEI_NS}
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


class GrobidInlineMention(BaseModel):
    """Raw inline <ref type='bibr'> mention extracted from GROBID TEI body."""

    ref_id: str
    citation_marker: str = ""
    paragraph_text: str
    section: str = ""


class GrobidParsedDocument(BaseModel):
    """Structured representation of a GROBID TEI XML response."""

    metadata: ExtractedPaperMetadata
    references: list[RawReference] = Field(default_factory=list)
    inline_mentions: list[GrobidInlineMention] = Field(default_factory=list)


def _norm_space(text: str) -> str:
    return " ".join(text.split())


def _element_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return _norm_space("".join(elem.itertext()))


def _parse_year(raw: str | None) -> int | None:
    if not raw:
        return None
    match = _YEAR_RE.search(raw)
    if not match:
        return None
    year = int(match.group(1))
    return year if 1800 <= year <= 2100 else None


def _parse_authors(parent: ET.Element) -> list[str]:
    authors: list[str] = []
    for author_el in parent.findall(".//tei:author", _NS):
        pers = author_el.find("tei:persName", _NS)
        if pers is None:
            continue
        forenames = [_element_text(f) for f in pers.findall("tei:forename", _NS)]
        surname = _element_text(pers.find("tei:surname", _NS))
        full_name = _norm_space(" ".join([*forenames, surname]))
        if full_name:
            authors.append(full_name)
    return authors


def _parse_bibl_struct(bibl: ET.Element, idx: int) -> RawReference:
    ref_id = bibl.attrib.get(_XML_ID_ATTR) or f"b{idx}"
    analytic = bibl.find("tei:analytic", _NS)
    monogr = bibl.find("tei:monogr", _NS)

    title = ""
    if analytic is not None:
        title = _element_text(analytic.find("tei:title", _NS))
    if not title and monogr is not None:
        title = _element_text(monogr.find("tei:title", _NS))

    authors = _parse_authors(analytic if analytic is not None else bibl)

    year: int | None = None
    if monogr is not None:
        date_el = monogr.find(".//tei:imprint/tei:date", _NS)
        if date_el is not None:
            year = _parse_year(date_el.attrib.get("when") or _element_text(date_el))

    doi_el = bibl.find(".//tei:idno[@type='DOI']", _NS)
    doi = _element_text(doi_el) or None

    venue = ""
    if monogr is not None:
        venue = _element_text(monogr.find("tei:title[@level='j']", _NS)) or _element_text(
            monogr.find("tei:title[@level='m']", _NS)
        )

    raw_note = _element_text(bibl.find("tei:note[@type='raw_reference']", _NS))
    if not raw_note:
        raw_note = _element_text(bibl)

    return RawReference(
        ref_id=ref_id,
        raw_text=raw_note,
        title=title,
        authors=authors,
        publication_year=year,
        doi=doi,
        venue=venue or None,
    )


def parse_tei_xml(tei_xml: str, *, fallback_title: str = "Untitled Paper") -> GrobidParsedDocument:
    """Parse GROBID TEI XML into academic metadata, bibliography entries, and inline mentions."""
    root = ET.fromstring(tei_xml)

    header = root.find("tei:teiHeader", _NS)
    title = ""
    abstract = ""
    authors: list[str] = []
    pub_year: int | None = None
    doi: str | None = None
    venue: str | None = None

    if header is not None:
        title = _element_text(header.find(".//tei:fileDesc/tei:titleStmt/tei:title", _NS))
        abstract = _element_text(header.find(".//tei:profileDesc/tei:abstract", _NS))
        source_bibl = header.find(".//tei:fileDesc/tei:sourceDesc/tei:biblStruct", _NS)
        if source_bibl is not None:
            analytic = source_bibl.find("tei:analytic", _NS)
            authors = _parse_authors(analytic if analytic is not None else source_bibl)
            doi_el = source_bibl.find(".//tei:idno[@type='DOI']", _NS)
            doi = _element_text(doi_el) or None
            date_el = source_bibl.find(".//tei:monogr/tei:imprint/tei:date", _NS)
            if date_el is not None:
                pub_year = _parse_year(date_el.attrib.get("when") or _element_text(date_el))
            venue = (
                _element_text(source_bibl.find(".//tei:monogr/tei:title[@level='j']", _NS))
                or _element_text(source_bibl.find(".//tei:monogr/tei:title[@level='m']", _NS))
                or None
            )

    references: list[RawReference] = []
    for idx, bibl in enumerate(root.findall(".//tei:back//tei:listBibl/tei:biblStruct", _NS)):
        references.append(_parse_bibl_struct(bibl, idx))

    inline_mentions: list[GrobidInlineMention] = []
    for div in root.findall(".//tei:text/tei:body//tei:div", _NS):
        section_head = _element_text(div.find("tei:head", _NS))
        for p in div.findall("tei:p", _NS):
            p_text = _element_text(p)
            if not p_text:
                continue
            for ref in p.findall(".//tei:ref[@type='bibr']", _NS):
                target = (ref.attrib.get("target") or "").lstrip("#").strip()
                if not target:
                    continue
                inline_mentions.append(
                    GrobidInlineMention(
                        ref_id=target,
                        citation_marker=_element_text(ref),
                        paragraph_text=p_text,
                        section=section_head,
                    )
                )

    metadata = ExtractedPaperMetadata(
        title=title or fallback_title,
        abstract=abstract,
        authors=authors,
        publication_year=pub_year,
        doi=doi,
        venue=venue,
        extraction_source="grobid",
    )
    return GrobidParsedDocument(
        metadata=metadata,
        references=references,
        inline_mentions=inline_mentions,
    )


class GrobidClient:
    """Async HTTP client for GROBID full-text academic PDF parsing."""

    def __init__(self, base_url: str, *, timeout_seconds: float = 45.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds

    async def is_alive(self) -> bool:
        """Return True if the GROBID service responds with HTTP 200 on /api/isalive."""
        try:
            async with httpx.AsyncClient(timeout=1.0) as client:
                resp = await client.get(f"{self._base_url}/api/isalive")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def process_fulltext(self, pdf_path: str | Path) -> str:
        """Submit a PDF to GROBID /api/processFulltextDocument and return raw TEI XML."""
        path = Path(pdf_path)
        pdf_bytes = path.read_bytes()
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/api/processFulltextDocument",
                files={"input": (path.name, pdf_bytes, "application/pdf")},
                data={
                    "consolidateHeader": "1",
                    "consolidateCitations": "0",
                    "includeRawCitations": "1",
                },
            )
            response.raise_for_status()
            return response.text
