from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from athena.config import AthenaConfig
from athena.core.harness.errors import ModelError
from athena.core.harness.model_client import (
    ModelClient,
    OpenAIModelClient,
    _to_openai_messages,
)
from athena.core.messages import HarnessMessage, ToolCallRequest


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


class _FakeOpenAISDK:
    def __init__(self, create_impl=None, parse_impl=None) -> None:
        self.chat = SimpleNamespace(completions=create_impl or _FakeCompletions())
        self.beta = SimpleNamespace(
            chat=SimpleNamespace(completions=parse_impl or _FakeBetaParse())
        )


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
    client = OpenAIModelClient(
        config=AthenaConfig(model_name="gpt-6-luna", api_mode="responses"),
        client=sdk,
    )

    with pytest.raises(ModelError, match="api_mode='responses'"):
        client.generate([HarnessMessage(role="user", content="Hi")])
