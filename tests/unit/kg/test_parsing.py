from pathlib import Path

import httpx
import pymupdf
import pytest

from athena.kg.parsing import DocumentIngestionLoader, parse_tei_xml

_SAMPLE_TEI_XML = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader>
    <fileDesc>
      <titleStmt>
        <title type="main">Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks</title>
      </titleStmt>
      <sourceDesc>
        <biblStruct>
          <analytic>
            <author>
              <persName><forename>Patrick</forename><surname>Lewis</surname></persName>
            </author>
            <author>
              <persName><forename>Ethan</forename><surname>Perez</surname></persName>
            </author>
            <idno type="DOI">10.5555/3495724.3496517</idno>
          </analytic>
          <monogr>
            <title level="m">NeurIPS</title>
            <imprint>
              <date when="2020">2020</date>
            </imprint>
          </monogr>
        </biblStruct>
      </sourceDesc>
    </fileDesc>
    <profileDesc>
      <abstract>
        <p>We explore a general-purpose fine-tuning recipe for retrieval-augmented generation.</p>
      </abstract>
    </profileDesc>
  </teiHeader>
  <text>
    <body>
      <div>
        <head>2 Methods</head>
        <p>Our dense retriever builds on DPR <ref type="bibr" target="#b0">[1]</ref> and uses FAISS for MIPS lookup.</p>
      </div>
    </body>
    <back>
      <div>
        <listBibl>
          <biblStruct xml:id="b0">
            <analytic>
              <title level="a">Dense Passage Retrieval for Open-Domain Question Answering</title>
              <author>
                <persName><forename>Vladimir</forename><surname>Karpukhin</surname></persName>
              </author>
              <idno type="DOI">10.18653/v1/2020.emnlp-main.550</idno>
            </analytic>
            <monogr>
              <title level="m">EMNLP</title>
              <imprint><date when="2020">2020</date></imprint>
            </monogr>
          </biblStruct>
        </listBibl>
      </div>
    </back>
  </text>
</TEI>
"""


def _build_two_page_pdf(pdf_path: Path) -> None:
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text(
        (72, 72),
        "Retrieval-Augmented Generation\n"
        "DOI: 10.5555/3495724.3496517 (2020)\n\n"
        "Abstract\n"
        "We explore retrieval-augmented generation models.\n\n"
        "1 Introduction\n"
        "Large language models store factual knowledge in parameters.",
    )
    p2 = doc.new_page()
    p2.insert_text(
        (72, 72),
        "2 Methods\n"
        "Our dense retriever builds on DPR [1] and uses FAISS for MIPS lookup.\n\n"
        "References\n"
        "[1] Karpukhin et al. Dense Passage Retrieval. EMNLP 2020. 10.18653/v1/2020.emnlp-main.550",
    )
    doc.save(str(pdf_path))
    doc.close()


class _FakeGrobidClient:
    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail

    async def process_fulltext(self, pdf_path: str | Path) -> str:
        if self._fail:
            raise httpx.ConnectError("GROBID offline")
        return _SAMPLE_TEI_XML


def test_parse_tei_xml_extracts_metadata_refs_and_mentions() -> None:
    parsed = parse_tei_xml(_SAMPLE_TEI_XML)
    assert parsed.metadata.title.startswith("Retrieval-Augmented Generation")
    assert parsed.metadata.authors == ["Patrick Lewis", "Ethan Perez"]
    assert parsed.metadata.doi == "10.5555/3495724.3496517"
    assert parsed.metadata.publication_year == 2020
    assert parsed.metadata.venue == "NeurIPS"
    assert "general-purpose fine-tuning" in parsed.metadata.abstract

    assert len(parsed.references) == 1
    ref = parsed.references[0]
    assert ref.ref_id == "b0"
    assert ref.authors == ["Vladimir Karpukhin"]
    assert ref.doi == "10.18653/v1/2020.emnlp-main.550"

    assert len(parsed.inline_mentions) == 1
    assert parsed.inline_mentions[0].ref_id == "b0"
    assert parsed.inline_mentions[0].citation_marker == "[1]"
    assert parsed.inline_mentions[0].section == "2 Methods"


@pytest.mark.anyio
async def test_document_ingestion_loader_uses_grobid_and_locates_pages(tmp_path: Path) -> None:
    pdf_path = tmp_path / "rag.pdf"
    _build_two_page_pdf(pdf_path)

    loader = DocumentIngestionLoader(grobid_client=_FakeGrobidClient(), use_grobid=True)
    bundle = await loader.load(pdf_path)

    assert bundle.paper.page_count == 2
    assert bundle.metadata.extraction_source == "grobid"
    assert bundle.parser_warnings == []
    assert len(bundle.chunks) >= 2
    assert {c.page_number for c in bundle.chunks} == {1, 2}

    assert len(bundle.citation_contexts) == 1
    ctx = bundle.citation_contexts[0]
    assert ctx.ref_id == "b0"
    assert ctx.page_number == 2
    assert ctx.section == "2 Methods"


@pytest.mark.anyio
async def test_document_ingestion_loader_falls_back_when_grobid_unavailable(tmp_path: Path) -> None:
    pdf_path = tmp_path / "rag_fallback.pdf"
    _build_two_page_pdf(pdf_path)

    loader = DocumentIngestionLoader(grobid_client=_FakeGrobidClient(fail=True), use_grobid=True)
    bundle = await loader.load(pdf_path)

    assert bundle.metadata.extraction_source == "pymupdf_fallback"
    assert bundle.metadata.doi == "10.5555/3495724.3496517"
    assert bundle.metadata.publication_year == 2020
    assert "retrieval-augmented generation" in bundle.metadata.abstract.lower()
    assert len(bundle.parser_warnings) == 1

    assert len(bundle.references) == 1
    assert bundle.references[0].ref_id == "b1"
    assert bundle.references[0].doi == "10.18653/v1/2020.emnlp-main.550"

    assert len(bundle.citation_contexts) == 1
    assert bundle.citation_contexts[0].ref_id == "b1"
    assert bundle.citation_contexts[0].page_number == 2
