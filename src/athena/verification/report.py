from collections.abc import Sequence
import json
import re
from typing import Any, Literal
import xml.etree.ElementTree as ET

from pydantic import BaseModel, Field

from athena.sandbox.result import ArtifactRecord, ExecutionResult

_STDOUT_PASSED_RE = re.compile(r"(\d+)\s+passed")
_STDOUT_FAILED_RE = re.compile(r"(\d+)\s+failed")
_STDOUT_ERROR_RE = re.compile(r"(\d+)\s+error")
_STDOUT_SKIPPED_RE = re.compile(r"(\d+)\s+skipped")


class TestCaseResult(BaseModel):
    """Individual test case outcome parsed from JUnit XML or JSON test output."""

    name: str
    classname: str = ""
    status: Literal["passed", "failed", "error", "skipped"]
    duration_seconds: float = 0.0
    message: str = ""


class VerificationReport(BaseModel):
    """Structured verification report derived from sandbox execution outputs."""

    execution_id: str
    success: bool
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    errors: int = 0
    exit_code: int | None = None
    timed_out: bool = False
    duration_seconds: float = 0.0
    artifacts: list[ArtifactRecord] = Field(default_factory=list)
    test_cases: list[TestCaseResult] = Field(default_factory=list)
    verified_claims: list[str] = Field(default_factory=list)
    unverified_claims: list[str] = Field(default_factory=list)
    summary: str = ""

    def to_coding_dict(self, *, output: str = "", error: str | None = None) -> dict[str, Any]:
        """Convert into the dictionary shape expected by the coding subgraph."""
        return {
            "passed": self.success,
            "total": self.total,
            "passed_count": self.passed,
            "failed_count": self.failed,
            "output": output or self.summary,
            "error": error,
        }


def parse_junit_xml(
    xml_text: str,
) -> tuple[int, int, int, int, int, float, list[TestCaseResult]]:
    """Parse JUnit XML into (total, passed, failed, skipped, errors, duration, cases)."""
    root = ET.fromstring(xml_text)
    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        suites = list(root.findall(".//testsuite"))
    else:
        raise ValueError(f"Unexpected JUnit XML root tag: {root.tag!r}")

    cases: list[TestCaseResult] = []
    passed = 0
    failed = 0
    skipped = 0
    errors = 0
    total_time = 0.0

    for suite in suites:
        suite_time = suite.attrib.get("time")
        if suite_time is not None:
            try:
                total_time += float(suite_time)
            except ValueError:
                pass
        for tc in suite.findall("testcase"):
            name = tc.attrib.get("name", "")
            classname = tc.attrib.get("classname", "")
            try:
                duration = float(tc.attrib.get("time", "0") or 0.0)
            except ValueError:
                duration = 0.0

            failure_el = tc.find("failure")
            error_el = tc.find("error")
            skipped_el = tc.find("skipped")

            if failure_el is not None:
                status: Literal["passed", "failed", "error", "skipped"] = "failed"
                msg = (failure_el.attrib.get("message") or failure_el.text or "").strip()
                failed += 1
            elif error_el is not None:
                status = "error"
                msg = (error_el.attrib.get("message") or error_el.text or "").strip()
                errors += 1
            elif skipped_el is not None:
                status = "skipped"
                msg = (skipped_el.attrib.get("message") or skipped_el.text or "").strip()
                skipped += 1
            else:
                status = "passed"
                msg = ""
                passed += 1

            cases.append(
                TestCaseResult(
                    name=name,
                    classname=classname,
                    status=status,
                    duration_seconds=duration,
                    message=msg,
                )
            )

    total = len(cases)
    if total_time == 0.0 and cases:
        total_time = round(sum(c.duration_seconds for c in cases), 4)
    return total, passed, failed, skipped, errors, total_time, cases


def parse_json_report(
    json_text: str,
) -> tuple[int, int, int, int, int, float, list[TestCaseResult]]:
    """Parse a structured JSON test report into counts and TestCaseResult entries."""
    data = json.loads(json_text)
    if not isinstance(data, dict):
        raise ValueError("JSON test report must be an object.")

    raw_tests = data.get("tests") or []
    cases: list[TestCaseResult] = []
    passed = 0
    failed = 0
    skipped = 0
    errors = 0

    for item in raw_tests:
        if not isinstance(item, dict):
            continue
        outcome = str(item.get("outcome", item.get("status", "passed"))).lower()
        if outcome in ("fail", "failed", "xpassed"):
            status: Literal["passed", "failed", "error", "skipped"] = "failed"
            failed += 1
        elif outcome in ("error", "errored"):
            status = "error"
            errors += 1
        elif outcome in ("skip", "skipped", "xfailed"):
            status = "skipped"
            skipped += 1
        elif outcome in ("pass", "passed"):
            status = "passed"
            passed += 1
        else:
            status = "skipped"
            skipped += 1
        cases.append(
            TestCaseResult(
                name=str(item.get("name", item.get("nodeid", ""))),
                classname=str(item.get("classname", "")),
                status=status,
                duration_seconds=float(item.get("duration", 0.0) or 0.0),
                message=str(item.get("message", "")),
            )
        )

    summary = data.get("summary") or {}
    if cases:
        total = len(cases)
    else:
        passed = int(summary.get("passed", 0))
        failed = int(summary.get("failed", 0))
        skipped = int(summary.get("skipped", 0))
        errors = int(summary.get("error", summary.get("errors", 0)))
        total = int(summary.get("total", passed + failed + skipped + errors))

    duration = float(data.get("duration", 0.0) or 0.0)
    return total, passed, failed, skipped, errors, duration, cases


def _parse_stdout_counts(stdout: str) -> tuple[int, int, int, int, int]:
    # Inspect the last non-empty summary-like lines so test print() text cannot corrupt counts.
    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    summary_line = ""
    for line in reversed(lines[-5:]):
        if any(
            rx.search(line)
            for rx in (_STDOUT_PASSED_RE, _STDOUT_FAILED_RE, _STDOUT_ERROR_RE, _STDOUT_SKIPPED_RE)
        ):
            summary_line = line
            break
    passed = int(m.group(1)) if (m := _STDOUT_PASSED_RE.search(summary_line)) else 0
    failed = int(m.group(1)) if (m := _STDOUT_FAILED_RE.search(summary_line)) else 0
    errors = int(m.group(1)) if (m := _STDOUT_ERROR_RE.search(summary_line)) else 0
    skipped = int(m.group(1)) if (m := _STDOUT_SKIPPED_RE.search(summary_line)) else 0
    total = passed + failed + errors + skipped
    return total, passed, failed, skipped, errors


def build_verification_report(
    execution: ExecutionResult,
    *,
    junit_xml: str | None = None,
    json_report: str | None = None,
    claims: Sequence[str] = (),
) -> VerificationReport:
    """Build a structured VerificationReport from execution results and optional JUnit/JSON."""
    cases: list[TestCaseResult] = []
    duration = execution.duration_seconds

    if junit_xml:
        total, passed, failed, skipped, errors, xml_duration, cases = parse_junit_xml(junit_xml)
        if xml_duration > 0:
            duration = round(xml_duration, 4)
    elif json_report:
        total, passed, failed, skipped, errors, json_duration, cases = parse_json_report(
            json_report
        )
        if json_duration > 0:
            duration = round(json_duration, 4)
    else:
        total, passed, failed, skipped, errors = _parse_stdout_counts(execution.stdout)

    combined_failed = failed + errors
    success = (
        execution.exit_code == 0
        and not execution.timed_out
        and combined_failed == 0
        and passed > 0
    )

    if claims:
        verified_claims = list(claims) if success else []
        unverified_claims = [] if success else list(claims)
    elif cases:
        verified_claims = [c.name for c in cases if c.status == "passed"]
        unverified_claims = [c.name for c in cases if c.status in ("failed", "error", "skipped")]
    else:
        verified_claims = []
        unverified_claims = [] if success else [execution.error or "No verified test cases executed."]

    if execution.timed_out:
        summary = f"Verification timed out after {execution.duration_seconds:.2f}s."
    elif success:
        summary = f"Verified: {passed}/{total} tests passed in {duration:.2f}s."
    else:
        summary = (
            f"Verification failed: {passed} passed, {combined_failed} failed/error "
            f"out of {total} total."
        )

    return VerificationReport(
        execution_id=execution.execution_id,
        success=success,
        total=total,
        passed=passed,
        failed=combined_failed,
        skipped=skipped,
        errors=errors,
        exit_code=execution.exit_code,
        timed_out=execution.timed_out,
        duration_seconds=duration,
        artifacts=list(execution.artifacts),
        test_cases=cases,
        verified_claims=verified_claims,
        unverified_claims=unverified_claims,
        summary=summary,
    )
