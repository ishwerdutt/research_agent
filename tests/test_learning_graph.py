import os
from pathlib import Path
import sys
import unittest
from typing import TypeVar

# Disable LangSmith background network flush during offline unit tests
os.environ["LANGSMITH_TRACING"] = "false"

from langgraph.types import Command
from pydantic import BaseModel

_ATHENA_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_ATHENA_SRC) not in sys.path:
    sys.path.insert(0, str(_ATHENA_SRC))

from athena.config import AthenaConfig  # noqa: E402
from athena.graph import build_learning_graph  # noqa: E402
from athena.schemas import (  # noqa: E402
    AnswerEvaluation,
    ExplanationOutput,
    GeneralResponse,
    IntentClassification,
    LearningPlan,
    LearningPlanStep,
    LearningSummary,
    QuestionOutput,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class FakeLLMClient:
    """Deterministic fake LLM client returning scripted Pydantic responses."""

    def __init__(self, responses: list[BaseModel]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def invoke_structured(
        self,
        schema: type[SchemaT],
        system_prompt: str,
        user_prompt: str,
    ) -> SchemaT:
        self.calls.append((schema.__name__, user_prompt))
        if not self._responses:
            raise AssertionError(f"Unexpected LLM call for {schema.__name__}: {user_prompt}")
        item = self._responses.pop(0)
        if not isinstance(item, schema):
            raise AssertionError(f"Expected {schema.__name__}, got {type(item).__name__}")
        return item


class CoreLearningGraphTests(unittest.TestCase):
    def test_general_intent_routes_directly_to_general_response(self) -> None:
        fake = FakeLLMClient(
            [
                IntentClassification(intent="general", topic="greeting"),
                GeneralResponse(answer="Hello! Ask me any topic you want to learn."),
            ]
        )
        graph = build_learning_graph(llm_client=fake)
        result = graph.invoke(
            {"user_input": "Hello there"},
            config={"configurable": {"thread_id": "t-general"}},
        )

        self.assertEqual(result["intent"], "general")
        self.assertEqual(result["answer"], "Hello! Ask me any topic you want to learn.")
        self.assertNotIn("__interrupt__", result)
        self.assertEqual(result["llm_calls"], 2)

    def test_learning_cycle_revisits_misconception_and_advances_when_understood(self) -> None:
        fake = FakeLLMClient(
            [
                IntentClassification(intent="learn", topic="Self-Attention"),
                LearningPlan(
                    topic="Self-Attention",
                    learning_objective="Understand Q, K, V and scaled dot-product attention.",
                    prerequisites=["Dot product", "Softmax"],
                    steps=[
                        LearningPlanStep(concept="Query-Key-Value", objective="Role of Q, K, V"),
                        LearningPlanStep(concept="Scaling Factor", objective="Why divide by sqrt(d_k)"),
                    ],
                ),
                # Concept 1, attempt 1
                ExplanationOutput(explanation="Q searches, K matches, V holds content.", example="x @ W_q"),
                QuestionOutput(question="What is the role of Keys?"),
                AnswerEvaluation(
                    understood=False,
                    misconception="Confused Keys with Values.",
                    feedback="Not quite — Keys are used for matching, not the retrieved payload.",
                ),
                # Concept 1, attempt 2 (adaptive re-explanation)
                ExplanationOutput(
                    explanation="Think of Keys as index labels and Values as page contents.",
                    example="score = Q @ K.T",
                ),
                QuestionOutput(question="Which vector determines similarity scores with Queries?"),
                AnswerEvaluation(
                    understood=True,
                    misconception="",
                    feedback="Exactly right!",
                ),
                # Concept 2, attempt 1
                ExplanationOutput(explanation="Dividing by sqrt(d_k) keeps softmax gradients healthy."),
                QuestionOutput(question="Why scale by sqrt(d_k)?"),
                AnswerEvaluation(
                    understood=True,
                    misconception="",
                    feedback="Spot on.",
                ),
                LearningSummary(
                    summary="Covered QKV roles and scaling.",
                    mastered_concepts=["Query-Key-Value", "Scaling Factor"],
                    review_concepts=[],
                ),
            ]
        )
        graph = build_learning_graph(llm_client=fake)
        cfg = {"configurable": {"thread_id": "t-learn-cycle"}}

        # 1. Start learning -> pauses on first question
        res = graph.invoke({"user_input": "Teach me self-attention"}, config=cfg)
        self.assertEqual(res["current_concept"], "Query-Key-Value")
        self.assertEqual(res["prerequisites"], ["Dot product", "Softmax"])
        self.assertIn("__interrupt__", res)

        # 2. Incorrect answer -> loops back to explain_concept with misconception
        res = graph.invoke(Command(resume="Keys hold the final output values."), config=cfg)
        self.assertIn("__interrupt__", res)
        self.assertEqual(res["current_concept"], "Query-Key-Value")
        self.assertEqual(res["attempt_count"], 1)
        self.assertEqual(res["knowledge_gaps"], ["Query-Key-Value: Confused Keys with Values."])
        # Verify adaptive re-explanation prompt included the recorded misconception
        reexplain_calls = [p for name, p in fake.calls if name == "ExplanationOutput"]
        self.assertIn("Confused Keys with Values.", reexplain_calls[1])

        # 3. Correct answer -> advances to Concept 2
        res = graph.invoke(Command(resume="Keys are matched against Queries."), config=cfg)
        self.assertIn("__interrupt__", res)
        self.assertEqual(res["current_concept"], "Scaling Factor")
        self.assertEqual(res["concept_index"], 1)
        self.assertEqual(res["attempt_count"], 0)

        # 4. Correct answer for Concept 2 -> summarizes and finishes
        res = graph.invoke(Command(resume="It prevents large dot products from saturating softmax."), config=cfg)
        self.assertNotIn("__interrupt__", res)
        self.assertIn("Session Summary", res["session_summary"])

    def test_max_attempts_and_skip_prevent_infinite_loops(self) -> None:
        fake = FakeLLMClient(
            [
                IntentClassification(intent="learn", topic="Backprop"),
                LearningPlan(
                    topic="Backprop",
                    learning_objective="Understand chain rule in neural nets.",
                    prerequisites=["Derivatives"],
                    steps=[
                        LearningPlanStep(concept="Chain Rule", objective="Compose local gradients"),
                        LearningPlanStep(concept="Vanishing Gradients", objective="Why deep nets stall"),
                    ],
                ),
                # Concept 1, fail twice (max_attempts=2) -> should auto-advance
                ExplanationOutput(explanation="Chain rule multiplies derivatives."),
                QuestionOutput(question="How do local gradients combine?"),
                AnswerEvaluation(understood=False, misconception="Added instead of multiplied.", feedback="Try again."),
                ExplanationOutput(explanation="Multiply local Jacobians."),
                QuestionOutput(question="Combine df/dg and dg/dx."),
                AnswerEvaluation(understood=False, misconception="Still adding.", feedback="Moving on for now."),
                # Concept 2, user sends "skip" -> no AnswerEvaluation LLM call
                ExplanationOutput(explanation="Small derivatives multiply toward zero."),
                QuestionOutput(question="What happens to repeated sigmoid derivatives?"),
                LearningSummary(
                    summary="Reviewed backprop basics.",
                    mastered_concepts=[],
                    review_concepts=["Chain Rule", "Vanishing Gradients"],
                ),
            ]
        )
        cfg_model = AthenaConfig(max_attempts_per_concept=2)
        graph = build_learning_graph(llm_client=fake, config=cfg_model)
        run_cfg = {"configurable": {"thread_id": "t-escape"}}

        res = graph.invoke({"user_input": "Explain backprop"}, config=run_cfg)
        res = graph.invoke(Command(resume="Add them"), config=run_cfg)
        self.assertEqual(res["attempt_count"], 1)
        res = graph.invoke(Command(resume="Still add them"), config=run_cfg)
        # Should have auto-advanced to Concept 2 despite failing
        self.assertEqual(res["concept_index"], 1)
        self.assertEqual(res["current_concept"], "Vanishing Gradients")
        self.assertEqual(len(res["knowledge_gaps"]), 2)

        # Skip Concept 2 without extra LLM evaluation call
        res = graph.invoke(Command(resume="skip"), config=run_cfg)
        self.assertNotIn("__interrupt__", res)
        self.assertIn("Session Summary", res["session_summary"])

    def test_execution_budget_stops_graph_gracefully(self) -> None:
        fake = FakeLLMClient(
            [
                IntentClassification(intent="learn", topic="Transformers"),
                LearningPlan(
                    topic="Transformers",
                    learning_objective="Learn transformers.",
                    prerequisites=[],
                    steps=[LearningPlanStep(concept="Attention", objective="Attention basics")],
                ),
            ]
        )
        # Budget of 2 allows classify_intent (1) + plan_learning (2), then triggers fallback
        cfg_model = AthenaConfig(max_llm_calls=2)
        graph = build_learning_graph(llm_client=fake, config=cfg_model)
        res = graph.invoke(
            {"user_input": "Teach me transformers"},
            config={"configurable": {"thread_id": "t-budget"}},
        )
        self.assertIn("Execution budget reached", res.get("error", ""))


if __name__ == "__main__":
    unittest.main()
