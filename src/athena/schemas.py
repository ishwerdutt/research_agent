from typing import Literal

from pydantic import BaseModel, Field


class IntentClassification(BaseModel):
    """Classified user intent for routing the Athena workflow."""

    intent: Literal["learn", "research", "paper_analysis", "assessment", "general"] = Field(
        description="Primary intent of the user's request."
    )
    topic: str = Field(
        default="",
        description="Core subject or topic extracted from the request, if any.",
    )
    rationale: str = Field(
        default="",
        description="Brief explanation for the chosen intent.",
    )


class LearningPlanStep(BaseModel):
    """Single concept step inside a structured learning plan."""

    concept: str = Field(description="Short name of the concept.")
    objective: str = Field(description="What the learner should understand after this step.")


class LearningPlan(BaseModel):
    """Structured learning plan broken into ordered concepts and prerequisites."""

    topic: str = Field(description="Overall subject being studied.")
    learning_objective: str = Field(description="End goal of the learning session.")
    prerequisites: list[str] = Field(
        default_factory=list,
        description="Foundational concepts helpful before starting.",
    )
    steps: list[LearningPlanStep] = Field(
        min_length=1,
        description="Ordered sequence of concepts to teach one at a time.",
    )


class ExplanationOutput(BaseModel):
    """Concept explanation tailored to the learner's current state."""

    explanation: str = Field(
        description="Clear conceptual explanation with intuition and key formulas/ideas."
    )
    example: str = Field(
        default="",
        description="Concrete worked example or short code/math illustration.",
    )


class QuestionOutput(BaseModel):
    """Comprehension check question for the current concept."""

    question: str = Field(
        description="Single focused question that tests genuine understanding."
    )


class AnswerEvaluation(BaseModel):
    """Assessment of the learner's answer to a comprehension question."""

    understood: bool = Field(
        description="True only if the learner demonstrated accurate understanding."
    )
    misconception: str = Field(
        default="",
        description="Specific gap or misconception if not understood; empty if understood.",
    )
    feedback: str = Field(
        description="Constructive feedback referencing the learner's actual response."
    )


class LearningSummary(BaseModel):
    """End-of-session summary of concepts covered and items to revisit."""

    summary: str = Field(description="Concise wrap-up of the learning session.")
    mastered_concepts: list[str] = Field(default_factory=list)
    review_concepts: list[str] = Field(default_factory=list)


class GeneralResponse(BaseModel):
    """Direct response for general or out-of-scope requests in Phase 1."""

    answer: str = Field(description="Helpful response to the user's request.")
