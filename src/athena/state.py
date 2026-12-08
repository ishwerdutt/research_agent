import operator
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class ResearchState(TypedDict, total=False):
    """Shared LangGraph state for Athena with reducers, loop guards, and budgets."""

    # Conversation & Request
    messages: Annotated[list[AnyMessage], add_messages]
    user_input: str
    user_id: str
    conversation_id: str

    # Routing
    intent: Literal[
        "learn",
        "research",
        "paper_analysis",
        "assessment",
        "general",
    ]

    # Learning
    topic: str
    learning_objective: str
    learning_plan: list[dict[str, Any]]
    prerequisites: list[str]
    concept_index: int
    current_concept: str

    # Research (future phases, reducer-safe for parallel fan-out)
    search_queries: Annotated[list[str], operator.add]
    web_results: Annotated[list[dict[str, Any]], operator.add]
    research_findings: Annotated[list[dict[str, Any]], operator.add]

    # Documents (future phases)
    document_ids: list[str]
    retrieved_documents: list[dict[str, Any]]
    citations: Annotated[list[dict[str, Any]], operator.add]

    # Assessment & Loop Guard
    question: str
    user_response: str
    evaluation: dict[str, Any]
    knowledge_gaps: Annotated[list[str], operator.add]
    attempt_count: int
    max_attempts: int
    skip_requested: bool

    # Generation
    explanation: str
    answer: str
    response_quality: dict[str, Any]

    # Memory
    learning_profile: dict[str, Any]
    session_summary: str

    # Workflow & Execution Budget
    current_step: str
    next_action: str
    llm_calls: int
    max_llm_calls: int
    error: str | None
