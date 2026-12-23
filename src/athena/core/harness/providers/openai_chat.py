import json
from typing import Any, TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from athena.config import AthenaConfig
from athena.core.harness.errors import ModelError
from athena.core.harness.model_config import APIType, ModelConfig
from athena.core.harness.providers._common import (
    call_with_retries,
    parse_tool_arguments,
    resolve_provider_config,
)
from athena.core.messages import (
    HarnessMessage,
    ModelResponse,
    TokenUsage,
    ToolCallRequest,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)


def _to_openai_messages(messages: list[HarnessMessage]) -> list[dict[str, Any]]:
    """Serialize normalized HarnessMessages to OpenAI Chat Completions messages."""
    payload: list[dict[str, Any]] = []
    for msg in messages:
        entry: dict[str, Any] = {"role": msg.role, "content": msg.content}
        if msg.role == "assistant" and msg.tool_calls:
            entry["tool_calls"] = [
                {
                    "id": tc.call_id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments),
                    },
                }
                for tc in msg.tool_calls
            ]
        if msg.role == "tool" and msg.tool_call_id:
            entry["tool_call_id"] = msg.tool_call_id
        if msg.name:
            entry["name"] = msg.name
        payload.append(entry)
    return payload


class OpenAIChatClient:
    """OpenAI Chat Completions adapter implementing Athena's ModelClient protocol."""

    def __init__(
        self,
        config: AthenaConfig | None = None,
        client: OpenAI | None = None,
        *,
        model_config: ModelConfig | None = None,
    ) -> None:
        self._model_config = resolve_provider_config(
            config=config,
            model_config=model_config,
            required_api_type=APIType.CHAT_COMPLETIONS,
            adapter_name="OpenAIChatClient",
        )
        self._client = client or OpenAI(
            timeout=self._model_config.request_timeout_seconds,
            max_retries=0,
        )

    @property
    def model_config(self) -> ModelConfig:
        """Return the resolved ModelConfig for this adapter."""
        return self._model_config

    def _build_request_kwargs(
        self,
        messages: list[HarnessMessage],
        *,
        has_tools: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        model = kwargs.pop("model", self._model_config.model)
        explicit_effort = kwargs.pop("reasoning_effort", None)
        resolved_effort = self._model_config.resolve_reasoning_effort(
            model_name=model,
            explicit_effort=explicit_effort,
            has_tools=has_tools,
        )
        explicit_temp = kwargs.pop("temperature", None)
        resolved_temp = self._model_config.resolve_temperature(
            model_name=model,
            explicit_temperature=explicit_temp,
            resolved_effort=resolved_effort,
        )
        max_tokens = kwargs.pop("max_tokens", self._model_config.max_output_tokens)

        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": _to_openai_messages(messages),
        }
        if max_tokens is not None:
            request_kwargs["max_completion_tokens"] = max_tokens
        if resolved_effort is not None:
            request_kwargs["reasoning_effort"] = resolved_effort
        if resolved_temp is not None:
            request_kwargs["temperature"] = resolved_temp
        request_kwargs.update(kwargs)
        return request_kwargs

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Generate a chat completion response, optionally proposing tool calls."""
        request_kwargs = self._build_request_kwargs(
            messages,
            has_tools=bool(tools),
            **kwargs,
        )
        if tools:
            request_kwargs["tools"] = tools

        completion = call_with_retries(
            lambda: self._client.chat.completions.create(**request_kwargs),
            max_retries=self._model_config.max_retries,
            backoff_seconds=self._model_config.retry_backoff_seconds,
            operation_name="OpenAI generate()",
        )

        if not completion.choices:
            raise ModelError("OpenAI returned no completion choices.")

        choice = completion.choices[0]
        message = choice.message
        parsed_calls: list[ToolCallRequest] = []
        for raw_call in getattr(message, "tool_calls", None) or []:
            args = parse_tool_arguments(raw_call.function.name, raw_call.function.arguments)
            parsed_calls.append(
                ToolCallRequest(
                    call_id=raw_call.id,
                    name=raw_call.function.name,
                    arguments=args,
                )
            )

        usage_obj = getattr(completion, "usage", None)
        usage = TokenUsage(
            input_tokens=getattr(usage_obj, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage_obj, "completion_tokens", 0) or 0,
            total_tokens=getattr(usage_obj, "total_tokens", 0) or 0,
        )
        return ModelResponse(
            content=message.content or "",
            tool_calls=parsed_calls,
            model=getattr(completion, "model", request_kwargs["model"]),
            finish_reason=choice.finish_reason,
            usage=usage,
        )

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[SchemaT],
        **kwargs: Any,
    ) -> SchemaT:
        """Generate and validate a structured Pydantic response via beta.chat.completions.parse."""
        request_kwargs = self._build_request_kwargs(
            messages,
            has_tools=False,
            response_format=output_schema,
            **kwargs,
        )

        completion = call_with_retries(
            lambda: self._client.beta.chat.completions.parse(**request_kwargs),
            max_retries=self._model_config.max_retries,
            backoff_seconds=self._model_config.retry_backoff_seconds,
            operation_name="OpenAI generate_structured()",
        )

        if not completion.choices:
            raise ModelError("OpenAI returned no structured completion choices.")

        message = completion.choices[0].message
        parsed = getattr(message, "parsed", None)
        if parsed is None:
            refusal = getattr(message, "refusal", None)
            raise ModelError(
                f"Structured output missing for {output_schema.__name__}"
                + (f": {refusal}" if refusal else ".")
            )
        if isinstance(parsed, output_schema):
            return parsed
        try:
            return output_schema.model_validate(parsed)
        except ValidationError as exc:
            raise ModelError(f"Structured output validation failed: {exc}") from exc
