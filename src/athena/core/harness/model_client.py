from typing import Any, Protocol, TypeVar, runtime_checkable

from openai import OpenAI
from pydantic import BaseModel

from athena.config import AthenaConfig
from athena.core.harness.errors import ModelError
from athena.core.harness.model_config import APIType, ModelConfig, WorkloadType
from athena.core.harness.providers.openai_chat import OpenAIChatClient, _to_openai_messages
from athena.core.harness.providers.openai_responses import OpenAIResponsesClient
from athena.core.messages import HarnessMessage, ModelResponse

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


def create_model_client(
    config: AthenaConfig | None = None,
    *,
    model_config: ModelConfig | None = None,
    client: OpenAI | None = None,
) -> ModelClient:
    """Create the configured ModelClient provider adapter."""
    resolved = model_config or ModelConfig.from_athena_config(config or AthenaConfig())
    if resolved.provider.strip().lower() != "openai":
        raise ModelError(f"Unsupported model provider '{resolved.provider}'.")

    if resolved.api_type == APIType.CHAT_COMPLETIONS:
        return OpenAIChatClient(model_config=resolved, client=client)
    if resolved.api_type == APIType.RESPONSES:
        return OpenAIResponsesClient(model_config=resolved, client=client)
    raise ModelError(f"Unsupported API type '{resolved.api_type}'.")


def create_workload_client(
    workload: WorkloadType,
    config: AthenaConfig | None = None,
    *,
    base_model_config: ModelConfig | None = None,
    overrides: dict[WorkloadType, ModelConfig] | None = None,
    client: OpenAI | None = None,
) -> ModelClient:
    """Create a ModelClient tailored to a specific Athena workload."""
    base = base_model_config or ModelConfig.from_athena_config(config or AthenaConfig())
    workload_cfg = base.for_workload(workload, overrides=overrides)
    return create_model_client(model_config=workload_cfg, client=client)


class OpenAIModelClient:
    """Facade selecting OpenAIChatClient or OpenAIResponsesClient from configuration."""

    def __init__(
        self,
        config: AthenaConfig | None = None,
        client: OpenAI | None = None,
        *,
        model_config: ModelConfig | None = None,
    ) -> None:
        resolved = model_config or ModelConfig.from_athena_config(config or AthenaConfig())
        self._model_config = resolved
        self._delegate = create_model_client(model_config=resolved, client=client)

    @property
    def model_config(self) -> ModelConfig:
        """Return the resolved ModelConfig backing this client."""
        return self._model_config

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Delegate generation to the configured OpenAI API adapter."""
        return self._delegate.generate(messages, tools=tools, **kwargs)

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[SchemaT],
        **kwargs: Any,
    ) -> SchemaT:
        """Delegate structured generation to the configured OpenAI API adapter."""
        return self._delegate.generate_structured(messages, output_schema, **kwargs)


__all__ = [
    "ModelClient",
    "OpenAIChatClient",
    "OpenAIModelClient",
    "OpenAIResponsesClient",
    "_to_openai_messages",
    "create_model_client",
    "create_workload_client",
]
