from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from athena.config import AthenaConfig
from athena.core.events import EventBus
from athena.core.harness.budget import BudgetTracker, ExecutionBudget
from athena.core.harness.dispatcher import ToolDispatcher
from athena.core.harness.errors import ModelError
from athena.core.harness.model_client import (
    ModelClient,
    create_workload_client,
)
from athena.core.harness.model_config import WorkloadType
from athena.core.harness.policy import PolicyContext
from athena.core.harness.runtime import HarnessRuntime
from athena.core.messages import HarnessMessage
from athena.core.state import AthenaState
from athena.graph.coding.graph import build_coding_subgraph
from athena.graph.learning.graph import build_learning_subgraph
from athena.graph.routing import (
    classify_supervisor_route,
    create_sqlite_checkpointer,
    get_budget_state,
    increment_model_budget,
    is_model_budget_exhausted,
    route_supervisor_intent,
)
from athena.tools.registry import ToolRegistry


def build_supervisor_graph(
    *,
    model_client: ModelClient | None = None,
    workload_clients: dict[WorkloadType, ModelClient] | None = None,
    dispatcher: ToolDispatcher | None = None,
    registry: ToolRegistry | None = None,
    config: AthenaConfig | None = None,
    event_bus: EventBus | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    sqlite_path: str | Path | None = None,
):
    """Build the v2.0 LangGraph supervisor routing between learning, coding, and general."""
    cfg = config or AthenaConfig()

    def _client_for(workload: WorkloadType) -> ModelClient:
        if workload_clients and workload in workload_clients:
            return workload_clients[workload]
        if model_client is not None:
            return model_client
        return create_workload_client(workload, cfg)

    routing_client = _client_for(WorkloadType.ROUTING)
    learning_client = _client_for(WorkloadType.LEARNING)
    coding_client = _client_for(WorkloadType.CODING)
    general_client = _client_for(WorkloadType.GENERAL)
    active_registry = registry or ToolRegistry()
    active_dispatcher = dispatcher or ToolDispatcher(registry=active_registry)
    bus = event_bus or EventBus()

    if checkpointer is not None:
        saver: BaseCheckpointSaver = checkpointer
    elif sqlite_path is not None:
        saver = create_sqlite_checkpointer(sqlite_path)
    else:
        saver = MemorySaver()

    learning_subgraph = build_learning_subgraph(
        learning_client,
        config=cfg,
        event_bus=bus,
        checkpointer=None,
    )
    coding_subgraph = build_coding_subgraph(
        coding_client,
        dispatcher=active_dispatcher,
        registry=active_registry,
        config=cfg,
        event_bus=bus,
        checkpointer=None,
    )

    def supervisor(state: AthenaState) -> dict[str, Any]:
        user_text = str(state.get("user_input", "")).strip()
        if not user_text:
            return {
                "route": "general",
                "error": "Empty user input.",
                "budget": get_budget_state(state, cfg),
                "current_step": "supervisor",
            }
        if is_model_budget_exhausted(state, cfg):
            return {
                "route": "general",
                "error": "Execution budget reached before routing.",
                "budget": get_budget_state(state, cfg),
                "current_step": "supervisor",
            }

        forced_route = str(state.get("route") or "").strip().lower()
        if forced_route in ("learning", "coding", "general"):
            return {
                "user_input": user_text,
                "route": forced_route,
                "intent": forced_route,
                "topic": str(state.get("topic") or user_text),
                "budget": get_budget_state(state, cfg),
                "current_step": "supervisor",
            }

        try:
            classification = classify_supervisor_route(user_text, routing_client)
        except ModelError as exc:
            return {
                "route": "general",
                "error": str(exc),
                "budget": get_budget_state(state, cfg),
                "current_step": "supervisor",
            }

        return {
            "user_input": user_text,
            "route": classification.route,
            "intent": classification.route,
            "topic": classification.topic or user_text,
            "budget": increment_model_budget(state, cfg),
            "current_step": "supervisor",
        }

    def general_node(state: AthenaState) -> dict[str, Any]:
        if state.get("error"):
            msg = f"Unable to process request: {state['error']}"
            return {
                "answer": msg,
                "current_step": "general",
                "messages": [HarnessMessage(role="assistant", content=msg).model_dump(mode="json")],
            }

        budget_state = get_budget_state(state, cfg)
        tracker = BudgetTracker(
            ExecutionBudget(
                max_model_calls=budget_state["max_model_calls"],
                max_tool_calls=budget_state["max_tool_calls"],
                max_iterations=cfg.budget.max_iterations,
                max_execution_seconds=cfg.budget.max_execution_seconds,
                max_context_tokens=cfg.budget.max_context_tokens,
                max_tool_output_chars=cfg.budget.max_tool_output_chars,
            ),
            model_calls=budget_state["model_calls"],
            tool_calls=budget_state["tool_calls"],
        )
        runtime = HarnessRuntime(
            model_client=general_client,
            dispatcher=active_dispatcher,
            registry=active_registry,
            event_bus=bus,
            agent_name="general",
        )
        ws_root_str = state.get("workspace_root", "")
        ws_root = Path(ws_root_str) if ws_root_str else None
        raw_history = state.get("messages") or []
        history: list[HarnessMessage] = []
        for raw_msg in raw_history[-20:]:
            try:
                history.append(HarnessMessage.model_validate(raw_msg))
            except Exception:
                continue
        result = runtime.run_step(
            state.get("user_input", ""),
            messages=history,
            paper_excerpts=state.get("paper_excerpts") or (),
            workspace_tree=state.get("workspace_tree") or (),
            policy_context=PolicyContext(workspace_root=ws_root),
            budget_tracker=tracker,
            run_id=state.get("run_id") or None,
        )
        answer = result.final_output or result.error or "No response produced."
        budget_state["model_calls"] = result.model_calls
        budget_state["tool_calls"] = result.tool_calls
        return {
            "answer": answer,
            "error": result.error,
            "budget": budget_state,
            "traces": [t.model_dump(mode="json") for t in result.traces],
            "current_step": "general",
            "messages": [HarnessMessage(role="assistant", content=answer).model_dump(mode="json")],
        }

    graph = StateGraph(AthenaState)
    graph.add_node("supervisor", supervisor)
    graph.add_node("learning", learning_subgraph)
    graph.add_node("coding", coding_subgraph)
    graph.add_node("general", general_node)

    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        route_supervisor_intent,
        {
            "learning": "learning",
            "coding": "coding",
            "general": "general",
        },
    )
    graph.add_edge("learning", END)
    graph.add_edge("coding", END)
    graph.add_edge("general", END)

    return graph.compile(checkpointer=saver)
