import json
from typing import Any, Protocol, TypeVar, runtime_checkable

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from athena.config import AthenaConfig
from athena.core.harness.errors import ModelError
from athena.core.messages import (
    HarnessMessage,
    ModelResponse,
    TokenUsage,
    ToolCallRequest,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)


@runtime_checkable
class ModelClient(Protocol):
    """Provider-independent model interface owned by the Athena harness."""

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Generate a response, optionally proposing structured tool calls."""
        ...

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[SchemaT],
        **kwargs: Any,
    ) -> SchemaT:
        """Generate and validate a response matching output_schema."""
        ...


def _to_openai_messages(messages: list[HarnessMessage]) -> list[dict[str, Any]]:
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


class OpenAIModelClient:
    """OpenAI SDK implementation of ModelClient (no LangChain agent wrappers)."""

    def __init__(
        self,
        config: AthenaConfig | None = None,
        client: OpenAI | None = None,
    ) -> None:
        self._config = config or AthenaConfig()
        self._client = client or OpenAI(timeout=self._config.request_timeout_seconds)

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        request_kwargs: dict[str, Any] = {
            "model": kwargs.pop("model", self._config.model_name),
            "messages": _to_openai_messages(messages),
            "max_completion_tokens": kwargs.pop("max_tokens", self._config.max_tokens),
        }
        if tools:
            request_kwargs["tools"] = tools
        request_kwargs.update(kwargs)

        try:
            completion = self._client.chat.completions.create(**request_kwargs)
        except Exception as exc:
            raise ModelError(f"OpenAI generate() failed: {exc}") from exc

        if not completion.choices:
            raise ModelError("OpenAI returned no completion choices.")

        choice = completion.choices[0]
        message = choice.message
        parsed_calls: list[ToolCallRequest] = []
        for raw_call in getattr(message, "tool_calls", None) or []:
            raw_args = raw_call.function.arguments or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError as exc:
                raise ModelError(
                    f"Model emitted invalid JSON arguments for tool '{raw_call.function.name}': {exc}"
                ) from exc
            if not isinstance(args, dict):
                raise ModelError(
                    f"Tool '{raw_call.function.name}' arguments must decode to a JSON object."
                )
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
        request_kwargs: dict[str, Any] = {
            "model": kwargs.pop("model", self._config.model_name),
            "messages": _to_openai_messages(messages),
            "response_format": output_schema,
            "max_completion_tokens": kwargs.pop("max_tokens", self._config.max_tokens),
        }
        request_kwargs.update(kwargs)

        try:
            completion = self._client.beta.chat.completions.parse(**request_kwargs)
        except Exception as exc:
            raise ModelError(f"OpenAI generate_structured() failed: {exc}") from exc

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
