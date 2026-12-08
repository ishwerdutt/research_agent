from pathlib import Path
import sys

import pytest

from athena.core.harness.errors import ToolError
from athena.memory import EvidenceStore
from athena.sandbox import ArtifactRecord, ExecutionResult, ProjectWorkspaceManager
from athena.verification import (
    NumericalCheckError,
    assert_allclose,
    assert_finite,
    assert_shape,
    build_verification_report,
    infer_shape,
    parse_json_report,
    parse_junit_xml,
    render_numerical_test_helpers,
)


def test_junit_xml_and_json_parsing_into_verification_report() -> None:
    junit = """<?xml version="1.0" encoding="utf-8"?>
    <testsuites>
      <testsuite name="pytest" tests="3" failures="1" errors="0" skipped="0" time="0.42">
        <testcase classname="test_attn" name="test_shape" time="0.10" />
        <testcase classname="test_attn" name="test_scaling" time="0.12" />
        <testcase classname="test_attn" name="test_causal_mask" time="0.20">
          <failure message="AssertionError: expected -inf above diagonal">trace</failure>
        </testcase>
      </testsuite>
    </testsuites>
    """
    exec_res = ExecutionResult(
        execution_id="exec_01",
        exit_code=1,
        stdout="2 passed, 1 failed",
        duration_seconds=0.5,
        artifacts=[
            ArtifactRecord(
                path="outputs/attn.png",
                size_bytes=128,
                sha256="a" * 64,
                artifact_type="plot",
            )
        ],
    )
    report = build_verification_report(exec_res, junit_xml=junit)

    assert report.success is False
    assert report.total == 3
    assert report.passed == 2
    assert report.failed == 1
    assert report.duration_seconds == pytest.approx(0.42)
    assert report.verified_claims == ["test_shape", "test_scaling"]
    assert report.unverified_claims == ["test_causal_mask"]
    assert len(report.artifacts) == 1

    total, passed, failed, skipped, errors, _, _ = parse_junit_xml(junit)
    assert (total, passed, failed, skipped, errors) == (3, 2, 1, 0, 0)

    json_payload = """
    {
      "duration": 0.25,
      "tests": [
        {"name": "test_softmax", "outcome": "passed", "duration": 0.1},
        {"name": "test_grad", "outcome": "skipped", "duration": 0.05}
      ]
    }
    """
    j_total, j_passed, j_failed, j_skipped, j_errors, j_dur, _ = parse_json_report(json_payload)
    assert (j_total, j_passed, j_failed, j_skipped, j_errors, j_dur) == (2, 1, 0, 1, 0, 0.25)

    ok_exec = ExecutionResult(execution_id="exec_02", exit_code=0, stdout="1 passed")
    ok_report = build_verification_report(
        ok_exec,
        json_report='{"duration": 0.1, "tests": [{"name": "test_softmax", "outcome": "passed"}]}',
        claims=["Softmax rows sum to 1"],
    )
    assert ok_report.success is True
    assert ok_report.verified_claims == ["Softmax rows sum to 1"]
    assert ok_report.unverified_claims == []


def test_numerical_verification_helpers_and_template() -> None:
    a = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
    b = [[1.0, 2.000001, 3.0], [4.0, 5.0, 6.0]]

    assert infer_shape(a) == (2, 3)
    assert assert_shape(a, (2, None), name="weights") == (2, 3)
    assert_finite(a, name="weights")
    assert_allclose(a, b, rtol=1e-4, atol=1e-6, name="weights")

    with pytest.raises(NumericalCheckError, match="dimension 1 mismatch"):
        assert_shape(a, (2, 4), name="weights")

    with pytest.raises(NumericalCheckError, match="non-finite"):
        assert_finite([[1.0, float("nan")]], name="logits")

    with pytest.raises(NumericalCheckError, match="not close"):
        assert_allclose(a, [[1.0, 2.5, 3.0], [4.0, 5.0, 6.0]], rtol=1e-5, atol=1e-8)

    snippet = render_numerical_test_helpers()
    ns: dict = {}
    exec(snippet, ns)
    ns["assert_finite"]([1.0, 2.0])
    ns["assert_allclose"]([1.0, 2.0], [1.0, 2.0 + 1e-9])


def test_evidence_store_persists_immutable_bundles_and_sqlite_index(tmp_path: Path) -> None:
    manager = ProjectWorkspaceManager(base_dir=tmp_path / "ws")
    ws = manager.create_project("attn-project")
    plot_file = ws.outputs_dir / "heatmap.png"
    plot_file.write_bytes(b"\x89PNG\r\n\x1a\nplot")

    exec_res = ExecutionResult(
        execution_id="run_abc_123",
        exit_code=0,
        stdout="2 passed in 0.10s",
        stderr="",
        duration_seconds=0.1,
        command=["/venv/bin/python", "-m", "pytest"],
        artifacts=[
            ArtifactRecord(
                path="outputs/heatmap.png",
                size_bytes=plot_file.stat().st_size,
                sha256="b" * 64,
                artifact_type="plot",
            )
        ],
    )
    report = build_verification_report(
        exec_res,
        claims=["Scaled dot-product attention verified"],
    )

    store = EvidenceStore(tmp_path / "evidence_index.sqlite")
    saved = store.save(ws.root, exec_res, project_id=ws.project_id, report=report)

    bundle_dir = ws.outputs_dir / "execution_run_abc_123"
    assert (bundle_dir / "execution.json").is_file()
    assert (bundle_dir / "stdout.log").read_text(encoding="utf-8") == "2 passed in 0.10s"
    assert (bundle_dir / "stderr.log").is_file()
    assert (bundle_dir / "artifacts" / "heatmap.png").is_file()
    assert saved.artifacts[0].path == "outputs/execution_run_abc_123/artifacts/heatmap.png"

    loaded = store.get("run_abc_123")
    assert loaded.execution_id == "run_abc_123"
    assert loaded.verification is not None
    assert loaded.verification.verified_claims == ["Scaled dot-product attention verified"]

    listed = store.list_executions(project_id="attn-project")
    assert [r.execution_id for r in listed] == ["run_abc_123"]

    with pytest.raises(ToolError, match="immutable"):
        store.save(ws.root, exec_res, project_id=ws.project_id, report=report)

    assert not any(name.startswith("PySide6") for name in sys.modules)
