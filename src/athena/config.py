from dataclasses import dataclass, field
from pathlib import Path
import os

from dotenv import load_dotenv

# Load workspace .env if present (athena/.env or fallback to default search)
load_dotenv(Path(__file__).resolve().parents[2] / ".env")
load_dotenv()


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

    model_name: str = os.getenv("ATHENA_MODEL", "gpt-4o-mini")
    temperature: float = 0.0
    max_tokens: int = 2000
    request_timeout_seconds: float = 60.0
    max_attempts_per_concept: int = 3
    max_llm_calls: int = 25
    max_concepts_in_plan: int = 4
    budget: ExecutionBudgetConfig = field(default_factory=ExecutionBudgetConfig)
