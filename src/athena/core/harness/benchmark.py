from collections.abc import Callable, Sequence
import math
import time
from typing import Any

from openai import OpenAI
from pydantic import BaseModel, Field

from athena.core.harness.errors import ModelError
from athena.core.harness.model_client import ModelClient, create_model_client
from athena.core.harness.model_config import APIType, ModelConfig, WorkloadType
from athena.core.messages import HarnessMessage, ModelResponse


class BenchmarkCase(BaseModel):
    """Single evaluation prompt testing tool calling or structured output."""

    name: str
    workload: WorkloadType
    messages: list[HarnessMessage]
    tools: list[dict[str, Any]] | None = None
    output_schema: type[BaseModel] | None = None
    expected_tool_name: str | None = None
    validator: Callable[[Any], bool] | None = Field(default=None, exclude=True)


class BenchmarkTrialResult(BaseModel):
    """Measured outcome of running one BenchmarkCase on one candidate config."""

    candidate_name: str
    case_name: str
    workload: WorkloadType
    model: str
    api_type: APIType
    reasoning_effort: str | None = None
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    tool_call_ok: bool | None = None
    structured_ok: bool | None = None
    success: bool
    error: str | None = None


class CandidateSummary(BaseModel):
    """Aggregated latency, token usage, and reliability metrics for a candidate."""

    candidate_name: str
    model: str
    api_type: APIType
    reasoning_effort: str | None = None
    runs: int
    successes: int
    success_rate: float
    avg_latency_ms: float
    p95_latency_ms: float
    total_tokens: int
    avg_tokens: float
    tool_call_reliability: float | None = None
    structured_reliability: float | None = None


class BenchmarkReport(BaseModel):
    """Complete benchmark results, candidate summaries, and workload recommendations."""

    trials: list[BenchmarkTrialResult] = Field(default_factory=list)
    summaries: list[CandidateSummary] = Field(default_factory=list)
    recommendations: dict[WorkloadType, str] = Field(default_factory=dict)


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * pct
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_values[low]
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (rank - low)


def _summarize_trials(trials: Sequence[BenchmarkTrialResult]) -> list[CandidateSummary]:
    grouped: dict[str, list[BenchmarkTrialResult]] = {}
    for trial in trials:
        grouped.setdefault(trial.candidate_name, []).append(trial)

    summaries: list[CandidateSummary] = []
    for name, items in grouped.items():
        first = items[0]
        runs = len(items)
        successes = sum(1 for t in items if t.success)
        latencies = sorted(t.latency_ms for t in items)
        total_tokens = sum(t.total_tokens for t in items)

        tool_trials = [t for t in items if t.tool_call_ok is not None]
        struct_trials = [t for t in items if t.structured_ok is not None]

        summaries.append(
            CandidateSummary(
                candidate_name=name,
                model=first.model,
                api_type=first.api_type,
                reasoning_effort=first.reasoning_effort,
                runs=runs,
                successes=successes,
                success_rate=round(successes / runs, 4),
                avg_latency_ms=round(sum(latencies) / runs, 2),
                p95_latency_ms=round(_percentile(latencies, 0.95), 2),
                total_tokens=total_tokens,
                avg_tokens=round(total_tokens / runs, 2),
                tool_call_reliability=(
                    round(sum(1 for t in tool_trials if t.tool_call_ok) / len(tool_trials), 4)
                    if tool_trials
                    else None
                ),
                structured_reliability=(
                    round(sum(1 for t in struct_trials if t.structured_ok) / len(struct_trials), 4)
                    if struct_trials
                    else None
                ),
            )
        )
    return summaries


def _recommend_by_workload(trials: Sequence[BenchmarkTrialResult]) -> dict[WorkloadType, str]:
    by_workload: dict[WorkloadType, dict[str, list[BenchmarkTrialResult]]] = {}
    for trial in trials:
        by_workload.setdefault(trial.workload, {}).setdefault(trial.candidate_name, []).append(trial)

    recommendations: dict[WorkloadType, str] = {}
    for workload, per_candidate in by_workload.items():
        best_name = min(
            per_candidate,
            key=lambda cname: (
                # Higher success rate wins; tie-break by lower latency then lower token usage.
                -sum(1 for t in per_candidate[cname] if t.success) / len(per_candidate[cname]),
                sum(t.latency_ms for t in per_candidate[cname]) / len(per_candidate[cname]),
                sum(t.total_tokens for t in per_candidate[cname]) / len(per_candidate[cname]),
            ),
        )
        recommendations[workload] = best_name
    return recommendations


class ModelBenchmarkRunner:
    """Evaluates latency, token usage, structured output, and tool-call reliability."""

    def __init__(
        self,
        *,
        sdk_client: OpenAI | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._sdk_client = sdk_client
        self._clock = clock or time.perf_counter

    def run(
        self,
        candidates: Sequence[tuple[str, ModelConfig] | tuple[str, ModelConfig, ModelClient]],
        cases: Sequence[BenchmarkCase],
        *,
        iterations: int = 1,
    ) -> BenchmarkReport:
        """Run all cases across all candidate model configurations."""
        if iterations < 1:
            raise ValueError("iterations must be >= 1.")

        trials: list[BenchmarkTrialResult] = []
        for entry in candidates:
            if len(entry) == 2:
                candidate_name, model_cfg = entry
                client = create_model_client(model_config=model_cfg, client=self._sdk_client)
            else:
                candidate_name, model_cfg, client = entry

            for _ in range(iterations):
                for case in cases:
                    trials.append(self._run_single(candidate_name, model_cfg, client, case))

        return BenchmarkReport(
            trials=trials,
            summaries=_summarize_trials(trials),
            recommendations=_recommend_by_workload(trials),
        )

    def _run_single(
        self,
        candidate_name: str,
        model_cfg: ModelConfig,
        client: ModelClient,
        case: BenchmarkCase,
    ) -> BenchmarkTrialResult:
        started = self._clock()
        input_tokens = 0
        output_tokens = 0
        total_tokens = 0
        tool_ok: bool | None = None
        structured_ok: bool | None = None
        error: str | None = None
        success = False

        try:
            if case.output_schema is not None:
                parsed = client.generate_structured(case.messages, case.output_schema)
                structured_ok = isinstance(parsed, case.output_schema) and (
                    case.validator(parsed) if case.validator is not None else True
                )
                success = bool(structured_ok)
            else:
                response: ModelResponse = client.generate(case.messages, tools=case.tools)
                input_tokens = response.usage.input_tokens
                output_tokens = response.usage.output_tokens
                total_tokens = response.usage.total_tokens

                if case.expected_tool_name is not None:
                    tool_ok = any(tc.name == case.expected_tool_name for tc in response.tool_calls)
                    extra_ok = case.validator(response) if case.validator is not None else True
                    success = bool(tool_ok and extra_ok)
                else:
                    success = (
                        case.validator(response)
                        if case.validator is not None
                        else bool(response.content.strip())
                    )
        except ModelError as exc:
            error = str(exc)
            if case.output_schema is not None:
                structured_ok = False
            elif case.expected_tool_name is not None:
                tool_ok = False
        except Exception as exc:
            error = str(exc)

        latency_ms = round((self._clock() - started) * 1000.0, 2)
        return BenchmarkTrialResult(
            candidate_name=candidate_name,
            case_name=case.name,
            workload=case.workload,
            model=model_cfg.model,
            api_type=model_cfg.api_type,
            reasoning_effort=model_cfg.reasoning_effort,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            tool_call_ok=tool_ok,
            structured_ok=structured_ok,
            success=success,
            error=error,
        )


class _RouteSample(BaseModel):
    route: str
    topic: str


def default_candidate_configs() -> list[tuple[str, ModelConfig]]:
    """Return the Section 4 recommended candidate configurations for benchmarking."""
    return [
        (
            "gpt-6-luna-chat-none",
            ModelConfig(
                model="gpt-6-luna",
                api_type=APIType.CHAT_COMPLETIONS,
                reasoning_effort="none",
            ),
        ),
        (
            "gpt-6-luna-responses-low",
            ModelConfig(
                model="gpt-6-luna",
                api_type=APIType.RESPONSES,
                reasoning_effort="low",
            ),
        ),
        (
            "gpt-6.2-sol-responses-medium",
            ModelConfig(
                model="gpt-6.2-sol",
                api_type=APIType.RESPONSES,
                reasoning_effort="medium",
            ),
        ),
    ]


def default_benchmark_cases() -> list[BenchmarkCase]:
    """Build representative benchmark cases across Athena workloads."""
    read_tool = {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a workspace file.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    }
    return [
        BenchmarkCase(
            name="routing_classification",
            workload=WorkloadType.ROUTING,
            messages=[
                HarnessMessage(
                    role="system",
                    content="Classify route as 'learning', 'coding', or 'general'.",
                ),
                HarnessMessage(
                    role="user",
                    content="Implement topological shortest path in Python and run pytest.",
                ),
            ],
            output_schema=_RouteSample,
            validator=lambda out: out.route in {"learning", "coding", "general"},
        ),
        BenchmarkCase(
            name="coding_tool_call",
            workload=WorkloadType.CODING,
            messages=[
                HarnessMessage(role="system", content="Use read_file to inspect code first."),
                HarnessMessage(role="user", content="Read source/shortest_paths_dag.py."),
            ],
            tools=[read_tool],
            expected_tool_name="read_file",
        ),
        BenchmarkCase(
            name="complex_reasoning_dag",
            workload=WorkloadType.COMPLEX_REASONING,
            messages=[
                HarnessMessage(role="system", content="Explain briefly and accurately."),
                HarnessMessage(
                    role="user",
                    content="Why does topological relaxation handle negative edge weights in a DAG?",
                ),
            ],
        ),
    ]


def format_benchmark_report(report: BenchmarkReport) -> str:
    """Format a BenchmarkReport as a readable Markdown summary."""
    lines = [
        "| Candidate | Model | API | Effort | Success | Avg ms | P95 ms | Avg Tokens | Tool Rel | Struct Rel |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for s in report.summaries:
        tool_rel = f"{s.tool_call_reliability:.0%}" if s.tool_call_reliability is not None else "n/a"
        struct_rel = (
            f"{s.structured_reliability:.0%}" if s.structured_reliability is not None else "n/a"
        )
        lines.append(
            f"| {s.candidate_name} | {s.model} | {s.api_type.value} | "
            f"{s.reasoning_effort or 'default'} | {s.success_rate:.0%} | "
            f"{s.avg_latency_ms:.1f} | {s.p95_latency_ms:.1f} | "
            f"{s.avg_tokens:.1f} | {tool_rel} | {struct_rel} |"
        )
    if report.recommendations:
        lines.append("\nWorkload recommendations:")
        for workload, winner in report.recommendations.items():
            lines.append(f"- {workload.value}: {winner}")
    return "\n".join(lines)


if __name__ == "__main__":
    runner = ModelBenchmarkRunner()
    result = runner.run(default_candidate_configs(), default_benchmark_cases())
    print(format_benchmark_report(result))
