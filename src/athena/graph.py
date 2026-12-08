from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from athena.config import AthenaConfig
from athena.llm import LLMClient, OpenAIModelClient
from athena.schemas import (
    AnswerEvaluation,
    ExplanationOutput,
    GeneralResponse,
    IntentClassification,
    LearningPlan,
    LearningSummary,
    QuestionOutput,
)
from athena.state import ResearchState

_SKIP_COMMANDS = {"skip", "next", "move on", "pass"}


def _get_user_input(state: ResearchState) -> str:
    if state.get("user_input"):
        return str(state["user_input"]).strip()
    for msg in reversed(state.get("messages", [])):
        if isinstance(msg, HumanMessage) and isinstance(msg.content, str):
            return msg.content.strip()
    return ""


def _budget_exceeded(state: ResearchState, config: AthenaConfig) -> bool:
    used = state.get("llm_calls", 0)
    limit = state.get("max_llm_calls", config.max_llm_calls)
    return used >= limit


def build_learning_graph(
    llm_client: LLMClient | None = None,
    config: AthenaConfig | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """Build and compile the Athena Phase 1 Core Learning Graph."""
    cfg = config or AthenaConfig()
    client = llm_client or OpenAIModelClient(cfg)
    saver = checkpointer or MemorySaver()

    def classify_intent(state: ResearchState) -> dict[str, Any]:
        user_text = _get_user_input(state)
        if not user_text:
            return {
                "intent": "general",
                "error": "Empty user input.",
                "current_step": "classify_intent",
            }
        if _budget_exceeded(state, cfg):
            return {
                "intent": "general",
                "error": "Execution budget (max_llm_calls) reached.",
                "current_step": "classify_intent",
            }

        classified = client.invoke_structured(
            IntentClassification,
            system_prompt=(
                "Classify the user's request into one intent: "
                "'learn' (wants to understand or study a topic), "
                "'research' (investigate/compare external sources), "
                "'paper_analysis' (analyze an academic paper), "
                "'assessment' (quiz or test knowledge), or 'general'."
            ),
            user_prompt=user_text,
        )
        return {
            "user_input": user_text,
            "intent": classified.intent,
            "topic": classified.topic or user_text,
            "llm_calls": state.get("llm_calls", 0) + 1,
            "max_llm_calls": state.get("max_llm_calls", cfg.max_llm_calls),
            "max_attempts": state.get("max_attempts", cfg.max_attempts_per_concept),
            "current_step": "classify_intent",
        }

    def route_after_intent(state: ResearchState) -> str:
        if state.get("error"):
            return "general_response"
        if state.get("intent") == "learn":
            return "plan_learning"
        return "general_response"

    def plan_learning(state: ResearchState) -> dict[str, Any]:
        if _budget_exceeded(state, cfg):
            return {
                "error": "Execution budget reached before planning.",
                "current_step": "plan_learning",
            }

        topic = state.get("topic") or _get_user_input(state)
        plan = client.invoke_structured(
            LearningPlan,
            system_prompt=(
                f"Create a structured learning plan with at most {cfg.max_concepts_in_plan} "
                "ordered concepts. Include prerequisites and a clear learning objective."
            ),
            user_prompt=f"Learner request: {_get_user_input(state)}\nTopic: {topic}",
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
        return {
            "topic": plan.topic,
            "learning_objective": plan.learning_objective,
            "prerequisites": plan.prerequisites,
            "learning_plan": steps,
            "concept_index": 0,
            "attempt_count": 0,
            "skip_requested": False,
            "current_concept": steps[0]["concept"],
            "llm_calls": state.get("llm_calls", 0) + 1,
            "current_step": "plan_learning",
            "messages": [AIMessage(content=msg)],
        }

    def explain_concept(state: ResearchState) -> dict[str, Any]:
        if _budget_exceeded(state, cfg):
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

        out = client.invoke_structured(
            ExplanationOutput,
            system_prompt=(
                "You are Athena, a rigorous AI tutor. Prioritize conceptual understanding "
                "over surface answers."
            ),
            user_prompt=prompt,
        )
        content = f"### {concept}\n\n{out.explanation}"
        if out.example:
            content += f"\n\n**Example:**\n{out.example}"

        return {
            "current_concept": concept,
            "explanation": content,
            "llm_calls": state.get("llm_calls", 0) + 1,
            "current_step": "explain_concept",
            "messages": [AIMessage(content=content)],
        }

    def generate_question(state: ResearchState) -> dict[str, Any]:
        if _budget_exceeded(state, cfg):
            return {
                "error": "Execution budget reached before questioning.",
                "current_step": "generate_question",
            }

        concept = state.get("current_concept", "")
        q = client.invoke_structured(
            QuestionOutput,
            system_prompt=(
                "Ask one concise comprehension question that checks whether the learner "
                "truly understands the concept (avoid yes/no trivia)."
            ),
            user_prompt=(
                f"Concept: {concept}\n"
                f"Explanation just given:\n{state.get('explanation', '')}"
            ),
        )
        return {
            "question": q.question,
            "llm_calls": state.get("llm_calls", 0) + 1,
            "current_step": "generate_question",
            "messages": [AIMessage(content=f"**Check your understanding:** {q.question}")],
        }

    def wait_for_answer(state: ResearchState) -> dict[str, Any]:
        # Kept in its own node with zero LLM calls so LangGraph interrupt replay
        # never re-invokes the LLM when resumed via Command(resume=...).
        user_answer = interrupt(
            {
                "type": "comprehension_question",
                "concept": state.get("current_concept", ""),
                "question": state.get("question", ""),
                "attempt": state.get("attempt_count", 0) + 1,
            }
        )
        answer_text = str(user_answer).strip()
        return {
            "user_response": answer_text,
            "current_step": "wait_for_answer",
            "messages": [HumanMessage(content=answer_text)],
        }

    def evaluate_answer(state: ResearchState) -> dict[str, Any]:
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
                "messages": [AIMessage(content=feedback)],
            }

        if _budget_exceeded(state, cfg):
            return {
                "skip_requested": True,
                "error": "Execution budget reached during evaluation.",
                "current_step": "evaluate_answer",
            }

        concept = state.get("current_concept", "")
        eval_result = client.invoke_structured(
            AnswerEvaluation,
            system_prompt=(
                "Evaluate the learner's answer strictly for conceptual accuracy. "
                "If inaccurate or incomplete, explain the specific misconception."
            ),
            user_prompt=(
                f"Concept: {concept}\n"
                f"Question: {state.get('question', '')}\n"
                f"Learner answer: {user_answer}"
            ),
        )
        new_attempts = state.get("attempt_count", 0) + 1
        updates: dict[str, Any] = {
            "attempt_count": new_attempts,
            "skip_requested": False,
            "evaluation": eval_result.model_dump(),
            "llm_calls": state.get("llm_calls", 0) + 1,
            "current_step": "evaluate_answer",
            "messages": [AIMessage(content=eval_result.feedback)],
        }
        if not eval_result.understood and eval_result.misconception:
            updates["knowledge_gaps"] = [f"{concept}: {eval_result.misconception}"]
        return updates

    def route_after_evaluation(state: ResearchState) -> str:
        if state.get("error") or _budget_exceeded(state, cfg):
            return "summarize_learning"
        evaluation = state.get("evaluation", {})
        understood = bool(evaluation.get("understood"))
        skipped = bool(state.get("skip_requested"))
        attempts = state.get("attempt_count", 0)
        max_attempts = state.get("max_attempts", cfg.max_attempts_per_concept)

        if understood or skipped or attempts >= max_attempts:
            return "advance_concept"
        return "explain_concept"

    def advance_concept(state: ResearchState) -> dict[str, Any]:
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

    def route_after_advance(state: ResearchState) -> str:
        plan = state.get("learning_plan", [])
        if state.get("concept_index", 0) < len(plan):
            return "explain_concept"
        return "summarize_learning"

    def summarize_learning(state: ResearchState) -> dict[str, Any]:
        plan = state.get("learning_plan", [])
        concepts = [step["concept"] for step in plan]
        gaps = state.get("knowledge_gaps", [])

        if _budget_exceeded(state, cfg) or state.get("error"):
            summary_text = (
                f"Session ended for **{state.get('topic', 'your topic')}**. "
                f"Concepts in plan: {', '.join(concepts) or 'None'}. "
                f"Gaps noted: {', '.join(gaps) or 'None'}."
            )
            return {
                "session_summary": summary_text,
                "answer": summary_text,
                "current_step": "summarize_learning",
                "messages": [AIMessage(content=summary_text)],
            }

        summary = client.invoke_structured(
            LearningSummary,
            system_prompt="Summarize the learning session, mastered concepts, and items to review.",
            user_prompt=(
                f"Topic: {state.get('topic', '')}\n"
                f"Planned concepts: {concepts}\n"
                f"Recorded gaps: {gaps}"
            ),
        )
        mastered = ", ".join(summary.mastered_concepts) or "None"
        review = ", ".join(summary.review_concepts) or "None"
        summary_text = (
            f"**Session Summary — {state.get('topic', '')}**\n\n"
            f"{summary.summary}\n\n"
            f"- Mastered: {mastered}\n"
            f"- Review later: {review}"
        )
        return {
            "session_summary": summary_text,
            "answer": summary_text,
            "llm_calls": state.get("llm_calls", 0) + 1,
            "current_step": "summarize_learning",
            "messages": [AIMessage(content=summary_text)],
        }

    def general_response(state: ResearchState) -> dict[str, Any]:
        if state.get("error"):
            msg = f"Unable to process request: {state['error']}"
            return {
                "answer": msg,
                "current_step": "general_response",
                "messages": [AIMessage(content=msg)],
            }

        if _budget_exceeded(state, cfg):
            msg = "Execution budget reached. Please start a new session."
            return {
                "answer": msg,
                "current_step": "general_response",
                "messages": [AIMessage(content=msg)],
            }

        intent = state.get("intent", "general")
        reply = client.invoke_structured(
            GeneralResponse,
            system_prompt=(
                "You are Athena. Respond helpfully and concisely. If the user asked for "
                "web research or PDF paper analysis, explain clearly that Phase 1 currently "
                "focuses on interactive learning and tutoring, while answering what you can."
            ),
            user_prompt=f"Detected intent: {intent}\nUser input: {_get_user_input(state)}",
        )
        return {
            "answer": reply.answer,
            "llm_calls": state.get("llm_calls", 0) + 1,
            "current_step": "general_response",
            "messages": [AIMessage(content=reply.answer)],
        }

    graph = StateGraph(ResearchState)
    graph.add_node("classify_intent", classify_intent)
    graph.add_node("plan_learning", plan_learning)
    graph.add_node("explain_concept", explain_concept)
    graph.add_node("generate_question", generate_question)
    graph.add_node("wait_for_answer", wait_for_answer)
    graph.add_node("evaluate_answer", evaluate_answer)
    graph.add_node("advance_concept", advance_concept)
    graph.add_node("summarize_learning", summarize_learning)
    graph.add_node("general_response", general_response)

    graph.add_edge(START, "classify_intent")
    graph.add_conditional_edges(
        "classify_intent",
        route_after_intent,
        {
            "plan_learning": "plan_learning",
            "general_response": "general_response",
        },
    )
    graph.add_edge("plan_learning", "explain_concept")
    graph.add_edge("explain_concept", "generate_question")
    graph.add_edge("generate_question", "wait_for_answer")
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
    graph.add_edge("general_response", END)

    return graph.compile(checkpointer=saver)


learning_graph = build_learning_graph()
