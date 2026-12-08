from pathlib import Path
from types import SimpleNamespace

from langgraph.types import Command
from pydantic import BaseModel, ValidationError
import pytest

from athena.config import AthenaConfig
from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness import (
    APIType,
    HarnessRuntime,
    ModelConfig,
    ModelError,
    OpenAIModelClient,
    OpenAIResponsesClient,
    PolicyContext,
    ToolDispatcher,
    WorkloadType,
    create_workload_client,
)
from athena.core.messages import HarnessMessage
from athena.graph import (
    CodeGenerationOutput,
    ImplementationPlan,
    ProposedFilePatch,
    SupervisorClassification,
    build_supervisor_graph,
)
from athena.tools import Permission, ToolDefinition, ToolRegistry


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "OPENAI_MODEL",
        "ATHENA_MODEL",
        "OPENAI_API_MODE",
        "OPENAI_REASONING_EFFORT",
        "ATHENA_ROUTING_MODEL",
        "ATHENA_CODING_MODEL",
        "ATHENA_COMPLEX_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


class _DummyAPIStatusError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class _EchoInput(BaseModel):
    text: str


class _EchoOutput(BaseModel):
    echoed: str


class _ScriptedResponsesSDK:
    def __init__(self, create_outcomes=None, parse_outcomes=None) -> None:
        self._create = list(create_outcomes or [])
        self._parse = list(parse_outcomes or [])
        self.create_calls: list[dict] = []
        self.parse_calls: list[dict] = []
        self.responses = self

    def create(self, **kwargs):
        self.create_calls.append(kwargs)
        outcome = self._create.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def parse(self, **kwargs):
        self.parse_calls.append(kwargs)
        outcome = self._parse.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _ScriptedChatSDK:
    def __init__(self, create_outcomes=None, parse_outcomes=None) -> None:
        self._create = list(create_outcomes or [])
        self._parse = list(parse_outcomes or [])
        self.create_calls: list[dict] = []
        self.parse_calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._do_create))
        self.beta = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(parse=self._do_parse))
        )

    def _do_create(self, **kwargs):
        self.create_calls.append(kwargs)
        outcome = self._create.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def _do_parse(self, **kwargs):
        self.parse_calls.append(kwargs)
        outcome = self._parse.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_model_config_validation_and_workload_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        ModelConfig(model="   ")

    with pytest.raises(ValidationError):
        ModelConfig(reasoning_effort="turbo")

    with pytest.raises(ValidationError):
        ModelConfig(temperature=2.5)

    resp_client = OpenAIResponsesClient(
        model_config=ModelConfig(model="gpt-4o-mini", api_type=APIType.RESPONSES),
        client=_ScriptedResponsesSDK(),
    )
    with pytest.raises(ModelError, match="non-reasoning model"):
        resp_client.generate(
            [HarnessMessage(role="user", content="Hi")],
            reasoning_effort="low",
        )

    monkeypatch.setenv("ATHENA_COMPLEX_MODEL", "gpt-6.2-sol")
    base = ModelConfig(
        model="gpt-6-luna",
        api_type=APIType.RESPONSES,
        reasoning_effort="low",
    )
    coding_client = create_workload_client(
        WorkloadType.CODING,
        base_model_config=base,
        client=_ScriptedResponsesSDK(),
    )
    complex_client = create_workload_client(
        WorkloadType.COMPLEX_REASONING,
        base_model_config=base,
        client=_ScriptedResponsesSDK(),
    )
    assert isinstance(coding_client, OpenAIResponsesClient)
    assert coding_client.model_config.model == "gpt-6-luna"
    assert isinstance(complex_client, OpenAIResponsesClient)
    assert complex_client.model_config.model == "gpt-6.2-sol"


def test_transient_retries_succeed_and_non_retryable_fails_fast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep_delays: list[float] = []
    monkeypatch.setattr("athena.core.harness.providers._common.time.sleep", sleep_delays.append)

    ok_resp = SimpleNamespace(
        model="gpt-6-luna",
        status="completed",
        error=None,
        output_text="Recovered!",
        output=[],
        usage=SimpleNamespace(input_tokens=5, output_tokens=2, total_tokens=7),
    )
    sdk = _ScriptedResponsesSDK(
        create_outcomes=[
            _DummyAPIStatusError("rate limited", 429),
            TimeoutError("read timed out"),
            ok_resp,
        ]
    )
    client = OpenAIResponsesClient(
        model_config=ModelConfig(
            model="gpt-6-luna",
            api_type=APIType.RESPONSES,
            reasoning_effort="low",
            max_retries=2,
            retry_backoff_seconds=0.25,
        ),
        client=sdk,
    )

    resp = client.generate([HarnessMessage(role="user", content="Hello")])
    assert resp.content == "Recovered!"
    assert len(sdk.create_calls) == 3
    assert sleep_delays == [0.25, 0.5]

    # Non-retryable 400 error should NOT retry
    sleep_delays.clear()
    bad_sdk = _ScriptedChatSDK(
        create_outcomes=[_DummyAPIStatusError("bad request", 400)]
    )
    chat_client = OpenAIModelClient(
        model_config=ModelConfig(
            model="gpt-6-luna",
            api_type=APIType.CHAT_COMPLETIONS,
            max_retries=2,
            retry_backoff_seconds=0.25,
        ),
        client=bad_sdk,
    )
    with pytest.raises(ModelError, match="bad request"):
        chat_client.generate([HarnessMessage(role="user", content="Hello")])
    assert len(bad_sdk.create_calls) == 1
    assert sleep_delays == []


def test_harness_runtime_tool_execution_with_responses_adapter(tmp_path: Path) -> None:
    registry = ToolRegistry(
        [
            ToolDefinition(
                name="echo_tool",
                description="Echo text.",
                input_schema=_EchoInput,
                output_schema=_EchoOutput,
                handler=lambda args: _EchoOutput(echoed=args.text.upper()),
                permission=Permission.READ,
            )
        ]
    )
    sdk = _ScriptedResponsesSDK(
        create_outcomes=[
            SimpleNamespace(
                model="gpt-6-luna",
                status="completed",
                error=None,
                output_text="",
                output=[
                    SimpleNamespace(
                        type="function_call",
                        id="fc_1",
                        call_id="call_echo_1",
                        name="echo_tool",
                        arguments='{"text": "athena"}',
                    )
                ],
                usage=SimpleNamespace(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
            SimpleNamespace(
                model="gpt-6-luna",
                status="completed",
                error=None,
                output_text="Echoed result is ATHENA.",
                output=[],
                usage=SimpleNamespace(input_tokens=20, output_tokens=6, total_tokens=26),
            ),
        ]
    )
    client = OpenAIModelClient(
        config=AthenaConfig(
            model_name="gpt-6-luna",
            api_mode="responses",
            reasoning_effort="low",
        ),
        client=sdk,
    )
    runtime = HarnessRuntime(
        model_client=client,
        dispatcher=ToolDispatcher(registry=registry),
        registry=registry,
    )
    result = runtime.run_step(
        "Run echo_tool on athena",
        policy_context=PolicyContext(workspace_root=tmp_path),
    )

    assert result.status == "completed"
    assert result.final_output == "Echoed result is ATHENA."
    assert result.model_calls == 2
    assert result.tool_calls == 1
    assert result.total_tokens == 41
    # Second turn input includes function_call + function_call_output
    second_input = sdk.create_calls[1]["input"]
    assert any(item.get("type") == "function_call" for item in second_input)
    assert any(
        item.get("type") == "function_call_output" and "ATHENA" in item.get("output", "")
        for item in second_input
    )


def test_supervisor_graph_coding_handles_model_error_gracefully(tmp_path: Path) -> None:
    sdk = _ScriptedResponsesSDK(
        parse_outcomes=[
            SimpleNamespace(
                error=None,
                output=[],
                output_parsed=SupervisorClassification(route="coding", topic="DAG"),
            ),
            SimpleNamespace(
                error=None,
                output=[],
                output_parsed=ImplementationPlan(summary="Plan"),
            ),
            _DummyAPIStatusError("bad schema request", 400),
        ]
    )
    client = OpenAIModelClient(
        model_config=ModelConfig(
            model="gpt-6-luna",
            api_type=APIType.RESPONSES,
            reasoning_effort="low",
            max_retries=1,
            retry_backoff_seconds=0.0,
        ),
        client=sdk,
    )
    bus = EventBus()
    events: list[AthenaEvent] = []
    bus.subscribe(events.append)

    graph = build_supervisor_graph(
        model_client=client,
        event_bus=bus,
        sqlite_path=tmp_path / "phase3.sqlite",
    )
    res = graph.invoke(
        {"user_input": "Implement DAG shortest paths", "workspace_root": str(tmp_path)},
        config={"configurable": {"thread_id": "phase3-err"}},
    )

    assert res["route"] == "coding"
    assert "Coding workflow halted" in res["answer"]
    assert "bad schema request" in res["error"]
    assert any(e.event_type == EventType.AGENT_FAILED for e in events)
