from pathlib import Path
import sys

import pymupdf
import pytest

from athena.core.harness import PolicyContext, ToolDispatcher, ToolError
from athena.core.messages import ToolCallRequest
from athena.research import PaperIndex, PyMuPDFParser, SectionChunker
from athena.tools import ToolRegistry
from athena.tools.paper import register_paper_tools


def _create_sample_transformer_pdf(pdf_path: Path) -> Path:
    doc = pymupdf.open()
    doc.set_metadata(
        {
            "title": "Attention Is All You Need",
            "author": "Ashish Vaswani; Noam Shazeer",
        }
    )

    page1 = doc.new_page()
    page1.insert_text((72, 72), "Abstract", fontsize=14)
    page1.insert_text(
        (72, 98),
        "We propose a new simple network architecture, the Transformer, based solely on attention mechanisms.",
        fontsize=10,
    )
    page1.insert_text((72, 150), "1 Introduction", fontsize=14)
    page1.insert_text(
        (72, 176),
        "Recurrent models factor computation along symbol positions of input and output sequences.",
        fontsize=10,
    )

    page2 = doc.new_page()
    page2.insert_text((72, 72), "3.1 Encoder and Decoder", fontsize=14)
    page2.insert_text(
        (72, 98),
        "The encoder is composed of a stack of N=6 identical layers with residual connections.",
        fontsize=10,
    )
    page2.insert_text((72, 160), "3.2 Scaled Dot-Product Attention", fontsize=14)
    page2.insert_text(
        (72, 186),
        "We call our particular attention Scaled Dot-Product Attention. "
        "The input consists of queries Q, keys K of dimension d_k, and values V.",
        fontsize=10,
    )
    page2.insert_text(
        (72, 220),
        "Attention(Q, K, V) = softmax(QK^T / sqrt(d_k))V",
        fontsize=10,
    )

    page3 = doc.new_page()
    page3.insert_text((72, 72), "4 Experiments", fontsize=14)
    page3.insert_text(
        (72, 98),
        "We trained on WMT 2014 English-to-German translation achieving 28.4 BLEU.",
        fontsize=10,
    )
    page3.insert_text((72, 150), "5 Conclusion", fontsize=14)
    page3.insert_text(
        (72, 176),
        "The Transformer replaces recurrence entirely with multi-head self-attention.",
        fontsize=10,
    )

    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def test_pymupdf_parser_and_section_chunking_preserve_citations(tmp_path: Path) -> None:
    pdf_path = _create_sample_transformer_pdf(tmp_path / "transformer.pdf")
    parser = PyMuPDFParser()
    paper = parser.parse(pdf_path)

    assert paper.title == "Attention Is All You Need"
    assert paper.authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert paper.page_count == 3
    assert len(paper.sha256) == 64

    section_titles = [s.title for s in paper.sections]
    assert "Abstract" in section_titles
    assert "1 Introduction" in section_titles
    assert "3.2 Scaled Dot-Product Attention" in section_titles
    assert "5 Conclusion" in section_titles

    attn_sec = next(s for s in paper.sections if "3.2 Scaled Dot-Product Attention" in s.title)
    assert attn_sec.page_start == 2
    assert attn_sec.page_end == 2
    assert "softmax(QK^T / sqrt(d_k))V" in attn_sec.content

    chunks = SectionChunker(max_chunk_chars=300, overlap_chars=40).chunk_paper(paper)
    attn_chunks = [c for c in chunks if "softmax" in c.text]
    assert len(attn_chunks) == 1
    assert attn_chunks[0].page_number == 2
    assert attn_chunks[0].section == "3.2 Scaled Dot-Product Attention"


def test_paper_index_and_tools_via_dispatcher(tmp_path: Path) -> None:
    pdf_path = _create_sample_transformer_pdf(tmp_path / "attention.pdf")
    index = PaperIndex()
    paper = index.ingest_pdf(pdf_path, document_id="vaswani_2017")

    registry = register_paper_tools(ToolRegistry(), index)
    dispatcher = ToolDispatcher(registry=registry)
    ctx = PolicyContext()

    meta_res = dispatcher.dispatch(
        ToolCallRequest(call_id="p1", name="get_paper_metadata", arguments={}),
        ctx,
    )
    assert meta_res.output.document_id == "vaswani_2017"
    assert meta_res.output.page_count == 3
    assert meta_res.output.sha256 == paper.sha256

    sec_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="p2",
            name="read_paper_section",
            arguments={"section": "Scaled Dot-Product Attention"},
        ),
        ctx,
    )
    assert sec_res.output.page_start == 2
    assert sec_res.output.untrusted_data is True
    assert "sqrt(d_k)" in sec_res.output.content

    page_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="p3",
            name="get_paper_page",
            arguments={"page_number": 3},
        ),
        ctx,
    )
    assert page_res.output.page_number == 3
    assert "28.4 BLEU" in page_res.output.content

    search_res = dispatcher.dispatch(
        ToolCallRequest(
            call_id="p4",
            name="search_paper_content",
            arguments={"query": "scaled dot product attention softmax sqrt d_k", "top_k": 3},
        ),
        ctx,
    )
    assert search_res.output.total_hits >= 1
    top_ref = search_res.output.references[0]
    assert top_ref.document_id == "vaswani_2017"
    assert top_ref.page_number == 2
    assert top_ref.section == "3.2 Scaled Dot-Product Attention"
    assert top_ref.untrusted_data is True
    assert "softmax" in top_ref.excerpt

    with pytest.raises(ToolError, match="out of range"):
        index.get_page(99)

    with pytest.raises(ToolError, match="not found"):
        index.read_section("Nonexistent Section")

    with pytest.raises(ToolError, match="PDF file not found"):
        PyMuPDFParser().parse(tmp_path / "missing.pdf")

    assert not any(name.startswith("PySide6") for name in sys.modules)
