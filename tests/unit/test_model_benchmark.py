from typing import Any

from pydantic import BaseModel

from athena.core.harness import (
    APIType,
    BenchmarkCase,
    ModelBenchmarkRunner,
    ModelConfig,
    ModelError,
    WorkloadType,
    default_benchmark_cases,
    default_candidate_configs,
    format_benchmark_report,
)
from athena.core.messages import HarnessMessage, ModelResponse, TokenUsage, ToolCallRequest
from athena.graph import SupervisorClassification, build_supervisor_graph


class _FakeBenchClient:
    def __init__(
        self,
        *,
        route: str = "coding",
        tool_name: str | None = "read_file",
        tokens: int = 25,
        fail_structured: bool = False,
        fail_tool: bool = False,
    ) -> None:
        self._route = route
        self._tool_name = tool_name
        self._tokens = tokens
        self._fail_structured = fail_structured
        self._fail_tool = fail_tool
        self.calls: list[str] = []

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        self.calls.append("generate")
        if tools and not self._fail_tool and self._tool_name:
            return ModelResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        call_id="call_1",
                        name=self._tool_name,
                        arguments={"path": "source/shortest_paths_dag.py"},
                    )
                ],
                usage=TokenUsage(input_tokens=15, output_tokens=10, total_tokens=self._tokens),
            )
        if tools and self._fail_tool:
            return ModelResponse(
                content="I cannot call tools.",
                tool_calls=[],
                usage=TokenUsage(total_tokens=self._tokens),
            )
        return ModelResponse(
            content="Topological relaxation visits every edge after its source is finalized.",
            usage=TokenUsage(input_tokens=15, output_tokens=10, total_tokens=self._tokens),
        )

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        self.calls.append("generate_structured")
        if self._fail_structured:
            raise ModelError("Structured parse failed")
        return output_schema.model_validate({"route": self._route, "topic": "DAG"})


def test_benchmark_runner_measures_latency_tokens_reliability_and_recommends() -> None:
    ticks = iter([0.0, 0.010, 0.010, 0.020, 0.020, 0.030, 0.030, 0.080, 0.080, 0.130, 0.130, 0.180])
    runner = ModelBenchmarkRunner(clock=lambda: next(ticks))

    fast_chat_cfg = ModelConfig(
        model="gpt-6-luna",
        api_type=APIType.CHAT_COMPLETIONS,
        reasoning_effort="none",
    )
    reliable_resp_cfg = ModelConfig(
        model="gpt-6-luna",
        api_type=APIType.RESPONSES,
        reasoning_effort="low",
    )

    # Candidate 1 is faster (10ms) but fails tool calling; Candidate 2 passes everything (50ms).
    fast_failing_client = _FakeBenchClient(fail_tool=True, tokens=18)
    reliable_client = _FakeBenchClient(fail_tool=False, tokens=40)

    cases = default_benchmark_cases()
    report = runner.run(
        [
            ("fast-chat", fast_chat_cfg, fast_failing_client),
            ("reliable-responses", reliable_resp_cfg, reliable_client),
        ],
        cases,
    )

    assert len(report.trials) == 6
    by_name = {s.candidate_name: s for s in report.summaries}
    assert by_name["fast-chat"].tool_call_reliability == 0.0
    assert by_name["fast-chat"].structured_reliability == 1.0
    assert by_name["fast-chat"].avg_latency_ms == 10.0

    assert by_name["reliable-responses"].tool_call_reliability == 1.0
    assert by_name["reliable-responses"].success_rate == 1.0
    assert by_name["reliable-responses"].avg_latency_ms == 50.0

    # Routing ties on 100% success rate, so faster candidate wins; coding picks reliable candidate.
    assert report.recommendations[WorkloadType.ROUTING] == "fast-chat"
    assert report.recommendations[WorkloadType.CODING] == "reliable-responses"

    markdown = format_benchmark_report(report)
    assert "fast-chat" in markdown
    assert "reliable-responses" in markdown
    assert "Workload recommendations:" in markdown


def test_default_candidates_cover_chat_and_responses() -> None:
    configs = default_candidate_configs()
    names = [name for name, _ in configs]
    assert "gpt-6-luna-chat-none" in names
    assert "gpt-6-luna-responses-low" in names
    assert "gpt-6.2-sol-responses-medium" in names


def test_supervisor_graph_uses_distinct_workload_clients() -> None:
    routing_client = _FakeBenchClient(route="general")
    general_client = _FakeBenchClient()

    class _StrictRoutingClient:
        def __init__(self) -> None:
            self.called = 0

        def generate(self, messages, tools=None, **kwargs):
            raise AssertionError("Routing client should not run general generation.")

        def generate_structured(self, messages, output_schema, **kwargs):
            self.called += 1
            return SupervisorClassification(route="general", topic="greeting")

    strict_router = _StrictRoutingClient()
    graph = build_supervisor_graph(
        workload_clients={
            WorkloadType.ROUTING: strict_router,
            WorkloadType.GENERAL: general_client,
        }
    )
    res = graph.invoke(
        {"user_input": "Hello"},
        config={"configurable": {"thread_id": "workload-split-1"}},
    )

    assert strict_router.called == 1
    assert general_client.calls == ["generate"]
    assert res["route"] == "general"
    assert "Topological relaxation" in res["answer"]
