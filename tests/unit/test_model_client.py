from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from athena.config import AthenaConfig
from athena.core.harness.errors import ModelError
from athena.core.harness.model_client import (
    ModelClient,
    OpenAIChatClient,
    OpenAIModelClient,
    OpenAIResponsesClient,
    _to_openai_messages,
    create_model_client,
)
from athena.core.harness.model_config import APIType, ModelConfig
from athena.core.harness.providers.openai_responses import (
    _to_responses_input,
    _to_responses_tools,
)
from athena.core.messages import HarnessMessage, ToolCallRequest


@pytest.fixture(autouse=True)
def _isolated_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep model client unit tests independent of local .env settings."""
    for key in (
        "OPENAI_MODEL",
        "ATHENA_MODEL",
        "OPENAI_API_MODE",
        "OPENAI_REASONING_EFFORT",
    ):
        monkeypatch.delenv(key, raising=False)


class SampleSchema(BaseModel):
    topic: str
    score: int


class _FakeCompletions:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self._result = result
        self._error = error
        self.last_kwargs: dict | None = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        if self._error:
            raise self._error
        return self._result


class _FakeBetaParse:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self._result = result
        self._error = error
        self.last_kwargs: dict | None = None

    def parse(self, **kwargs):
        self.last_kwargs = kwargs
        if self._error:
            raise self._error
        return self._result


class _FakeResponses:
    def __init__(
        self,
        create_result: object = None,
        parse_result: object = None,
        error: Exception | None = None,
    ) -> None:
        self._create_result = create_result
        self._parse_result = parse_result
        self._error = error
        self.last_create_kwargs: dict | None = None
        self.last_parse_kwargs: dict | None = None

    def create(self, **kwargs):
        self.last_create_kwargs = kwargs
        if self._error:
            raise self._error
        return self._create_result

    def parse(self, **kwargs):
        self.last_parse_kwargs = kwargs
        if self._error:
            raise self._error
        return self._parse_result


class _FakeOpenAISDK:
    def __init__(self, create_impl=None, parse_impl=None, responses_impl=None) -> None:
        self.chat = SimpleNamespace(completions=create_impl or _FakeCompletions())
        self.beta = SimpleNamespace(
            chat=SimpleNamespace(completions=parse_impl or _FakeBetaParse())
        )
        self.responses = responses_impl or _FakeResponses()


def test_openai_model_client_satisfies_protocol() -> None:
    client = OpenAIModelClient(client=_FakeOpenAISDK())
    assert isinstance(client, ModelClient)


def test_to_openai_messages_serializes_tool_calls_and_results() -> None:
    messages = [
        HarnessMessage(role="system", content="Be concise."),
        HarnessMessage(
            role="assistant",
            content="",
            tool_calls=[
                ToolCallRequest(call_id="call_1", name="search", arguments={"q": "attention"})
            ],
        ),
        HarnessMessage(role="tool", content="Found section 3.2", tool_call_id="call_1"),
    ]
    serialized = _to_openai_messages(messages)
    assert serialized[1]["tool_calls"][0]["function"]["name"] == "search"
    assert serialized[2]["tool_call_id"] == "call_1"


def test_generate_parses_content_tool_calls_and_usage() -> None:
    raw_call = SimpleNamespace(
        id="call_abc",
        function=SimpleNamespace(name="read_file", arguments='{"path": "attention.py"}'),
    )
    completion = SimpleNamespace(
        model="gpt-4o-mini",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(content="Let me check.", tool_calls=[raw_call]),
            )
        ],
    )
    sdk = _FakeOpenAISDK(create_impl=_FakeCompletions(result=completion))
    client = OpenAIModelClient(config=AthenaConfig(model_name="gpt-4o-mini"), client=sdk)

    resp = client.generate(
        [HarnessMessage(role="user", content="Read attention.py")],
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )
    assert resp.content == "Let me check."
    assert resp.tool_calls[0].call_id == "call_abc"
    assert resp.tool_calls[0].arguments == {"path": "attention.py"}
    assert resp.usage.total_tokens == 15


def test_generate_raises_model_error_on_invalid_tool_json() -> None:
    raw_call = SimpleNamespace(
        id="call_bad",
        function=SimpleNamespace(name="read_file", arguments="{bad json"),
    )
    completion = SimpleNamespace(
        model="gpt-4o-mini",
        usage=None,
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(content="", tool_calls=[raw_call]),
            )
        ],
    )
    sdk = _FakeOpenAISDK(create_impl=_FakeCompletions(result=completion))
    client = OpenAIModelClient(client=sdk)

    with pytest.raises(ModelError, match="invalid JSON arguments"):
        client.generate([HarnessMessage(role="user", content="Hi")])


def test_generate_structured_returns_validated_pydantic_model() -> None:
    parsed = SampleSchema(topic="Attention", score=5)
    completion = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed, refusal=None))]
    )
    sdk = _FakeOpenAISDK(parse_impl=_FakeBetaParse(result=completion))
    client = OpenAIModelClient(client=sdk)

    out = client.generate_structured(
        [HarnessMessage(role="user", content="Topic?")],
        SampleSchema,
    )
    assert out == parsed


def test_generate_structured_raises_model_error_on_refusal() -> None:
    completion = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(parsed=None, refusal="Cannot comply"))]
    )
    sdk = _FakeOpenAISDK(parse_impl=_FakeBetaParse(result=completion))
    client = OpenAIModelClient(client=sdk)

    with pytest.raises(ModelError, match="Cannot comply"):
        client.generate_structured([HarnessMessage(role="user", content="x")], SampleSchema)


def test_athena_config_reads_openai_env_vars_with_athena_fallback(monkeypatch) -> None:
    monkeypatch.setenv("ATHENA_MODEL", "gpt-4o-mini")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_MODE", raising=False)
    monkeypatch.delenv("OPENAI_REASONING_EFFORT", raising=False)

    cfg = AthenaConfig()
    assert cfg.model_name == "gpt-4o-mini"
    assert cfg.api_mode == "chat_completions"
    assert cfg.reasoning_effort is None

    monkeypatch.setenv("OPENAI_MODEL", "gpt-6-luna")
    monkeypatch.setenv("OPENAI_API_MODE", "chat_completions")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "none")

    cfg2 = AthenaConfig()
    assert cfg2.model_name == "gpt-6-luna"
    assert cfg2.api_mode == "chat_completions"
    assert cfg2.reasoning_effort == "none"


def test_gpt6_luna_defaults_to_reasoning_effort_none_with_tools() -> None:
    completion = SimpleNamespace(
        model="gpt-6-luna",
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=3, total_tokens=8),
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Ok.", tool_calls=None),
            )
        ],
    )
    completions_impl = _FakeCompletions(result=completion)
    sdk = _FakeOpenAISDK(create_impl=completions_impl)
    client = OpenAIModelClient(
        config=AthenaConfig(model_name="gpt-6-luna", reasoning_effort=None),
        client=sdk,
    )

    client.generate(
        [HarnessMessage(role="user", content="Check files")],
        tools=[{"type": "function", "function": {"name": "read_file"}}],
    )
    assert completions_impl.last_kwargs is not None
    assert completions_impl.last_kwargs["reasoning_effort"] == "none"


def test_gpt6_luna_structured_passes_configured_reasoning_effort() -> None:
    parsed = SampleSchema(topic="Attention", score=5)
    completion = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed, refusal=None))]
    )
    parse_impl = _FakeBetaParse(result=completion)
    sdk = _FakeOpenAISDK(parse_impl=parse_impl)
    client = OpenAIModelClient(
        config=AthenaConfig(model_name="gpt-6-luna", reasoning_effort="none"),
        client=sdk,
    )

    client.generate_structured([HarnessMessage(role="user", content="Topic?")], SampleSchema)
    assert parse_impl.last_kwargs is not None
    assert parse_impl.last_kwargs["reasoning_effort"] == "none"


def test_non_reasoning_model_omits_config_reasoning_effort() -> None:
    completion = SimpleNamespace(
        model="gpt-4o-mini",
        usage=None,
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="Hi", tool_calls=None),
            )
        ],
    )
    completions_impl = _FakeCompletions(result=completion)
    sdk = _FakeOpenAISDK(create_impl=completions_impl)
    client = OpenAIModelClient(
        config=AthenaConfig(model_name="gpt-4o-mini", reasoning_effort="none"),
        client=sdk,
    )

    client.generate([HarnessMessage(role="user", content="Hi")])
    assert completions_impl.last_kwargs is not None
    assert "reasoning_effort" not in completions_impl.last_kwargs


def test_gpt6_luna_with_tools_rejects_non_none_reasoning_effort() -> None:
    sdk = _FakeOpenAISDK()
    client = OpenAIModelClient(
        config=AthenaConfig(model_name="gpt-6-luna", reasoning_effort="low"),
        client=sdk,
    )

    with pytest.raises(ModelError, match="reasoning_effort='none'"):
        client.generate(
            [HarnessMessage(role="user", content="Run tool")],
            tools=[{"type": "function", "function": {"name": "read_file"}}],
        )


def test_unsupported_api_mode_raises_model_error() -> None:
    sdk = _FakeOpenAISDK()
    with pytest.raises(ModelError, match="Unsupported OPENAI_API_MODE"):
        OpenAIModelClient(
            config=AthenaConfig(model_name="gpt-6-luna", api_mode="unknown_mode"),
            client=sdk,
        )


def test_create_model_client_selects_adapter_by_api_type() -> None:
    sdk = _FakeOpenAISDK()
    chat_client = create_model_client(
        config=AthenaConfig(model_name="gpt-6-luna", api_mode="chat_completions"),
        client=sdk,
    )
    responses_client = create_model_client(
        config=AthenaConfig(
            model_name="gpt-6-luna",
            api_mode="responses",
            reasoning_effort="low",
        ),
        client=sdk,
    )
    assert isinstance(chat_client, OpenAIChatClient)
    assert isinstance(chat_client, ModelClient)
    assert isinstance(responses_client, OpenAIResponsesClient)
    assert isinstance(responses_client, ModelClient)


def test_to_responses_input_and_tools_translate_harness_formats() -> None:
    messages = [
        HarnessMessage(role="system", content="Be concise."),
        HarnessMessage(role="user", content="Read file"),
        HarnessMessage(
            role="assistant",
            content="Calling read_file.",
            tool_calls=[
                ToolCallRequest(call_id="call_1", name="read_file", arguments={"path": "a.py"})
            ],
        ),
        HarnessMessage(role="tool", content="print(1)", tool_call_id="call_1"),
    ]
    instructions, items = _to_responses_input(messages)
    assert instructions == "Be concise."
    assert items[0] == {"type": "message", "role": "user", "content": "Read file"}
    assert items[1] == {"type": "message", "role": "assistant", "content": "Calling read_file."}
    assert items[2]["type"] == "function_call"
    assert items[2]["call_id"] == "call_1"
    assert items[3] == {"type": "function_call_output", "call_id": "call_1", "output": "print(1)"}

    converted_tools = _to_responses_tools(
        [
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a workspace file.",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
                },
            }
        ]
    )
    assert converted_tools == [
        {
            "type": "function",
            "name": "read_file",
            "description": "Read a workspace file.",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        }
    ]


def test_responses_client_generate_parses_function_calls_reasoning_and_usage() -> None:
    fake_resp = SimpleNamespace(
        id="resp_1",
        model="gpt-6-luna",
        status="completed",
        error=None,
        output_text="",
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="output_text", text="Checking file.")],
            ),
            SimpleNamespace(
                type="function_call",
                id="fc_1",
                call_id="call_r1",
                name="read_file",
                arguments='{"path": "source/dag.py"}',
            ),
        ],
        usage=SimpleNamespace(input_tokens=20, output_tokens=10, total_tokens=30),
    )
    responses_impl = _FakeResponses(create_result=fake_resp)
    sdk = _FakeOpenAISDK(responses_impl=responses_impl)
    client = OpenAIModelClient(
        config=AthenaConfig(
            model_name="gpt-6-luna",
            api_mode="responses",
            reasoning_effort="low",
        ),
        client=sdk,
    )

    resp = client.generate(
        [
            HarnessMessage(role="system", content="System prompt"),
            HarnessMessage(role="user", content="Inspect dag.py"),
        ],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read file",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
    )

    assert responses_impl.last_create_kwargs is not None
    assert responses_impl.last_create_kwargs["reasoning"] == {"effort": "low"}
    assert responses_impl.last_create_kwargs["instructions"] == "System prompt"
    assert responses_impl.last_create_kwargs["tools"][0]["name"] == "read_file"
    assert resp.content == "Checking file."
    assert resp.finish_reason == "tool_calls"
    assert resp.tool_calls[0].call_id == "call_r1"
    assert resp.tool_calls[0].arguments == {"path": "source/dag.py"}
    assert resp.usage.total_tokens == 30


def test_responses_client_generate_structured_parses_and_handles_refusal() -> None:
    parsed = SampleSchema(topic="DAG Shortest Paths", score=10)
    ok_resp = SimpleNamespace(
        error=None,
        output=[],
        output_parsed=parsed,
    )
    responses_impl = _FakeResponses(parse_result=ok_resp)
    sdk = _FakeOpenAISDK(responses_impl=responses_impl)
    client = OpenAIResponsesClient(
        model_config=ModelConfig(
            model="gpt-6.2-sol",
            api_type=APIType.RESPONSES,
            reasoning_effort="medium",
            temperature=0.2,
        ),
        client=sdk,
    )

    out = client.generate_structured(
        [HarnessMessage(role="user", content="Summarize topic")],
        SampleSchema,
    )
    assert out == parsed
    assert responses_impl.last_parse_kwargs is not None
    assert responses_impl.last_parse_kwargs["text_format"] is SampleSchema
    assert responses_impl.last_parse_kwargs["reasoning"] == {"effort": "medium"}
    # Temperature is automatically omitted when reasoning effort is active on reasoning models.
    assert "temperature" not in responses_impl.last_parse_kwargs

    refusal_resp = SimpleNamespace(
        error=None,
        output_parsed=None,
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="refusal", refusal="Policy refusal")],
            )
        ],
    )
    refusal_sdk = _FakeOpenAISDK(responses_impl=_FakeResponses(parse_result=refusal_resp))
    refusal_client = OpenAIResponsesClient(
        model_config=ModelConfig(model="gpt-6-luna", api_type=APIType.RESPONSES),
        client=refusal_sdk,
    )
    with pytest.raises(ModelError, match="Policy refusal"):
        refusal_client.generate_structured(
            [HarnessMessage(role="user", content="x")],
            SampleSchema,
        )


def test_responses_client_rejects_invalid_tool_json() -> None:
    bad_resp = SimpleNamespace(
        error=None,
        output_text="",
        output=[
            SimpleNamespace(
                type="function_call",
                id="fc_bad",
                call_id="call_bad",
                name="read_file",
                arguments="{broken",
            )
        ],
        usage=None,
    )
    sdk = _FakeOpenAISDK(responses_impl=_FakeResponses(create_result=bad_resp))
    client = OpenAIResponsesClient(
        model_config=ModelConfig(model="gpt-6-luna", api_type=APIType.RESPONSES),
        client=sdk,
    )
    with pytest.raises(ModelError, match="invalid JSON arguments"):
        client.generate([HarnessMessage(role="user", content="Hi")])
