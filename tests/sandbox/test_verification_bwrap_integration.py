import os
from pathlib import Path

from athena.core.harness import PolicyContext, ToolDispatcher
from athena.core.messages import ToolCallRequest
from athena.memory import EvidenceStore
from athena.sandbox import ProjectWorkspaceManager
from athena.tools import ToolRegistry
from athena.tools.execution import register_execution_tools
from athena.verification import PytestVerifier


def test_real_bwrap_pytest_verifier_and_evidence_store_record_counts_and_plots(
    tmp_path: Path,
) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("verify-bwrap")

    (ws.source_dir / "attn_math.py").write_text(
        "import math\n\n"
        "def softmax(row: list[float]) -> list[float]:\n"
        "    m = max(row)\n"
        "    exps = [math.exp(x - m) for x in row]\n"
        "    s = sum(exps)\n"
        "    return [e / s for e in exps]\n",
        encoding="utf-8",
    )
    (ws.tests_dir / "test_attn_math.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "from attn_math import softmax\n\n"
        "def test_softmax_sums_to_one():\n"
        "    probs = softmax([1.0, 2.0, 3.0])\n"
        "    assert abs(sum(probs) - 1.0) < 1e-6\n"
        "    out = Path(os.environ['ATHENA_WORKSPACE']) / 'outputs' / 'attn_plot.svg'\n"
        "    out.write_text('<svg xmlns=\"http://www.w3.org/2000/svg\"></svg>', encoding='utf-8')\n\n"
        "def test_expected_failure_example():\n"
        "    assert 1 == 2\n",
        encoding="utf-8",
    )

    verifier = PytestVerifier()
    execution, report = verifier.verify(ws.root)

    assert report.success is False
    assert report.total == 2
    assert report.passed == 1
    assert report.failed == 1
    assert report.verified_claims == ["test_softmax_sums_to_one"]
    assert report.unverified_claims == ["test_expected_failure_example"]
    assert [a.path for a in report.artifacts] == ["outputs/attn_plot.svg"]
    assert report.artifacts[0].artifact_type == "plot"

    store = EvidenceStore(ws.outputs_dir / "evidence.sqlite")
    record = store.save(ws.root, execution, project_id=ws.project_id, report=report)
    assert (ws.outputs_dir / f"execution_{execution.execution_id}" / "execution.json").is_file()
    assert (
        ws.outputs_dir / f"execution_{execution.execution_id}" / "artifacts" / "attn_plot.svg"
    ).is_file()
    assert store.get(execution.execution_id).verification.passed == 1
    assert record.verification.failed == 1

    # Verify run_pytest tool also populates JUnit counts and claims via ToolDispatcher
    registry = register_execution_tools(ToolRegistry(), ws.root)
    dispatcher = ToolDispatcher(registry=registry)
    tool_res = dispatcher.dispatch(
        ToolCallRequest(call_id="pt_tool_1", name="run_pytest", arguments={}),
        PolicyContext(workspace_root=ws.root, approved_call_ids=frozenset({"pt_tool_1"})),
    )
    assert tool_res.output.passed is False
    assert tool_res.output.total == 2
    assert tool_res.output.passed_count == 1
    assert tool_res.output.failed_count == 1
    assert tool_res.output.verified_claims == ["test_softmax_sums_to_one"]
    assert tool_res.output.unverified_claims == ["test_expected_failure_example"]
