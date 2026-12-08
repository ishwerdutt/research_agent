"""Structured verification reports, JUnit/JSON parsing, and numerical helpers."""

from athena.verification.numerical import (
    NumericalCheckError,
    assert_allclose,
    assert_finite,
    assert_shape,
    infer_shape,
    render_numerical_test_helpers,
)
from athena.verification.pytest_runner import PytestVerifier
from athena.verification.report import (
    TestCaseResult,
    VerificationReport,
    build_verification_report,
    parse_json_report,
    parse_junit_xml,
)

__all__ = [
    "NumericalCheckError",
    "PytestVerifier",
    "TestCaseResult",
    "VerificationReport",
    "assert_allclose",
    "assert_finite",
    "assert_shape",
    "build_verification_report",
    "infer_shape",
    "parse_json_report",
    "parse_junit_xml",
    "render_numerical_test_helpers",
]
