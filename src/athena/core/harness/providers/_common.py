from collections.abc import Callable
import json
import time
from typing import Any, TypeVar

import openai

from athena.config import AthenaConfig
from athena.core.harness.errors import ModelError
from athena.core.harness.model_config import APIType, ModelConfig

_T = TypeVar("_T")
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_RETRYABLE_EXCEPTIONS = (
    TimeoutError,
    ConnectionError,
    openai.APITimeoutError,
    openai.APIConnectionError,
    openai.RateLimitError,
    openai.InternalServerError,
)


def is_retryable_error(exc: Exception) -> bool:
    """Return True for transient network, timeout, rate-limit, or 5xx API errors."""
    if isinstance(exc, ModelError):
        return False
    if isinstance(exc, _RETRYABLE_EXCEPTIONS):
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and status_code in _RETRYABLE_STATUS_CODES:
        return True
    return False


def call_with_retries(
    fn: Callable[[], _T],
    *,
    max_retries: int,
    backoff_seconds: float,
    operation_name: str,
    sleep_fn: Callable[[float], None] | None = None,
) -> _T:
    """Invoke a model SDK call with bounded exponential backoff on transient failures."""
    sleeper = sleep_fn or time.sleep
    attempt = 0
    while True:
        try:
            return fn()
        except ModelError:
            raise
        except Exception as exc:
            if attempt >= max_retries or not is_retryable_error(exc):
                raise ModelError(f"{operation_name} failed: {exc}") from exc
            delay = backoff_seconds * (2**attempt)
            if delay > 0:
                sleeper(delay)
            attempt += 1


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
