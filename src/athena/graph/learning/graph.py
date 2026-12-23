from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from athena.config import AthenaConfig
from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness.model_client import ModelClient
from athena.core.messages import HarnessMessage
from athena.core.state import AthenaState
from athena.graph.routing import (
    get_budget_state,
    increment_model_budget,
    is_model_budget_exhausted,
)
from athena.schemas import (
    AnswerEvaluation,
    ExplanationOutput,
    LearningPlan,
    LearningSummary,
    QuestionOutput,
)

_SKIP_COMMANDS = {"skip", "next", "move on", "pass"}


def _msg(role: str, content: str) -> dict[str, Any]:
    return HarnessMessage(role=role, content=content).model_dump(mode="json")  # type: ignore[arg-type]


def build_learning_subgraph(
    model_client: ModelClient,
    *,
    config: AthenaConfig | None = None,
    event_bus: EventBus | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """Build the v2.0 learning subgraph backed by ModelClient, AthenaState, and interrupt()."""
    cfg = config or AthenaConfig()

    def _emit(event_type: EventType, state: AthenaState, payload: dict[str, Any]) -> None:
        if event_bus is not None:
            event_bus.publish(
                AthenaEvent(
                    event_type=event_type,
                    run_id=state.get("run_id", ""),
                    agent_name="learning",
                    payload=payload,
                )
            )

    def plan_learning(state: AthenaState) -> dict[str, Any]:
        _emit(EventType.AGENT_STARTED, state, {"topic": state.get("topic") or state.get("user_input", "")})
        if is_model_budget_exhausted(state, cfg):
            return {
                "error": "Execution budget reached before planning.",
                "current_step": "plan_learning",
                "budget": get_budget_state(state, cfg),
            }

        user_text = state.get("user_input", "").strip()
        topic = state.get("topic") or user_text
        plan = model_client.generate_structured(
            [
                HarnessMessage(
                    role="system",
                    content=(
                        f"Create a structured learning plan with at most {cfg.max_concepts_in_plan} "
                        "ordered concepts. Include prerequisites and a clear learning objective."
                    ),
                ),
                HarnessMessage(
                    role="user",
                    content=f"Learner request: {user_text}\nTopic: {topic}",
                ),
            ],
            LearningPlan,
        )
        steps = [s.model_dump() for s in plan.steps[: cfg.max_concepts_in_plan]]
        prereq_text = ", ".join(plan.prerequisites) if plan.prerequisites else "None"
        plan_lines = "\n".join(
            f"{idx + 1}. {step['concept']} — {step['objective']}"
            for idx, step in enumerate(steps)
        )
        msg = (
            f"**Learning Plan: {plan.topic}**\n"
            f"Objective: {plan.learning_objective}\n"
            f"Prerequisites: {prereq_text}\n\n"
            f"{plan_lines}"
        )
        if not steps:
            return {
                "topic": plan.topic,
                "learning_objective": plan.learning_objective,
                "prerequisites": plan.prerequisites,
                "learning_plan": [],
                "error": "Learning plan generated zero concepts.",
                "budget": increment_model_budget(state, cfg),
                "current_step": "plan_learning",
            }
        return {
            "topic": plan.topic,
            "learning_objective": plan.learning_objective,
            "prerequisites": plan.prerequisites,
            "learning_plan": steps,
            "concept_index": 0,
            "attempt_count": 0,
            "max_attempts": state.get("max_attempts", cfg.max_attempts_per_concept),
            "skip_requested": False,
            "current_concept": steps[0]["concept"],
            "budget": increment_model_budget(state, cfg),
            "current_step": "plan_learning",
            "messages": [_msg("assistant", msg)],
        }

    def route_after_plan(state: AthenaState) -> str:
        if state.get("error") or not state.get("learning_plan"):
            return "summarize_learning"
        return "explain_concept"

    def explain_concept(state: AthenaState) -> dict[str, Any]:
        if is_model_budget_exhausted(state, cfg):
            return {
                "error": "Execution budget reached during explanation.",
                "current_step": "explain_concept",
            }

        plan = state.get("learning_plan", [])
        idx = state.get("concept_index", 0)
        step = plan[idx]
        concept = step["concept"]
        objective = step["objective"]
        attempt = state.get("attempt_count", 0)
        gaps = state.get("knowledge_gaps", [])

        if attempt > 0 and gaps:
            prompt = (
                f"Re-explain '{concept}' (objective: {objective}) using a different intuition "
                f"and simpler example. Specifically address this misconception: {gaps[-1]}"
            )
        else:
            prompt = (
                f"Teach the concept '{concept}' (objective: {objective}) "
                f"as part of studying '{state.get('topic', '')}'. "
                "Give clear intuition plus a concrete example."
            )

        out = model_client.generate_structured(
            [
                HarnessMessage(
                    role="system",
                    content=(
                        "You are Athena, a rigorous AI tutor. Prioritize conceptual "
                        "understanding over surface answers."
                    ),
                ),
                HarnessMessage(role="user", content=prompt),
            ],
            ExplanationOutput,
        )
        content = f"### {concept}\n\n{out.explanation}"
        if out.example:
            content += f"\n\n**Example:**\n{out.example}"

        return {
            "current_concept": concept,
            "explanation": content,
            "budget": increment_model_budget(state, cfg),
            "current_step": "explain_concept",
            "messages": [_msg("assistant", content)],
        }

    def route_after_explain(state: AthenaState) -> str:
        if state.get("error"):
            return "summarize_learning"
        return "generate_question"

    def generate_question(state: AthenaState) -> dict[str, Any]:
        if is_model_budget_exhausted(state, cfg):
            return {
                "error": "Execution budget reached before questioning.",
                "current_step": "generate_question",
            }

        concept = state.get("current_concept", "")
        q = model_client.generate_structured(
            [
                HarnessMessage(
                    role="system",
                    content=(
                        "Ask one concise comprehension question that checks whether the learner "
                        "truly understands the concept (avoid yes/no trivia)."
                    ),
                ),
                HarnessMessage(
                    role="user",
                    content=(
                        f"Concept: {concept}\n"
                        f"Explanation just given:\n{state.get('explanation', '')}"
                    ),
                ),
            ],
            QuestionOutput,
        )
        return {
            "question": q.question,
            "budget": increment_model_budget(state, cfg),
            "current_step": "generate_question",
            "messages": [_msg("assistant", f"**Check your understanding:** {q.question}")],
        }

    def route_after_question(state: AthenaState) -> str:
        if state.get("error"):
            return "summarize_learning"
        return "wait_for_answer"

    def wait_for_answer(state: AthenaState) -> dict[str, Any]:
        # Zero model calls here so LangGraph interrupt replay never repeats LLM calls.
        user_answer = interrupt(
            {
                "type": "comprehension_question",
                "concept": state.get("current_concept", ""),
                "question": state.get("question", ""),
                "attempt": state.get("attempt_count", 0) + 1,
            }
        )
        if isinstance(user_answer, dict):
            answer_text = str(user_answer.get("answer", "")).strip()
        else:
            answer_text = str(user_answer).strip()
        return {
            "user_response": answer_text,
            "current_step": "wait_for_answer",
            "messages": [_msg("user", answer_text)],
        }

    def evaluate_answer(state: AthenaState) -> dict[str, Any]:
        user_answer = state.get("user_response", "").strip()
        if user_answer.lower() in _SKIP_COMMANDS:
            feedback = f"Skipping '{state.get('current_concept', '')}' for now and moving on."
            return {
                "skip_requested": True,
                "evaluation": {
                    "understood": False,
                    "skipped": True,
                    "misconception": "",
                    "feedback": feedback,
                },
                "current_step": "evaluate_answer",
                "messages": [_msg("assistant", feedback)],
            }

        if is_model_budget_exhausted(state, cfg):
            return {
                "skip_requested": True,
                "error": "Execution budget reached during evaluation.",
                "current_step": "evaluate_answer",
            }

        concept = state.get("current_concept", "")
        eval_result = model_client.generate_structured(
            [
                HarnessMessage(
                    role="system",
                    content=(
                        "Evaluate the learner's answer strictly for conceptual accuracy. "
                        "If inaccurate or incomplete, explain the specific misconception."
                    ),
                ),
                HarnessMessage(
                    role="user",
                    content=(
                        f"Concept: {concept}\n"
                        f"Question: {state.get('question', '')}\n"
                        f"Learner answer: {user_answer}"
                    ),
                ),
            ],
            AnswerEvaluation,
        )
        new_attempts = state.get("attempt_count", 0) + 1
        updates: dict[str, Any] = {
            "attempt_count": new_attempts,
            "skip_requested": False,
            "evaluation": eval_result.model_dump(),
            "budget": increment_model_budget(state, cfg),
            "current_step": "evaluate_answer",
            "messages": [_msg("assistant", eval_result.feedback)],
        }
        if not eval_result.understood and eval_result.misconception:
            updates["knowledge_gaps"] = [f"{concept}: {eval_result.misconception}"]
        return updates

    def route_after_evaluation(state: AthenaState) -> str:
        if state.get("error") or is_model_budget_exhausted(state, cfg):
            return "summarize_learning"
        evaluation = state.get("evaluation", {})
        understood = bool(evaluation.get("understood"))
        skipped = bool(state.get("skip_requested"))
        attempts = state.get("attempt_count", 0)
        max_attempts = state.get("max_attempts", cfg.max_attempts_per_concept)
        if understood or skipped or attempts >= max_attempts:
            return "advance_concept"
        return "explain_concept"

    def advance_concept(state: AthenaState) -> dict[str, Any]:
        plan = state.get("learning_plan", [])
        next_idx = state.get("concept_index", 0) + 1
        next_concept = plan[next_idx]["concept"] if next_idx < len(plan) else ""
        return {
            "concept_index": next_idx,
            "attempt_count": 0,
            "skip_requested": False,
            "current_concept": next_concept,
            "current_step": "advance_concept",
        }

    def route_after_advance(state: AthenaState) -> str:
        plan = state.get("learning_plan", [])
        if state.get("concept_index", 0) < len(plan):
            return "explain_concept"
        return "summarize_learning"

    def summarize_learning(state: AthenaState) -> dict[str, Any]:
        plan = state.get("learning_plan", [])
        concepts = [step["concept"] for step in plan]
        gaps = state.get("knowledge_gaps", [])

        if is_model_budget_exhausted(state, cfg) or state.get("error"):
            summary_text = (
                f"Session ended for **{state.get('topic', 'your topic')}**. "
                f"Concepts in plan: {', '.join(concepts) or 'None'}. "
                f"Gaps noted: {', '.join(gaps) or 'None'}."
            )
            _emit(
                EventType.AGENT_FAILED,
                state,
                {"reason": state.get("error") or "Execution budget reached."},
            )
            return {
                "session_summary": summary_text,
                "answer": summary_text,
                "current_step": "summarize_learning",
                "messages": [_msg("assistant", summary_text)],
            }

        summary = model_client.generate_structured(
            [
                HarnessMessage(
                    role="system",
                    content="Summarize the learning session, mastered concepts, and items to review.",
                ),
                HarnessMessage(
                    role="user",
                    content=(
                        f"Topic: {state.get('topic', '')}\n"
                        f"Planned concepts: {concepts}\n"
                        f"Recorded gaps: {gaps}"
                    ),
                ),
            ],
            LearningSummary,
        )
        mastered = ", ".join(summary.mastered_concepts) or "None"
        review = ", ".join(summary.review_concepts) or "None"
        summary_text = (
            f"**Session Summary — {state.get('topic', '')}**\n\n"
            f"{summary.summary}\n\n"
            f"- Mastered: {mastered}\n"
            f"- Review later: {review}"
        )
        _emit(EventType.AGENT_COMPLETED, state, {"summary": summary_text})
        return {
            "session_summary": summary_text,
            "answer": summary_text,
            "budget": increment_model_budget(state, cfg),
            "current_step": "summarize_learning",
            "messages": [_msg("assistant", summary_text)],
        }

    graph = StateGraph(AthenaState)
    graph.add_node("plan_learning", plan_learning)
    graph.add_node("explain_concept", explain_concept)
    graph.add_node("generate_question", generate_question)
    graph.add_node("wait_for_answer", wait_for_answer)
    graph.add_node("evaluate_answer", evaluate_answer)
    graph.add_node("advance_concept", advance_concept)
    graph.add_node("summarize_learning", summarize_learning)

    graph.add_edge(START, "plan_learning")
    graph.add_conditional_edges(
        "plan_learning",
        route_after_plan,
        {
            "explain_concept": "explain_concept",
            "summarize_learning": "summarize_learning",
        },
    )
    graph.add_conditional_edges(
        "explain_concept",
        route_after_explain,
        {
            "generate_question": "generate_question",
            "summarize_learning": "summarize_learning",
        },
    )
    graph.add_conditional_edges(
        "generate_question",
        route_after_question,
        {
            "wait_for_answer": "wait_for_answer",
            "summarize_learning": "summarize_learning",
        },
    )
    graph.add_edge("wait_for_answer", "evaluate_answer")
    graph.add_conditional_edges(
        "evaluate_answer",
        route_after_evaluation,
        {
            "advance_concept": "advance_concept",
            "explain_concept": "explain_concept",
            "summarize_learning": "summarize_learning",
        },
    )
    graph.add_conditional_edges(
        "advance_concept",
        route_after_advance,
        {
            "explain_concept": "explain_concept",
            "summarize_learning": "summarize_learning",
        },
    )
    graph.add_edge("summarize_learning", END)

    return graph.compile(checkpointer=checkpointer)
