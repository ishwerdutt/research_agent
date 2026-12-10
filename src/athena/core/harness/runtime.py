from collections.abc import Sequence
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness.approval import ApprovalRequest
from athena.core.harness.budget import BudgetTracker, ExecutionBudget
from athena.core.harness.context import ContextManager
from athena.core.harness.dispatcher import ToolDispatcher
from athena.core.harness.errors import (
    ApprovalRequiredError,
    BudgetExceededError,
    ModelError,
    PolicyDeniedError,
    ToolError,
)
from athena.core.harness.model_client import ModelClient
from athena.core.harness.policy import PolicyContext
from athena.core.harness.trace import ToolTraceRecord
from athena.core.messages import HarnessMessage, ToolCallRequest
from athena.tools.base import Permission
from athena.tools.registry import ToolRegistry

HarnessRunStatus = Literal["completed", "awaiting_approval", "budget_exceeded", "failed"]

DEFAULT_SYSTEM_PROMPT = (
    "You are Athena, an engineering research-paper and coding assistant. "
    "Use authorized tools when needed and report only verified results. "
    "When asked to build, search, explore, or explain a research paper's knowledge graph, "
    "use the knowledge graph tools (build_paper_knowledge_graph, search_knowledge_graph, "
    "query_knowledge_graph_neighborhood, explain_knowledge_graph_entity, "
    "find_knowledge_graph_path) rather than drawing static Mermaid/SVG diagrams."
)


class HarnessResult(BaseModel):
    """Structured result returned by HarnessRuntime.run_step()."""

    run_id: str
    status: HarnessRunStatus
    final_output: str = ""
    messages: list[HarnessMessage] = Field(default_factory=list)
    traces: list[ToolTraceRecord] = Field(default_factory=list)
    pending_approval: ApprovalRequest | None = None
    error: str | None = None
    iterations: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    total_tokens: int = 0


class HarnessRuntime:
    """Bounded model/tool execution loop emitting GUI-agnostic lifecycle events."""

    def __init__(
        self,
        model_client: ModelClient,
        dispatcher: ToolDispatcher,
        registry: ToolRegistry,
        *,
        context_manager: ContextManager | None = None,
        event_bus: EventBus | None = None,
        budget: ExecutionBudget | None = None,
        agent_name: str = "athena",
    ) -> None:
        self._model_client = model_client
        self._dispatcher = dispatcher
        self._registry = registry
        self._budget = budget or ExecutionBudget()
        self._context_manager = context_manager or ContextManager(
            default_max_context_tokens=self._budget.max_context_tokens
        )
        self._event_bus = event_bus or EventBus()
        self._agent_name = agent_name

    @property
    def event_bus(self) -> EventBus:
        return self._event_bus

    def run_step(
        self,
        task: str,
        *,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        messages: Sequence[HarnessMessage] = (),
        paper_excerpts: Sequence[str] = (),
        workspace_tree: Sequence[str] = (),
        policy_context: PolicyContext | None = None,
        budget_tracker: BudgetTracker | None = None,
        run_id: str | None = None,
        max_turns: int | None = None,
    ) -> HarnessResult:
        """Execute bounded model/tool turns until completion, approval pause, or budget limit."""
        active_run_id = run_id or uuid4().hex
        tracker = budget_tracker or BudgetTracker(self._budget)
        ctx = policy_context or PolicyContext()
        history = list(messages)
        trace_start_idx = len(self._dispatcher.trace_collector.records)
        total_tokens = 0

        openai_tools = self._scoped_openai_tools(ctx)
        self._emit(
            EventType.AGENT_STARTED,
            active_run_id,
            {"task": task, "max_turns": max_turns},
        )

        pending_calls = self._find_pending_tool_calls(history)
        if pending_calls:
            halt = self._execute_tool_calls(
                calls=pending_calls,
                history=history,
                ctx=ctx,
                run_id=active_run_id,
                tracker=tracker,
                trace_start_idx=trace_start_idx,
                total_tokens=total_tokens,
            )
            if halt is not None:
                return halt

        turn = 0
        while max_turns is None or turn < max_turns:
            try:
                tracker.record_iteration()
                tracker.record_model_call()
            except BudgetExceededError as exc:
                return self._halt_budget(
                    run_id=active_run_id,
                    error=str(exc),
                    history=history,
                    tracker=tracker,
                    trace_start_idx=trace_start_idx,
                    total_tokens=total_tokens,
                )

            bundle = self._context_manager.assemble(
                system_prompt=system_prompt,
                task=task,
                messages=history,
                paper_excerpts=paper_excerpts,
                workspace_tree=workspace_tree,
                budget_tracker=tracker,
            )

            try:
                response = self._model_client.generate(
                    bundle.messages,
                    tools=openai_tools or None,
                )
            except ModelError as exc:
                self._emit(
                    EventType.AGENT_FAILED,
                    active_run_id,
                    {"reason": str(exc), "status": "failed"},
                )
                return self._build_result(
                    run_id=active_run_id,
                    status="failed",
                    history=history,
                    tracker=tracker,
                    trace_start_idx=trace_start_idx,
                    total_tokens=total_tokens,
                    error=str(exc),
                )

            total_tokens += response.usage.total_tokens
            history.append(
                HarnessMessage(
                    role="assistant",
                    content=response.content,
                    tool_calls=response.tool_calls,
                )
            )
            turn += 1

            if not response.tool_calls:
                self._emit(
                    EventType.AGENT_COMPLETED,
                    active_run_id,
                    {
                        "output": response.content,
                        "iterations": tracker.iterations,
                        "model_calls": tracker.model_calls,
                        "tool_calls": tracker.tool_calls,
                    },
                )
                return self._build_result(
                    run_id=active_run_id,
                    status="completed",
                    final_output=response.content,
                    history=history,
                    tracker=tracker,
                    trace_start_idx=trace_start_idx,
                    total_tokens=total_tokens,
                )

            halt = self._execute_tool_calls(
                calls=response.tool_calls,
                history=history,
                ctx=ctx,
                run_id=active_run_id,
                tracker=tracker,
                trace_start_idx=trace_start_idx,
                total_tokens=total_tokens,
            )
            if halt is not None:
                return halt

        msg = f"Reached max_turns limit ({max_turns})."
        return self._halt_budget(
            run_id=active_run_id,
            error=msg,
            history=history,
            tracker=tracker,
            trace_start_idx=trace_start_idx,
            total_tokens=total_tokens,
        )

    def _execute_tool_calls(
        self,
        *,
        calls: Sequence[ToolCallRequest],
        history: list[HarnessMessage],
        ctx: PolicyContext,
        run_id: str,
        tracker: BudgetTracker,
        trace_start_idx: int,
        total_tokens: int,
    ) -> HarnessResult | None:
        for call in calls:
            self._emit(
                EventType.TOOL_CALL_REQUESTED,
                run_id,
                {
                    "call_id": call.call_id,
                    "tool_name": call.name,
                    "arguments": call.arguments,
                },
            )
            self._emit(
                EventType.TOOL_EXECUTION_STARTED,
                run_id,
                {"call_id": call.call_id, "tool_name": call.name},
            )
            try:
                result = self._dispatcher.dispatch(
                    call,
                    context=ctx,
                    budget_tracker=tracker,
                )
            except ApprovalRequiredError as exc:
                self._emit(EventType.APPROVAL_REQUIRED, run_id, exc.request)
                return self._build_result(
                    run_id=run_id,
                    status="awaiting_approval",
                    history=history,
                    tracker=tracker,
                    trace_start_idx=trace_start_idx,
                    total_tokens=total_tokens,
                    pending_approval=ApprovalRequest.model_validate(exc.request),
                    error=str(exc),
                )
            except BudgetExceededError as exc:
                return self._halt_budget(
                    run_id=run_id,
                    error=str(exc),
                    history=history,
                    tracker=tracker,
                    trace_start_idx=trace_start_idx,
                    total_tokens=total_tokens,
                )
            except (PolicyDeniedError, ToolError) as exc:
                self._emit(
                    EventType.TOOL_EXECUTION_COMPLETED,
                    run_id,
                    {
                        "call_id": call.call_id,
                        "tool_name": call.name,
                        "success": False,
                        "status": "error",
                        "error": str(exc),
                    },
                )
                history.append(
                    HarnessMessage(
                        role="tool",
                        tool_call_id=call.call_id,
                        name=call.name,
                        content=f"ERROR: {exc}",
                    )
                )
                continue

            self._emit(
                EventType.TOOL_EXECUTION_COMPLETED,
                run_id,
                {
                    "call_id": call.call_id,
                    "tool_name": call.name,
                    "success": result.success,
                    "status": result.status,
                    "truncated": result.truncated,
                    "error": result.error,
                },
            )
            history.append(
                HarnessMessage(
                    role="tool",
                    tool_call_id=call.call_id,
                    name=call.name,
                    content=result.output_text,
                )
            )
        return None

    def _scoped_openai_tools(self, ctx: PolicyContext) -> list[dict[str, Any]]:
        base_allowed = (
            set(ctx.allowed_permissions)
            if ctx.allowed_permissions is not None
            else set(Permission)
        )
        effective = base_allowed - set(ctx.denied_permissions)
        return self._registry.to_openai_tools(allowed_permissions=effective)

    @staticmethod
    def _find_pending_tool_calls(
        history: Sequence[HarnessMessage],
    ) -> list[ToolCallRequest]:
        answered_ids: set[str] = set()
        for msg in reversed(history):
            if msg.role == "tool":
                if msg.tool_call_id:
                    answered_ids.add(msg.tool_call_id)
                continue
            if msg.role == "assistant" and msg.tool_calls:
                return [tc for tc in msg.tool_calls if tc.call_id not in answered_ids]
            break
        return []

    def _halt_budget(
        self,
        *,
        run_id: str,
        error: str,
        history: list[HarnessMessage],
        tracker: BudgetTracker,
        trace_start_idx: int,
        total_tokens: int,
    ) -> HarnessResult:
        self._emit(
            EventType.AGENT_FAILED,
            run_id,
            {"reason": error, "status": "budget_exceeded"},
        )
        return self._build_result(
            run_id=run_id,
            status="budget_exceeded",
            history=history,
            tracker=tracker,
            trace_start_idx=trace_start_idx,
            total_tokens=total_tokens,
            error=error,
        )

    def _build_result(
        self,
        *,
        run_id: str,
        status: HarnessRunStatus,
        history: list[HarnessMessage],
        tracker: BudgetTracker,
        trace_start_idx: int,
        total_tokens: int,
        final_output: str = "",
        pending_approval: ApprovalRequest | None = None,
        error: str | None = None,
    ) -> HarnessResult:
        traces = self._dispatcher.trace_collector.records[trace_start_idx:]
        return HarnessResult(
            run_id=run_id,
            status=status,
            final_output=final_output,
            messages=history,
            traces=traces,
            pending_approval=pending_approval,
            error=error,
            iterations=tracker.iterations,
            model_calls=tracker.model_calls,
            tool_calls=tracker.tool_calls,
            total_tokens=total_tokens,
        )

    def _emit(
        self,
        event_type: EventType,
        run_id: str,
        payload: dict[str, Any],
    ) -> None:
        self._event_bus.publish(
            AthenaEvent(
                event_type=event_type,
                run_id=run_id,
                agent_name=self._agent_name,
                payload=payload,
            )
        )
