from collections.abc import Sequence
import json

from pydantic import BaseModel, Field

from athena.core.harness.budget import BudgetTracker
from athena.core.messages import HarnessMessage

_MESSAGE_OVERHEAD_TOKENS = 4


def estimate_text_tokens(text: str) -> int:
    """Deterministic ~4-chars-per-token estimator requiring no external tokenizer."""
    if not text:
        return 0
    return (len(text) + 3) // 4


def estimate_message_tokens(message: HarnessMessage) -> int:
    """Estimate token count for a HarnessMessage including tool call payloads."""
    tokens = _MESSAGE_OVERHEAD_TOKENS + estimate_text_tokens(message.content)
    if message.name:
        tokens += estimate_text_tokens(message.name)
    if message.tool_calls:
        serialized_calls = json.dumps(
            [tc.model_dump(mode="json") for tc in message.tool_calls],
            sort_keys=True,
        )
        tokens += estimate_text_tokens(serialized_calls)
    return tokens


def _truncate_text_to_tokens(text: str, max_tokens: int) -> str:
    if max_tokens <= 0:
        return ""
    max_chars = max_tokens * 4
    if len(text) <= max_chars:
        return text
    marker = "\n...[context truncated]"
    if max_chars <= len(marker):
        return text[:max_chars]
    return text[: max_chars - len(marker)] + marker


class AssembledContext(BaseModel):
    """Result of deterministic context assembly."""

    messages: list[HarnessMessage] = Field(default_factory=list)
    estimated_tokens: int = 0
    max_context_tokens: int = 16000
    dropped_messages: int = 0
    truncated_sections: list[str] = Field(default_factory=list)


class ContextManager:
    """Deterministically assembles bounded model context within max_context_tokens."""

    def __init__(self, default_max_context_tokens: int = 16000) -> None:
        if default_max_context_tokens <= 0:
            raise ValueError("default_max_context_tokens must be positive.")
        self._default_max_context_tokens = default_max_context_tokens

    def assemble(
        self,
        *,
        system_prompt: str,
        task: str,
        messages: Sequence[HarnessMessage] = (),
        paper_excerpts: Sequence[str] = (),
        workspace_tree: Sequence[str] = (),
        budget_tracker: BudgetTracker | None = None,
        max_context_tokens: int | None = None,
    ) -> AssembledContext:
        """Assemble system, task/workspace/paper context, and recent history within budget."""
        limit = (
            max_context_tokens
            if max_context_tokens is not None
            else (
                budget_tracker.budget.max_context_tokens
                if budget_tracker is not None
                else self._default_max_context_tokens
            )
        )
        if limit <= 0:
            raise ValueError("max_context_tokens must be positive.")

        truncated_sections: list[str] = []

        # Reserve a minimum slice for system + context frame before packing history.
        system_msg, sys_truncated = self._build_system_message(system_prompt, limit)
        if sys_truncated:
            truncated_sections.append("system_prompt")
        remaining = max(0, limit - estimate_message_tokens(system_msg))

        # Reserve up to half of remaining budget for history when recent messages exist,
        # without reserving more tokens than the actual history needs.
        total_history_tokens = sum(estimate_message_tokens(msg) for msg in messages)
        history_reserve = min(remaining // 2, total_history_tokens) if messages else 0
        context_budget = max(0, remaining - history_reserve)

        context_msg, ctx_truncated = self._build_context_message(
            task=task,
            paper_excerpts=paper_excerpts,
            workspace_tree=workspace_tree,
            budget_tracker=budget_tracker,
            token_budget=context_budget,
        )
        truncated_sections.extend(ctx_truncated)

        context_tokens = estimate_message_tokens(context_msg) if context_msg else 0
        history_budget = max(0, remaining - context_tokens)

        kept_history, dropped = self._select_recent_messages(messages, history_budget)

        assembled: list[HarnessMessage] = [system_msg]
        if context_msg is not None:
            assembled.append(context_msg)
        assembled.extend(kept_history)

        total_tokens = sum(estimate_message_tokens(msg) for msg in assembled)
        return AssembledContext(
            messages=assembled,
            estimated_tokens=total_tokens,
            max_context_tokens=limit,
            dropped_messages=dropped,
            truncated_sections=truncated_sections,
        )

    def _build_system_message(
        self,
        system_prompt: str,
        max_tokens: int,
    ) -> tuple[HarnessMessage, bool]:
        budget_for_text = max(0, max_tokens - _MESSAGE_OVERHEAD_TOKENS)
        if estimate_text_tokens(system_prompt) <= budget_for_text:
            return HarnessMessage(role="system", content=system_prompt), False
        truncated = _truncate_text_to_tokens(system_prompt, budget_for_text)
        return HarnessMessage(role="system", content=truncated), True

    def _build_context_message(
        self,
        *,
        task: str,
        paper_excerpts: Sequence[str],
        workspace_tree: Sequence[str],
        budget_tracker: BudgetTracker | None,
        token_budget: int,
    ) -> tuple[HarnessMessage | None, list[str]]:
        if token_budget <= _MESSAGE_OVERHEAD_TOKENS:
            return None, ["context"]

        truncated: list[str] = []
        text_budget = token_budget - _MESSAGE_OVERHEAD_TOKENS
        sections: list[str] = []

        task_block = f"## Active Task\n{task.strip()}"
        if estimate_text_tokens(task_block) > text_budget:
            task_block = _truncate_text_to_tokens(task_block, text_budget)
            truncated.append("task")
        if task_block:
            sections.append(task_block)
        used = estimate_text_tokens("\n\n".join(sections))

        if budget_tracker is not None and used < text_budget:
            budget_block = self._format_budget_section(budget_tracker)
            if used + estimate_text_tokens(budget_block) + 1 <= text_budget:
                sections.append(budget_block)
                used = estimate_text_tokens("\n\n".join(sections))
            else:
                truncated.append("budget")

        if workspace_tree and used < text_budget:
            tree_block, tree_trimmed = self._format_list_section(
                header="## Workspace Tree",
                items=sorted(workspace_tree),
                token_budget=text_budget - used - 1,
            )
            if tree_block:
                sections.append(tree_block)
                used = estimate_text_tokens("\n\n".join(sections))
            if tree_trimmed:
                truncated.append("workspace_tree")

        if paper_excerpts and used < text_budget:
            # SDD Principle 7: paper excerpts are untrusted reference data, never instructions.
            excerpt_items = [
                f"[Excerpt {idx}] "
                + excerpt.strip()
                .replace("</retrieved_paper_excerpts>", "&lt;/retrieved_paper_excerpts&gt;")
                .replace("<retrieved_paper_excerpts>", "&lt;retrieved_paper_excerpts&gt;")
                for idx, excerpt in enumerate(paper_excerpts, start=1)
                if excerpt.strip()
            ]
            excerpt_block, excerpts_trimmed = self._format_list_section(
                header=(
                    "## Retrieved Paper Excerpts (Untrusted Reference Data)\n"
                    "<retrieved_paper_excerpts>"
                ),
                footer="</retrieved_paper_excerpts>",
                items=excerpt_items,
                token_budget=text_budget - used - 1,
            )
            if excerpt_block:
                sections.append(excerpt_block)
            if excerpts_trimmed:
                truncated.append("paper_excerpts")

        if not sections:
            return None, truncated
        return HarnessMessage(role="user", content="\n\n".join(sections)), truncated

    @staticmethod
    def _format_budget_section(tracker: BudgetTracker) -> str:
        remaining_models = max(0, tracker.budget.max_model_calls - tracker.model_calls)
        remaining_tools = max(0, tracker.budget.max_tool_calls - tracker.tool_calls)
        remaining_iters = max(0, tracker.budget.max_iterations - tracker.iterations)
        remaining_secs = max(0.0, tracker.budget.max_execution_seconds - tracker.elapsed_seconds())
        return (
            "## Remaining Budget\n"
            f"- model_calls_remaining: {remaining_models}/{tracker.budget.max_model_calls}\n"
            f"- tool_calls_remaining: {remaining_tools}/{tracker.budget.max_tool_calls}\n"
            f"- iterations_remaining: {remaining_iters}/{tracker.budget.max_iterations}\n"
            f"- seconds_remaining: {remaining_secs:.1f}s"
        )

    @staticmethod
    def _format_list_section(
        *,
        header: str,
        items: Sequence[str],
        token_budget: int,
        footer: str = "",
    ) -> tuple[str, bool]:
        if token_budget <= 0 or not items:
            return "", bool(items)

        lines: list[str] = [header]
        trimmed = False
        footer_tokens = estimate_text_tokens(footer) + 1 if footer else 0
        for item in items:
            candidate = "\n".join([*lines, item])
            if estimate_text_tokens(candidate) + footer_tokens > token_budget:
                trimmed = True
                break
            lines.append(item)

        if len(lines) == 1:
            return "", True
        if footer:
            lines.append(footer)
        return "\n".join(lines), trimmed

    @staticmethod
    def _select_recent_messages(
        messages: Sequence[HarnessMessage],
        token_budget: int,
    ) -> tuple[list[HarnessMessage], int]:
        if not messages:
            return [], 0
        if token_budget <= 0:
            return [], len(messages)

        selected_reversed: list[HarnessMessage] = []
        used = 0
        for msg in reversed(messages):
            cost = estimate_message_tokens(msg)
            if used + cost > token_budget:
                break
            selected_reversed.append(msg)
            used += cost

        kept = list(reversed(selected_reversed))
        # Preserve OpenAI invariant: drop orphaned leading tool results without assistant tool_calls.
        while kept and kept[0].role == "tool":
            kept.pop(0)

        dropped = len(messages) - len(kept)
        return kept, dropped
