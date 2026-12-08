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


_REASONING_CHAT_PREFIXES = ("gpt-6", "gpt-5", "o1", "o3", "o4")
_TOOLS_REQUIRE_NONE_REASONING_PREFIXES = ("gpt-6", "gpt-5")


def _supports_reasoning_effort(model: str) -> bool:
    return model.strip().lower().startswith(_REASONING_CHAT_PREFIXES)


def _requires_none_reasoning_for_chat_tools(model: str) -> bool:
    return model.strip().lower().startswith(_TOOLS_REQUIRE_NONE_REASONING_PREFIXES)


def _resolve_chat_reasoning_effort(
    model: str,
    explicit_effort: str | None,
    config_effort: str | None,
    *,
    has_tools: bool,
) -> str | None:
    """Resolve and validate reasoning_effort for Chat Completions requests."""
    raw_effort = explicit_effort if explicit_effort is not None else config_effort
    normalized = raw_effort.strip().lower() if isinstance(raw_effort, str) else None
    if not normalized:
        if _requires_none_reasoning_for_chat_tools(model):
            return "none"
        return None
    if explicit_effort is None and not _supports_reasoning_effort(model):
        # Avoid sending a global config reasoning_effort to non-reasoning models (e.g. gpt-4o-mini).
        return None

    if has_tools and _requires_none_reasoning_for_chat_tools(model) and normalized != "none":
        raise ModelError(
            f"Function tools with reasoning_effort='{normalized}' are not supported for "
            f"{model} on /v1/chat/completions. Set reasoning_effort='none' or use /v1/responses."
        )
    return normalized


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

    def _build_chat_request_kwargs(
        self,
        messages: list[HarnessMessage],
        *,
        has_tools: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        api_mode = (self._config.api_mode or "chat_completions").strip().lower()
        if api_mode != "chat_completions":
            raise ModelError(
                f"Configured api_mode='{api_mode}' is not supported by OpenAIModelClient "
                "(Chat Completions). Set OPENAI_API_MODE=chat_completions."
            )

        model = kwargs.pop("model", self._config.model_name)
        explicit_effort = kwargs.pop("reasoning_effort", None)
        resolved_effort = _resolve_chat_reasoning_effort(
            model,
            explicit_effort,
            self._config.reasoning_effort,
            has_tools=has_tools,
        )

        request_kwargs: dict[str, Any] = {
            "model": model,
            "messages": _to_openai_messages(messages),
            "max_completion_tokens": kwargs.pop("max_tokens", self._config.max_tokens),
        }
        if resolved_effort is not None:
            request_kwargs["reasoning_effort"] = resolved_effort
        request_kwargs.update(kwargs)
        return request_kwargs

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        request_kwargs = self._build_chat_request_kwargs(
            messages,
            has_tools=bool(tools),
            **kwargs,
        )
        if tools:
            request_kwargs["tools"] = tools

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
        request_kwargs = self._build_chat_request_kwargs(
            messages,
            has_tools=False,
            response_format=output_schema,
            **kwargs,
        )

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
