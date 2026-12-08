import time
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from athena.core.harness.approval import (
    ApprovalRequest,
    ApprovalResolution,
    ApprovalResolver,
)
from athena.core.harness.budget import BudgetTracker
from athena.core.harness.errors import (
    ApprovalRequiredError,
    AthenaError,
    BudgetExceededError,
    PolicyDeniedError,
    ToolError,
)
from athena.core.harness.policy import PolicyContext, PolicyEngine
from athena.core.harness.trace import ToolTraceRecord, ToolTraceStatus, TraceCollector
from athena.core.messages import ToolCallRequest
from athena.tools.base import Permission, ToolDefinition
from athena.tools.registry import ToolRegistry


class DispatchResult(BaseModel):
    """Normalized outcome returned by ToolDispatcher.dispatch()."""

    call_id: str
    tool_name: str
    status: Literal["succeeded", "rejected"]
    success: bool
    output: Any = None
    output_text: str = ""
    truncated: bool = False
    error: str | None = None
    trace: ToolTraceRecord = Field(...)


class ToolDispatcher:
    """Policy-gated tool dispatch pipeline with validation, approval, budget, and tracing."""

    def __init__(
        self,
        registry: ToolRegistry,
        policy: PolicyEngine | None = None,
        budget_tracker: BudgetTracker | None = None,
        approval_resolver: ApprovalResolver | None = None,
        trace_collector: TraceCollector | None = None,
    ) -> None:
        self._registry = registry
        self._policy = policy or PolicyEngine()
        self._budget = budget_tracker
        self._approval_resolver = approval_resolver
        self._trace = trace_collector or TraceCollector()

    @property
    def trace_collector(self) -> TraceCollector:
        return self._trace

    def dispatch(
        self,
        call: ToolCallRequest,
        context: PolicyContext | None = None,
        *,
        budget_tracker: BudgetTracker | None = None,
    ) -> DispatchResult:
        """Execute a single ToolCallRequest through the full policy and validation pipeline."""
        started = time.monotonic()
        ctx = context or PolicyContext()
        active_budget = budget_tracker or self._budget

        try:
            tool_def = self._registry.get(call.name)
        except ToolError as exc:
            self._record(
                call=call,
                status="error",
                started=started,
                error=str(exc),
            )
            raise

        try:
            validated_input = tool_def.input_schema.model_validate(call.arguments)
        except ValidationError as exc:
            msg = f"Invalid arguments for tool '{call.name}': {exc}"
            self._record(
                call=call,
                status="error",
                started=started,
                permission=tool_def.permission,
                error=msg,
            )
            raise ToolError(msg) from exc

        serialized_args = validated_input.model_dump(mode="json")

        try:
            decision = self._policy.authorize(tool_def, validated_input, ctx)
        except PolicyDeniedError as exc:
            self._record(
                call=call,
                status="denied",
                started=started,
                permission=tool_def.permission,
                arguments=serialized_args,
                error=str(exc),
            )
            raise

        if decision.requires_approval:
            resolution = self._resolve_approval(
                call=call,
                tool_def=tool_def,
                serialized_args=serialized_args,
                reason=decision.reason,
                context=ctx,
            )
            if resolution is None:
                req = ApprovalRequest(
                    request_id=call.call_id,
                    tool_name=tool_def.name,
                    permission=tool_def.permission,
                    arguments=serialized_args,
                    reason=decision.reason,
                )
                msg = f"Tool '{tool_def.name}' requires explicit approval."
                self._record(
                    call=call,
                    status="approval_required",
                    started=started,
                    permission=tool_def.permission,
                    arguments=serialized_args,
                    requires_approval=True,
                    error=msg,
                )
                raise ApprovalRequiredError(msg, request=req.model_dump(mode="json"))

            if not resolution.approved:
                reason = resolution.reason or "Rejected by user."
                output_text = f"Tool '{tool_def.name}' rejected: {reason}"
                trace = self._record(
                    call=call,
                    status="rejected",
                    started=started,
                    permission=tool_def.permission,
                    arguments=serialized_args,
                    requires_approval=True,
                    output_preview=output_text,
                    error=reason,
                )
                return DispatchResult(
                    call_id=call.call_id,
                    tool_name=tool_def.name,
                    status="rejected",
                    success=False,
                    output_text=output_text,
                    error=reason,
                    trace=trace,
                )

        if active_budget is not None:
            try:
                active_budget.record_tool_call()
            except BudgetExceededError as exc:
                self._record(
                    call=call,
                    status="budget_exceeded",
                    started=started,
                    permission=tool_def.permission,
                    arguments=serialized_args,
                    requires_approval=decision.requires_approval,
                    error=str(exc),
                )
                raise

        try:
            raw_output = tool_def.handler(validated_input)
        except AthenaError as exc:
            self._record(
                call=call,
                status="error",
                started=started,
                permission=tool_def.permission,
                arguments=serialized_args,
                requires_approval=decision.requires_approval,
                error=str(exc),
            )
            raise
        except Exception as exc:
            msg = f"Tool '{tool_def.name}' execution failed: {exc}"
            self._record(
                call=call,
                status="error",
                started=started,
                permission=tool_def.permission,
                arguments=serialized_args,
                requires_approval=decision.requires_approval,
                error=msg,
            )
            raise ToolError(msg) from exc

        validated_output = self._validate_output(
            tool_def=tool_def,
            raw_output=raw_output,
            call=call,
            serialized_args=serialized_args,
            requires_approval=decision.requires_approval,
            started=started,
        )

        output_text = validated_output.model_dump_json()
        truncated_text = (
            active_budget.truncate_tool_output(output_text)
            if active_budget is not None
            else output_text
        )
        was_truncated = truncated_text != output_text

        trace = self._record(
            call=call,
            status="succeeded",
            started=started,
            permission=tool_def.permission,
            arguments=serialized_args,
            output_preview=truncated_text,
            truncated=was_truncated,
            requires_approval=decision.requires_approval,
        )
        return DispatchResult(
            call_id=call.call_id,
            tool_name=tool_def.name,
            status="succeeded",
            success=True,
            output=validated_output,
            output_text=truncated_text,
            truncated=was_truncated,
            trace=trace,
        )

    def _resolve_approval(
        self,
        *,
        call: ToolCallRequest,
        tool_def: ToolDefinition,
        serialized_args: dict[str, Any],
        reason: str,
        context: PolicyContext,
    ) -> ApprovalResolution | None:
        if call.call_id in context.approved_call_ids:
            return ApprovalResolution(approved=True, decided_by="context")
        if call.call_id in context.rejected_call_ids:
            return ApprovalResolution(
                approved=False,
                reason="Rejected via PolicyContext.",
                decided_by="context",
            )
        if self._approval_resolver is None:
            return None
        req = ApprovalRequest(
            request_id=call.call_id,
            tool_name=tool_def.name,
            permission=tool_def.permission,
            arguments=serialized_args,
            reason=reason,
        )
        return self._approval_resolver.resolve(req)

    def _validate_output(
        self,
        *,
        tool_def: ToolDefinition,
        raw_output: Any,
        call: ToolCallRequest,
        serialized_args: dict[str, Any],
        requires_approval: bool,
        started: float,
    ) -> BaseModel:
        if isinstance(raw_output, tool_def.output_schema):
            return raw_output
        try:
            return tool_def.output_schema.model_validate(raw_output)
        except ValidationError as exc:
            msg = f"Tool '{tool_def.name}' returned invalid output: {exc}"
            self._record(
                call=call,
                status="error",
                started=started,
                permission=tool_def.permission,
                arguments=serialized_args,
                requires_approval=requires_approval,
                error=msg,
            )
            raise ToolError(msg) from exc

    def _record(
        self,
        *,
        call: ToolCallRequest,
        status: ToolTraceStatus,
        started: float,
        permission: Permission | None = None,
        arguments: dict[str, Any] | None = None,
        output_preview: str = "",
        truncated: bool = False,
        error: str | None = None,
        requires_approval: bool = False,
    ) -> ToolTraceRecord:
        duration_ms = round((time.monotonic() - started) * 1000.0, 3)
        entry = ToolTraceRecord(
            call_id=call.call_id,
            tool_name=call.name,
            permission=permission,
            status=status,
            arguments=arguments if arguments is not None else dict(call.arguments),
            output_preview=output_preview,
            truncated=truncated,
            error=error,
            requires_approval=requires_approval,
            duration_ms=duration_ms,
        )
        return self._trace.record(entry)
