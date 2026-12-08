import operator
from typing import Annotated, Any, Literal, TypedDict


class AthenaState(TypedDict, total=False):
    """Shared JSON-serializable LangGraph state across supervisor, learning, and coding flows."""

    # Conversation & Request
    messages: Annotated[list[dict[str, Any]], operator.add]
    user_input: str
    run_id: str
    thread_id: str
    workspace_root: str
    project_id: str

    # Routing & Workflow
    route: Literal["learning", "coding", "general"]
    intent: str
    topic: str
    current_step: str

    # Execution Budget & Audit Traces
    budget: dict[str, Any]
    traces: Annotated[list[dict[str, Any]], operator.add]

    # Approval & Artifacts
    pending_approval: dict[str, Any] | None
    approval_decision: dict[str, Any] | None
    approved_call_ids: list[str]
    artifacts: Annotated[list[dict[str, Any]], operator.add]

    # Paper / Workspace Context
    paper_excerpts: list[str]
    workspace_tree: list[str]
    citations: Annotated[list[dict[str, Any]], operator.add]

    # Learning Subgraph
    learning_objective: str
    learning_plan: list[dict[str, Any]]
    prerequisites: list[str]
    concept_index: int
    current_concept: str
    question: str
    user_response: str
    evaluation: dict[str, Any]
    knowledge_gaps: Annotated[list[str], operator.add]
    attempt_count: int
    max_attempts: int
    skip_requested: bool
    explanation: str
    session_summary: str

    # Coding Subgraph
    implementation_plan: str
    proposed_files: list[dict[str, Any]]
    repair_count: int
    max_repairs: int
    verification_report: dict[str, Any] | None

    # Final Output & Error
    answer: str
    error: str | None
