from pathlib import Path
from typing import Any

import pymupdf
from pydantic import BaseModel

from athena.core.events import AthenaEvent, EventType
from athena.core.messages import HarnessMessage, ModelResponse
from athena.desktop.services import AgentService
from athena.graph import (
    CodeGenerationOutput,
    ImplementationPlan,
    ProposedFilePatch,
    SupervisorClassification,
)
from athena.memory import EvidenceStore

_ATTENTION_IMPL = """import math
from typing import Sequence


def scaled_dot_product_attention(
    q: Sequence[Sequence[float]],
    k: Sequence[Sequence[float]],
    v: Sequence[Sequence[float]],
) -> tuple[list[list[float]], list[list[float]]]:
    d_k = len(k[0])
    scale = math.sqrt(d_k)
    weights: list[list[float]] = []

    for q_row in q:
        logits = [
            sum(q_row[d] * k_row[d] for d in range(d_k)) / scale
            for k_row in k
        ]
        max_logit = max(logits)
        exps = [math.exp(x - max_logit) for x in logits]
        denom = sum(exps)
        weights.append([e / denom for e in exps])

    d_v = len(v[0])
    output: list[list[float]] = []
    for w_row in weights:
        out_row = [
            sum(w_row[j] * v[j][col] for j in range(len(v)))
            for col in range(d_v)
        ]
        output.append(out_row)

    return output, weights
"""

_ATTENTION_TEST = """import math
import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from attention import scaled_dot_product_attention


def test_scaled_dot_product_attention_output_and_heatmap():
    q = [[1.0, 0.0, 1.0, 0.0], [0.0, 1.0, 0.0, 1.0]]
    k = [[1.0, 0.0, 1.0, 0.0], [0.0, 1.0, 0.0, 1.0]]
    v = [[10.0, 0.0], [0.0, 20.0]]

    output, weights = scaled_dot_product_attention(q, k, v)
    assert len(output) == 2
    assert len(output[0]) == 2
    for row in weights:
        assert math.isclose(sum(row), 1.0, rel_tol=1e-6, abs_tol=1e-6)
    assert weights[0][0] > weights[0][1]
    assert weights[1][1] > weights[1][0]

    # Render real matplotlib attention heatmap artifact inside bwrap sandbox
    ws = Path(os.environ["ATHENA_WORKSPACE"])
    plots_dir = ws / "outputs" / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)
    out_file = plots_dir / "attention_heatmap.png"

    fig, ax = plt.subplots(figsize=(4, 3), dpi=100)
    im = ax.imshow(np.asarray(weights), cmap="viridis")
    fig.colorbar(im, ax=ax)
    ax.set_title("Scaled Dot-Product Attention")
    fig.savefig(out_file, format="png")
    plt.close(fig)
    assert out_file.is_file()
"""


class FakeVerticalSliceModelClient:
    """Deterministic ModelClient driving the full Section 24 vertical slice."""

    def __init__(self) -> None:
        self.prompts: list[tuple[str, str]] = []
        self._responses: list[BaseModel] = [
            SupervisorClassification(route="coding", topic="Scaled Dot-Product Attention"),
            ImplementationPlan(
                summary="Implement scaled_dot_product_attention and verify weights + heatmap.",
                target_files=["source/attention.py"],
                test_files=["tests/test_attention.py"],
                steps=[
                    "Implement scaled_dot_product_attention in source/attention.py",
                    "Write unit tests and attention heatmap generation in tests/test_attention.py",
                ],
            ),
            CodeGenerationOutput(
                summary="Generated scaled dot-product attention implementation and verification tests.",
                files=[
                    ProposedFilePatch(path="source/attention.py", content=_ATTENTION_IMPL),
                    ProposedFilePatch(
                        path="tests/test_attention.py",
                        content=_ATTENTION_TEST,
                        is_test=True,
                    ),
                ],
            ),
        ]

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        raise AssertionError("Unexpected generate() call.")

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        self.prompts.append((output_schema.__name__, messages[-1].content))
        if not self._responses:
            raise AssertionError(f"No scripted response left for {output_schema.__name__}")
        item = self._responses.pop(0)
        if not isinstance(item, output_schema):
            raise AssertionError(f"Expected {output_schema.__name__}, got {type(item).__name__}")
        return item


def _create_attention_paper(pdf_path: Path) -> Path:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Attention Is All You Need", "author": "Vaswani et al."})
    p1 = doc.new_page()
    p1.insert_text((72, 72), "1 Introduction", fontsize=14)
    p1.insert_text((72, 100), "The Transformer relies entirely on self-attention.", fontsize=10)
    p2 = doc.new_page()
    p2.insert_text((72, 72), "3.2 Scaled Dot-Product Attention", fontsize=14)
    p2.insert_text(
        (72, 100),
        "Attention(Q, K, V) = softmax(QK^T / sqrt(d_k))V with queries Q, keys K of dim d_k.",
        fontsize=10,
    )
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def test_section24_vertical_slice_end_to_end_with_real_bwrap_and_matplotlib(
    tmp_path: Path,
) -> None:
    pdf_path = _create_attention_paper(tmp_path / "vaswani.pdf")
    fake_model = FakeVerticalSliceModelClient()
    service = AgentService(
        workspace_base_dir=tmp_path / "athena_workspace",
        model_client=fake_model,
    )
    events: list[AthenaEvent] = []
    service.event_bus.subscribe(events.append)

    project = service.create_project("attention-slice", name="Attention Slice")
    paper = service.ingest_paper(project, pdf_path, document_id="vaswani_2017")
    assert paper.page_count == 2

    # 1. Start task -> reads paper citation, plans, generates code/tests, pauses at interrupt()
    paused = service.start_task(
        project,
        "Implement scaled dot-product attention from the paper and verify it.",
    )
    assert paused.status == "awaiting_approval"
    assert paused.route == "coding"
    assert len(paused.citations) >= 1
    assert paused.citations[0].page_number == 2
    assert paused.citations[0].section == "3.2 Scaled Dot-Product Attention"
    assert not (project.source_dir / "attention.py").exists()

    # Verify ImplementationPlan prompt received page-2 paper excerpt
    plan_prompt = next(p for name, p in fake_model.prompts if name == "ImplementationPlan")
    assert "3.2 Scaled Dot-Product Attention" in plan_prompt
    assert "sqrt(d_k)" in plan_prompt

    # 2. Approve execution -> runs inside real bwrap sandbox + pytest + matplotlib heatmap
    completed = service.resume_task(
        project,
        {"approved": True, "reason": "Approved vertical slice"},
        thread_id=paused.thread_id,
    )

    assert completed.status == "completed"
    assert completed.verification_report is not None
    assert completed.verification_report["passed"] is True
    assert completed.verification_report["passed_count"] == 1
    assert (project.source_dir / "attention.py").is_file()
    assert (project.tests_dir / "test_attention.py").is_file()

    heatmap_path = project.outputs_dir / "plots" / "attention_heatmap.png"
    assert heatmap_path.is_file()
    assert heatmap_path.read_bytes().startswith(b"\x89PNG")
    assert any(a.get("path") == "outputs/plots/attention_heatmap.png" for a in completed.artifacts)

    # 3. Verify immutable EvidenceStore record & archived heatmap
    assert completed.evidence_record is not None
    store = EvidenceStore(project.outputs_dir / "evidence.sqlite")
    loaded = store.get(completed.evidence_record.execution_id)
    assert loaded.verification is not None
    assert loaded.verification.success is True
    assert (
        project.root / loaded.artifacts[0].path
    ).is_file()
    assert any(e.event_type == EventType.APPROVAL_REQUIRED for e in events)
    assert any(e.event_type == EventType.VERIFICATION_COMPLETED for e in events)
