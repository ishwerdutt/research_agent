from pathlib import Path
import sqlite3
from typing import Any, Literal

from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field

from athena.config import AthenaConfig
from athena.core.harness.model_client import ModelClient
from athena.core.messages import HarnessMessage
from athena.core.state import AthenaState


class SupervisorClassification(BaseModel):
    """Structured routing decision emitted by the supervisor classifier."""

    route: Literal["learning", "coding", "general"] = Field(
        description=(
            "'learning' for studying/explaining concepts, 'coding' for implementing, "
            "testing, or verifying paper code, and 'general' for direct Q&A."
        )
    )
    topic: str = Field(default="", description="Extracted core topic or task.")
    rationale: str = Field(default="", description="Brief reason for route choice.")


def get_budget_state(state: AthenaState, config: AthenaConfig) -> dict[str, Any]:
    """Return normalized budget tracking dictionary from AthenaState."""
    existing = dict(state.get("budget") or {})
    return {
        "model_calls": int(existing.get("model_calls", 0)),
        "max_model_calls": int(existing.get("max_model_calls", config.budget.max_model_calls)),
        "tool_calls": int(existing.get("tool_calls", 0)),
        "max_tool_calls": int(existing.get("max_tool_calls", config.budget.max_tool_calls)),
    }


def is_model_budget_exhausted(state: AthenaState, config: AthenaConfig) -> bool:
    """Return True when state model_calls has reached max_model_calls."""
    budget = get_budget_state(state, config)
    return budget["model_calls"] >= budget["max_model_calls"]


def increment_model_budget(state: AthenaState, config: AthenaConfig) -> dict[str, Any]:
    """Return updated budget dictionary with model_calls incremented by 1."""
    budget = get_budget_state(state, config)
    budget["model_calls"] += 1
    return budget


def classify_supervisor_route(
    user_input: str,
    model_client: ModelClient,
) -> SupervisorClassification:
    """Classify user_input into 'learning', 'coding', or 'general' via ModelClient."""
    return model_client.generate_structured(
        [
            HarnessMessage(
                role="system",
                content=(
                    "Classify the user's request into one workflow route:\n"
                    "- 'learning': wants to understand, study, or be quizzed on a concept.\n"
                    "- 'coding': wants to implement, patch, run, or verify code/tests "
                    "(including implementing paper algorithms).\n"
                    "- 'general': general question, greeting, or quick direct response."
                ),
            ),
            HarnessMessage(role="user", content=user_input),
        ],
        SupervisorClassification,
    )


def route_supervisor_intent(state: AthenaState) -> Literal["learning", "coding", "general"]:
    """Conditional edge router selecting the target subgraph from AthenaState."""
    if state.get("error"):
        return "general"
    route = state.get("route", "general")
    if route in ("learning", "coding", "general"):
        return route
    return "general"


def create_sqlite_checkpointer(db_path: str | Path) -> SqliteSaver:
    """Create a persistent SqliteSaver backed by a local SQLite database file."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    return SqliteSaver(conn)
