# Athena — Model and API Architecture Recommendation

## 1. Objective

Athena should support OpenAI models through a provider-independent model client architecture.

We should avoid tightly coupling the application to a single API endpoint or model. The architecture should support:

- Chat Completions API
- Responses API
- Function/tool calling
- Pydantic structured outputs
- Configurable reasoning effort
- Multiple models for different workloads

The immediate goal is to continue development without unnecessarily rewriting the existing Chat Completions implementation.

---

## 2. Immediate Model Configuration

For the current implementation, use GPT-6 Luna with Chat Completions.

### `.env`

```env
OPENAI_API_KEY=your_api_key

OPENAI_MODEL=gpt-6-luna
OPENAI_API_MODE=chat_completions
OPENAI_REASONING_EFFORT=none
```

### Current API configuration

Use:

```python
client.beta.chat.completions.parse(
    model="gpt-6-luna",
    messages=messages,
    tools=tools,
    tool_choice="auto",
    reasoning_effort="none",
    response_format=MyPydanticModel,
)
```

This allows us to retain:

- Function tools.
- Pydantic structured outputs.
- Existing Chat Completions workflows.

The `reasoning_effort` setting should be configurable rather than hardcoded throughout the application.

---

## 3. Future API Configuration

For advanced agentic workflows, migrate to the Responses API.

### `.env`

```env
OPENAI_API_KEY=your_api_key

OPENAI_MODEL=gpt-6-luna
OPENAI_API_MODE=responses
OPENAI_REASONING_EFFORT=low
```

The Responses API supports:

- Function tools.
- Reasoning configuration.
- Structured Outputs.
- Pydantic parsing through `client.responses.parse()`.

Example:

```python
from openai import OpenAI
from pydantic import BaseModel

client = OpenAI()


class ResearchPlan(BaseModel):
    objective: str
    steps: list[str]
    expected_output: str


response = client.responses.parse(
    model="gpt-6-luna",
    reasoning={"effort": "medium"},
    input="Create a research plan for implementing transformer attention.",
    text_format=ResearchPlan,
)

plan = response.output_parsed
```

Tool calls and structured final responses should be handled as separate interaction paths in the model client.

---

## 4. Recommended Model Strategy

Use models according to workload rather than forcing every task through the same model configuration.

| Workload | Recommended configuration |
|---|---|
| Lightweight routing | GPT-6 Luna |
| Intent classification | GPT-6 Luna |
| Metadata extraction | GPT-6 Luna |
| Structured output generation | GPT-6 Luna |
| Lightweight tool calling | GPT-6 Luna + Chat Completions |
| Research reasoning | GPT-6 Luna + Responses |
| Coding and implementation | GPT-6 Luna + Responses |
| Complex reasoning | GPT-6.2 Sol + Responses |

Model availability, pricing, and supported features should be verified against current API documentation before deployment.

---

## 5. Model Client Architecture

Do not let LangGraph nodes directly depend on OpenAI SDK methods.

Instead, introduce a provider-independent interface.

### Suggested module structure

```text
src/athena/
└── core/
    └── harness/
        ├── model_client.py
        ├── model_config.py
        ├── messages.py
        ├── context.py
        └── providers/
            ├── __init__.py
            ├── openai_chat.py
            └── openai_responses.py
```

### Model client interface

```python
from typing import Protocol, Type
from pydantic import BaseModel


class ModelClient(Protocol):

    async def generate(
        self,
        messages: list,
        tools: list | None = None,
    ):
        ...

    async def generate_structured(
        self,
        messages: list,
        schema: Type[BaseModel],
    ) -> BaseModel:
        ...

    async def generate_with_tools(
        self,
        messages: list,
        tools: list,
    ):
        ...
```

### Provider implementations

**OpenAIChatClient**

Responsible for:

- Chat Completions requests.
- Function tool definitions.
- Tool-call response parsing.
- Pydantic structured outputs.
- Chat-specific reasoning configuration.

**OpenAIResponsesClient**

Responsible for:

- Responses API requests.
- Function tool definitions.
- Reasoning configuration.
- Pydantic structured outputs.
- Responses-specific tool-call and output parsing.

Both implementations must return normalized Athena response objects.

---

## 6. Normalize Model Responses

The rest of Athena should not care whether a response originated from Chat Completions or Responses.

Define a normalized response structure.

```python
from pydantic import BaseModel
from typing import Any


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any]


class ModelResponse(BaseModel):
    content: str | None = None
    tool_calls: list[ToolCall] = []
    parsed_output: dict[str, Any] | None = None
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
```

The provider adapter is responsible for translating provider-specific response formats into this structure.

In production, use `Field(default_factory=list)` for mutable collection defaults.

---

## 7. Configuration-Driven Model Selection

Use a centralized configuration object.

```python
from enum import Enum
from pydantic import BaseModel


class APIType(str, Enum):
    CHAT_COMPLETIONS = "chat_completions"
    RESPONSES = "responses"


class ModelConfig(BaseModel):
    provider: str = "openai"
    model: str = "gpt-6-luna"
    api_type: APIType = APIType.RESPONSES
    reasoning_effort: str | None = "low"
    temperature: float | None = None
    max_output_tokens: int | None = None
```

The application should validate model/API compatibility before sending requests.

Do not send unsupported parameters to an endpoint.

---

## 8. Integration with LangGraph

LangGraph should orchestrate the agent workflow, not implement provider-specific API logic.

Recommended flow:

```text
User Request
     |
     v
LangGraph Supervisor
     |
     v
Select Task / Workflow
     |
     v
Model Client
     |
     v
Provider Adapter
     |
     v
OpenAI API
     |
     v
Normalized ModelResponse
     |
     v
Tool Dispatcher
     |
     v
Tool Execution
     |
     v
Return Tool Result
     |
     v
Model Client
     |
     v
Final Response
```

Important principles:

1. LangGraph nodes call the model client interface.
2. Provider adapters handle API-specific behavior.
3. Tool calls are validated by Athena's tool registry.
4. All tool execution passes through the policy-aware dispatcher.
5. Reasoning configuration is selected from model configuration.
6. Tool execution budgets and model-call budgets are maintained by the harness.

---

## 9. Migration Plan

### Phase 1 — Continue Current Development

- Keep GPT-6 Luna.
- Keep Chat Completions.
- Use `reasoning_effort="none"` where required.
- Preserve function tools.
- Preserve Pydantic parsing.
- Finish the initial tool registry and dispatcher.

### Phase 2 — Build the Responses Adapter

- Implement `OpenAIResponsesClient`.
- Add reasoning configuration.
- Add function tool support.
- Add structured Pydantic output parsing.
- Normalize responses.
- Add unit tests for both API adapters.

### Phase 3 — Integrate with Athena Harness

- Add configuration-driven provider selection.
- Add API/model compatibility validation.
- Integrate the model client with LangGraph.
- Test tool execution and structured outputs.
- Test failure handling and retries.

### Phase 4 — Optimize Model Selection

- Benchmark latency.
- Measure token usage.
- Compare reasoning quality.
- Evaluate tool-call reliability.
- Select models by workload.

---

## 10. Final Architectural Decision

**Immediate decision:**

Use GPT-6 Luna with Chat Completions and `reasoning_effort="none"` to continue development.

**Long-term decision:**

Implement both Chat Completions and Responses adapters behind a common model client interface.

Prefer the Responses API for reasoning-intensive research and coding workflows, while retaining Chat Completions compatibility for workloads where it is suitable.

### Core principle

The Athena harness must be independent of the model provider and API endpoint.

Changing the model or API should require configuration changes or a provider adapter—not rewriting LangGraph workflows, tools, or application services.

This keeps Athena extensible as the project evolves.
