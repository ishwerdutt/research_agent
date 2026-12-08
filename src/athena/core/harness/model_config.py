from enum import Enum
import os
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field, field_validator

from athena.core.harness.errors import ModelError

if TYPE_CHECKING:
    from athena.config import AthenaConfig

_REASONING_MODEL_PREFIXES = ("gpt-6", "gpt-5", "o1", "o3", "o4")
_CHAT_TOOLS_REQUIRE_NONE_PREFIXES = ("gpt-6", "gpt-5")
VALID_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh"})


class APIType(str, Enum):
    """Supported OpenAI API endpoint modes."""

    CHAT_COMPLETIONS = "chat_completions"
    RESPONSES = "responses"


class WorkloadType(str, Enum):
    """Logical Athena workloads that can select distinct model/API profiles."""

    ROUTING = "routing"
    LEARNING = "learning"
    CODING = "coding"
    GENERAL = "general"
    COMPLEX_REASONING = "complex_reasoning"


_WORKLOAD_MODEL_ENV: dict[WorkloadType, str] = {
    WorkloadType.ROUTING: "ATHENA_ROUTING_MODEL",
    WorkloadType.LEARNING: "ATHENA_LEARNING_MODEL",
    WorkloadType.CODING: "ATHENA_CODING_MODEL",
    WorkloadType.GENERAL: "ATHENA_GENERAL_MODEL",
    WorkloadType.COMPLEX_REASONING: "ATHENA_COMPLEX_MODEL",
}


class ModelConfig(BaseModel):
    """Centralized provider, model, API endpoint, retry, and reasoning configuration."""

    provider: str = "openai"
    model: str = "gpt-6-luna"
    api_type: APIType = APIType.CHAT_COMPLETIONS
    reasoning_effort: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=2000, gt=0)
    request_timeout_seconds: float = Field(default=60.0, gt=0)
    max_retries: int = Field(default=2, ge=0)
    retry_backoff_seconds: float = Field(default=0.5, ge=0.0)

    @field_validator("model")
    @classmethod
    def _validate_model_not_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("ModelConfig.model must be a non-empty string.")
        return cleaned

    @field_validator("reasoning_effort")
    @classmethod
    def _validate_reasoning_effort(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            return None
        if cleaned not in VALID_REASONING_EFFORTS:
            valid = ", ".join(sorted(VALID_REASONING_EFFORTS))
            raise ValueError(
                f"Unsupported reasoning_effort '{value}'. Expected one of: {valid}."
            )
        return cleaned

    @classmethod
    def from_athena_config(cls, config: "AthenaConfig") -> "ModelConfig":
        """Build a validated ModelConfig from runtime AthenaConfig settings."""
        raw_mode = (config.api_mode or APIType.CHAT_COMPLETIONS.value).strip().lower()
        try:
            api_type = APIType(raw_mode)
        except ValueError as exc:
            valid = ", ".join(m.value for m in APIType)
            raise ModelError(
                f"Unsupported OPENAI_API_MODE '{config.api_mode}'. Expected one of: {valid}."
            ) from exc

        try:
            return cls(
                provider="openai",
                model=config.model_name,
                api_type=api_type,
                reasoning_effort=config.reasoning_effort,
                temperature=None,
                max_output_tokens=config.max_tokens,
                request_timeout_seconds=config.request_timeout_seconds,
            )
        except ValueError as exc:
            raise ModelError(f"Invalid model configuration: {exc}") from exc

    def for_workload(
        self,
        workload: WorkloadType,
        *,
        overrides: dict[WorkloadType, "ModelConfig"] | None = None,
    ) -> "ModelConfig":
        """Return the ModelConfig for a given workload, applying env or explicit overrides."""
        if overrides and workload in overrides:
            return overrides[workload]

        env_var = _WORKLOAD_MODEL_ENV.get(workload)
        env_model = os.getenv(env_var, "").strip() if env_var else ""
        updates: dict[str, object] = {}
        if env_model:
            updates["model"] = env_model
        if workload == WorkloadType.ROUTING and self.api_type == APIType.CHAT_COMPLETIONS:
            if self.requires_none_reasoning_for_chat_tools(env_model or self.model):
                updates["reasoning_effort"] = "none"
        return self.model_copy(update=updates) if updates else self

    def supports_reasoning(self, model_name: str | None = None) -> bool:
        """Return True when the target model supports reasoning_effort / reasoning.effort."""
        target = (model_name or self.model).strip().lower()
        return target.startswith(_REASONING_MODEL_PREFIXES)

    def requires_none_reasoning_for_chat_tools(self, model_name: str | None = None) -> bool:
        """Return True when Chat Completions rejects function tools unless reasoning_effort='none'."""
        target = (model_name or self.model).strip().lower()
        return target.startswith(_CHAT_TOOLS_REQUIRE_NONE_PREFIXES)

    def resolve_reasoning_effort(
        self,
        *,
        model_name: str | None = None,
        explicit_effort: str | None = None,
        has_tools: bool = False,
    ) -> str | None:
        """Resolve and validate reasoning effort for the active API endpoint and model."""
        target_model = (model_name or self.model).strip()
        raw_effort = explicit_effort if explicit_effort is not None else self.reasoning_effort
        normalized = raw_effort.strip().lower() if isinstance(raw_effort, str) else None
        if normalized == "":
            normalized = None

        if normalized is not None and normalized not in VALID_REASONING_EFFORTS:
            valid = ", ".join(sorted(VALID_REASONING_EFFORTS))
            raise ModelError(
                f"Unsupported reasoning_effort '{normalized}'. Expected one of: {valid}."
            )

        if self.api_type == APIType.CHAT_COMPLETIONS:
            if not normalized:
                if self.requires_none_reasoning_for_chat_tools(target_model):
                    return "none"
                return None

            if explicit_effort is None and not self.supports_reasoning(target_model):
                return None

            if (
                has_tools
                and self.requires_none_reasoning_for_chat_tools(target_model)
                and normalized != "none"
            ):
                raise ModelError(
                    f"Function tools with reasoning_effort='{normalized}' are not supported for "
                    f"{target_model} on /v1/chat/completions. Set reasoning_effort='none' "
                    "or use OPENAI_API_MODE=responses."
                )
            return normalized

        # APIType.RESPONSES
        if not normalized:
            return None
        if explicit_effort is None and not self.supports_reasoning(target_model):
            return None
        if explicit_effort is not None and not self.supports_reasoning(target_model):
            raise ModelError(
                f"reasoning_effort='{normalized}' is not supported for non-reasoning model '{target_model}'."
            )
        return normalized

    def resolve_temperature(
        self,
        *,
        model_name: str | None = None,
        explicit_temperature: float | None = None,
        resolved_effort: str | None = None,
    ) -> float | None:
        """Return temperature only when compatible with the target model and reasoning mode."""
        if explicit_temperature is not None:
            return explicit_temperature
        if self.temperature is None:
            return None
        if self.supports_reasoning(model_name) and resolved_effort not in (None, "none"):
            return None
        if self.requires_none_reasoning_for_chat_tools(model_name) and self.api_type == APIType.RESPONSES:
            if resolved_effort is not None and resolved_effort != "none":
                return None
        return self.temperature
