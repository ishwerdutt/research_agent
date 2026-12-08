import json
from typing import Any

from athena.config import AthenaConfig
from athena.core.harness.errors import ModelError
from athena.core.harness.model_config import APIType, ModelConfig


def resolve_provider_config(
    *,
    config: AthenaConfig | None = None,
    model_config: ModelConfig | None = None,
    required_api_type: APIType,
    adapter_name: str,
) -> ModelConfig:
    """Resolve ModelConfig from explicit config or AthenaConfig and verify API type."""
    if model_config is not None:
        resolved = model_config
    elif config is not None:
        resolved = ModelConfig.from_athena_config(config)
    else:
        resolved = ModelConfig.from_athena_config(AthenaConfig())

    if resolved.api_type != required_api_type:
        raise ModelError(
            f"{adapter_name} requires api_type='{required_api_type.value}', "
            f"got '{resolved.api_type.value}'."
        )
    return resolved


def parse_tool_arguments(tool_name: str, raw_arguments: str | None) -> dict[str, Any]:
    """Decode JSON tool call arguments into a dictionary or raise ModelError."""
    raw = raw_arguments or "{}"
    try:
        args = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ModelError(
            f"Model emitted invalid JSON arguments for tool '{tool_name}': {exc}"
        ) from exc
    if not isinstance(args, dict):
        raise ModelError(
            f"Tool '{tool_name}' arguments must decode to a JSON object."
        )
    return args
