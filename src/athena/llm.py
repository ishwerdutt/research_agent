from typing import Protocol, TypeVar

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from athena.config import AthenaConfig

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class LLMClient(Protocol):
    """Provider-independent interface for structured LLM invocations."""

    def invoke_structured(
        self,
        schema: type[SchemaT],
        system_prompt: str,
        user_prompt: str,
    ) -> SchemaT:
        """Return a validated Pydantic model instance for the given prompt."""
        ...


class OpenAIModelClient:
    """OpenAI-backed implementation of LLMClient using structured outputs."""

    def __init__(self, config: AthenaConfig | None = None) -> None:
        self._config = config or AthenaConfig()
        self._llm = ChatOpenAI(
            model_name=self._config.model_name,
            max_tokens=self._config.max_tokens,
        )

    def invoke_structured(
        self,
        schema: type[SchemaT],
        system_prompt: str,
        user_prompt: str,
    ) -> SchemaT:
        structured = self._llm.with_structured_output(schema)
        result = structured.invoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt),
            ]
        )
        if not isinstance(result, schema):
            return schema.model_validate(result)
        return result
