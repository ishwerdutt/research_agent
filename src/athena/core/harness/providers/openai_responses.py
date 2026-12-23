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


def _to_responses_input(
    messages: list[HarnessMessage],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Convert HarnessMessages into Responses API (instructions, input_items)."""
    system_parts: list[str] = []
    input_items: list[dict[str, Any]] = []

    for msg in messages:
        if msg.role == "system":
            if msg.content:
                system_parts.append(msg.content)
            continue

        if msg.role == "user":
            input_items.append({"type": "message", "role": "user", "content": msg.content})
            continue

        if msg.role == "assistant":
            if msg.content:
                input_items.append(
                    {"type": "message", "role": "assistant", "content": msg.content}
                )
            for tc in msg.tool_calls:
                input_items.append(
                    {
                        "type": "function_call",
                        "call_id": tc.call_id,
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments),
                    }
                )
            continue

        if msg.role == "tool":
            if not msg.tool_call_id:
                raise ModelError("Tool message requires tool_call_id for Responses API.")
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": msg.tool_call_id,
                    "output": msg.content,
                }
            )

    instructions = "\n\n".join(system_parts) if system_parts else None
    return instructions, input_items


def _to_responses_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Chat Completions tool schemas to Responses API function tool schemas."""
    converted: list[dict[str, Any]] = []
    for tool in tools:
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            fn = tool["function"]
            entry: dict[str, Any] = {
                "type": "function",
                "name": fn["name"],
                "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            }
            if fn.get("description"):
                entry["description"] = fn["description"]
            if "strict" in fn:
                entry["strict"] = fn["strict"]
            converted.append(entry)
        else:
            converted.append(tool)
    return converted


def _extract_responses_text_and_refusal(response: Any) -> tuple[str, str | None]:
    """Extract concatenated assistant text and optional refusal from a Responses payload."""
    refusal_text: str | None = None
    text_chunks: list[str] = []

    for item in getattr(response, "output", None) or []:
        if getattr(item, "type", None) != "message":
            continue
        for part in getattr(item, "content", None) or []:
            part_type = getattr(part, "type", None)
            if part_type == "refusal" and refusal_text is None:
                refusal_text = getattr(part, "refusal", None) or "Model refused request."
            elif part_type in ("output_text", "text"):
                text = getattr(part, "text", None)
                if text:
                    text_chunks.append(text)

    output_text = getattr(response, "output_text", None)
    if text_chunks:
        return "".join(text_chunks), refusal_text
    return (output_text or ""), refusal_text


class OpenAIResponsesClient:
    """OpenAI Responses API adapter implementing Athena's ModelClient protocol."""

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
            required_api_type=APIType.RESPONSES,
            adapter_name="OpenAIResponsesClient",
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

        reasoning_arg = kwargs.pop("reasoning", None)
        explicit_effort = kwargs.pop("reasoning_effort", None)
        if explicit_effort is None and isinstance(reasoning_arg, dict):
            explicit_effort = reasoning_arg.get("effort")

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
        max_output_tokens = kwargs.pop(
            "max_output_tokens",
            kwargs.pop("max_tokens", self._model_config.max_output_tokens),
        )

        instructions, input_items = _to_responses_input(messages)
        request_kwargs: dict[str, Any] = {
            "model": model,
            "input": input_items,
        }
        if instructions:
            request_kwargs["instructions"] = instructions
        if max_output_tokens is not None:
            request_kwargs["max_output_tokens"] = max_output_tokens
        if resolved_effort is not None:
            request_kwargs["reasoning"] = {"effort": resolved_effort}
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
        """Generate a Responses API output, optionally proposing function tool calls."""
        request_kwargs = self._build_request_kwargs(
            messages,
            has_tools=bool(tools),
            **kwargs,
        )
        if tools:
            request_kwargs["tools"] = _to_responses_tools(tools)

        response = call_with_retries(
            lambda: self._client.responses.create(**request_kwargs),
            max_retries=self._model_config.max_retries,
            backoff_seconds=self._model_config.retry_backoff_seconds,
            operation_name="OpenAI responses.create()",
        )

        resp_error = getattr(response, "error", None)
        if resp_error is not None:
            raise ModelError(f"OpenAI responses.create() returned error: {resp_error}")

        parsed_calls: list[ToolCallRequest] = []
        for item in getattr(response, "output", None) or []:
            if getattr(item, "type", None) != "function_call":
                continue
            name = getattr(item, "name", "")
            call_id = getattr(item, "call_id", "") or getattr(item, "id", "")
            args = parse_tool_arguments(name, getattr(item, "arguments", None))
            parsed_calls.append(
                ToolCallRequest(
                    call_id=call_id,
                    name=name,
                    arguments=args,
                )
            )

        content, _ = _extract_responses_text_and_refusal(response)
        usage_obj = getattr(response, "usage", None)
        usage = TokenUsage(
            input_tokens=getattr(usage_obj, "input_tokens", 0) or 0,
            output_tokens=getattr(usage_obj, "output_tokens", 0) or 0,
            total_tokens=getattr(usage_obj, "total_tokens", 0) or 0,
        )
        finish_reason = "tool_calls" if parsed_calls else getattr(response, "status", None)
        return ModelResponse(
            content=content,
            tool_calls=parsed_calls,
            model=getattr(response, "model", request_kwargs["model"]),
            finish_reason=finish_reason,
            usage=usage,
        )

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[SchemaT],
        **kwargs: Any,
    ) -> SchemaT:
        """Generate and validate a structured Pydantic response via responses.parse."""
        request_kwargs = self._build_request_kwargs(
            messages,
            has_tools=False,
            text_format=output_schema,
            **kwargs,
        )

        response = call_with_retries(
            lambda: self._client.responses.parse(**request_kwargs),
            max_retries=self._model_config.max_retries,
            backoff_seconds=self._model_config.retry_backoff_seconds,
            operation_name="OpenAI responses.parse()",
        )

        resp_error = getattr(response, "error", None)
        if resp_error is not None:
            raise ModelError(f"OpenAI responses.parse() returned error: {resp_error}")

        parsed = getattr(response, "output_parsed", None)
        if parsed is None:
            _, refusal = _extract_responses_text_and_refusal(response)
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
