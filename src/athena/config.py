from dataclasses import dataclass, field
from pathlib import Path
import os

from dotenv import load_dotenv

# Load workspace .env if present (athena/.env or fallback to default search)
load_dotenv(Path(__file__).resolve().parents[2] / ".env")
load_dotenv()


def _default_model_name() -> str:
    return (
        os.getenv("OPENAI_MODEL", "").strip()
        or os.getenv("ATHENA_MODEL", "").strip()
        or "gpt-6-luna"
    )


def _default_api_mode() -> str:
    return os.getenv("OPENAI_API_MODE", "").strip().lower() or "chat_completions"


def _default_reasoning_effort() -> str | None:
    raw = os.getenv("OPENAI_REASONING_EFFORT")
    if raw is None:
        return None
    cleaned = raw.strip().lower()
    return cleaned or None


@dataclass(frozen=True)
class ExecutionBudgetConfig:
    """Default configurable execution limits for a harness task."""

    max_model_calls: int = 12
    max_tool_calls: int = 20
    max_iterations: int = 10
    max_execution_seconds: float = 300.0
    max_context_tokens: int = 16000
    max_tool_output_chars: int = 30000


@dataclass(frozen=True)
class AthenaConfig:
    """Runtime configuration and execution budgets for Athena."""

    model_name: str = field(default_factory=_default_model_name)
    api_mode: str = field(default_factory=_default_api_mode)
    reasoning_effort: str | None = field(default_factory=_default_reasoning_effort)
    temperature: float = 0.0
    max_tokens: int = 2000
    request_timeout_seconds: float = 60.0
    max_attempts_per_concept: int = 3
    max_llm_calls: int = 25
    max_concepts_in_plan: int = 4
    budget: ExecutionBudgetConfig = field(default_factory=ExecutionBudgetConfig)
