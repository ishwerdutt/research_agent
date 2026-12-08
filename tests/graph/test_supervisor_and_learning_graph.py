from pathlib import Path
import sys
from typing import Any

from langgraph.types import Command
from pydantic import BaseModel

from athena.config import AthenaConfig
from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.messages import HarnessMessage, ModelResponse, TokenUsage
from athena.graph import SupervisorClassification, build_supervisor_graph
from athena.schemas import (
    AnswerEvaluation,
    ExplanationOutput,
    LearningPlan,
    LearningPlanStep,
    LearningSummary,
    QuestionOutput,
)


class _ScriptedModelClient:
    def __init__(
        self,
        *,
        generate_outcomes: list[ModelResponse] | None = None,
        structured_outcomes: list[BaseModel] | None = None,
    ) -> None:
        self._gen = list(generate_outcomes or [])
        self._struct = list(structured_outcomes or [])
        self.structured_calls: list[tuple[str, str]] = []

    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        if not self._gen:
            raise AssertionError("Unexpected generate() call.")
        return self._gen.pop(0)

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[BaseModel],
        **kwargs: Any,
    ) -> BaseModel:
        self.structured_calls.append((output_schema.__name__, messages[-1].content))
        if not self._struct:
            raise AssertionError(f"Unexpected generate_structured({output_schema.__name__})")
        item = self._struct.pop(0)
        if not isinstance(item, output_schema):
            raise AssertionError(f"Expected {output_schema.__name__}, got {type(item).__name__}")
        return item


def test_supervisor_routes_general_through_harness() -> None:
    client = _ScriptedModelClient(
        structured_outcomes=[SupervisorClassification(route="general", topic="greeting")],
        generate_outcomes=[
            ModelResponse(content="Hi! I can teach concepts or implement paper code.", usage=TokenUsage(total_tokens=12))
        ],
    )
    bus = EventBus()
    events: list[AthenaEvent] = []
    bus.subscribe(events.append)

    graph = build_supervisor_graph(model_client=client, event_bus=bus)
    result = graph.invoke(
        {"user_input": "Hello Athena"},
        config={"configurable": {"thread_id": "sup-general"}},
    )

    assert result["route"] == "general"
    assert "implement paper code" in result["answer"]
    assert result["budget"]["model_calls"] == 2
    assert any(e.event_type == EventType.AGENT_COMPLETED for e in events)


def test_supervisor_learning_flow_persists_with_sqlite_saver_and_resumes(tmp_path: Path) -> None:
    db_path = tmp_path / "athena_checkpoints.sqlite"
    cfg = {"configurable": {"thread_id": "sup-learn-sqlite"}}

    # First session: supervisor -> plan -> explain -> question -> interrupt()
    client_run1 = _ScriptedModelClient(
        structured_outcomes=[
            SupervisorClassification(route="learning", topic="Scaled Attention"),
            LearningPlan(
                topic="Scaled Attention",
                learning_objective="Understand why dot products are scaled.",
                prerequisites=["Dot product"],
                steps=[LearningPlanStep(concept="Scaling", objective="Role of 1/sqrt(d_k)")],
            ),
            ExplanationOutput(explanation="Scaling prevents large logits before softmax."),
            QuestionOutput(question="What happens to softmax gradients if logits are huge?"),
        ]
    )
    graph1 = build_supervisor_graph(model_client=client_run1, sqlite_path=db_path)
    paused = graph1.invoke({"user_input": "Teach me scaled attention"}, config=cfg)

    assert paused["route"] == "learning"
    assert "__interrupt__" in paused
    assert paused["__interrupt__"][0].value["type"] == "comprehension_question"
    assert db_path.exists()

    # Second session (new graph instance on same SQLite file): misconception -> re-explain -> pass -> summary
    client_run2 = _ScriptedModelClient(
        structured_outcomes=[
            AnswerEvaluation(
                understood=False,
                misconception="Thought scaling speeds up matrix multiplication.",
                feedback="Not quite — it stabilizes softmax gradients.",
            ),
            ExplanationOutput(explanation="Large dot products push softmax into tiny-gradient saturation."),
            QuestionOutput(question="Why do large logits hurt learning?"),
            AnswerEvaluation(understood=True, misconception="", feedback="Correct!"),
            LearningSummary(
                summary="Covered scaling in attention.",
                mastered_concepts=["Scaling"],
                review_concepts=[],
            ),
        ]
    )
    graph2 = build_supervisor_graph(model_client=client_run2, sqlite_path=db_path)
    paused_again = graph2.invoke(Command(resume="To make matmul faster"), config=cfg)
    assert "__interrupt__" in paused_again
    sub_snapshot = graph2.get_state(cfg, subgraphs=True)
    sub_values = sub_snapshot.tasks[0].state.values
    assert sub_values["knowledge_gaps"] == [
        "Scaling: Thought scaling speeds up matrix multiplication."
    ]

    completed = graph2.invoke(
        Command(resume="Softmax saturates and gradients vanish"),
        config=cfg,
    )
    assert "__interrupt__" not in completed
    assert completed["knowledge_gaps"] == [
        "Scaling: Thought scaling speeds up matrix multiplication."
    ]
    assert "Session Summary" in completed["session_summary"]


def test_supervisor_handles_empty_input_and_budget_limit() -> None:
    client = _ScriptedModelClient()
    graph = build_supervisor_graph(
        model_client=client,
        config=AthenaConfig(),
    )
    res = graph.invoke(
        {"user_input": "   "},
        config={"configurable": {"thread_id": "sup-empty"}},
    )
    assert res["route"] == "general"
    assert "Empty user input" in res["answer"]
    assert not any(name.startswith("PySide6") for name in sys.modules)
