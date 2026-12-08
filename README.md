# Athena — Agentic Research-Paper Workbench & Coding-Agent Harness

Athena is a Python-first research-paper workbench and sandboxed coding-agent harness centered on the **Research-to-Verification Loop**:

1. **Read & cite research papers** — Ingest PDFs with PyMuPDF and retrieve section/page-cited excerpts.
2. **Learn & explore concepts** — Interactive LangGraph comprehension cycles with SQLite checkpoints and interrupt/resume checkpoints.
3. **Implement methodologies** — Plan and generate Python modules (`source/`) and `pytest` suites (`tests/`) with explicit human approval before any writes or execution.
4. **Execute in an isolated Linux sandbox** — Run code and tests inside Bubblewrap (`bwrap`) with network/PID namespace isolation, clean environment variables, and `RLIMIT_*` caps.
5. **Verify & visualize** — Parse JUnit XML verification reports, generate headless Matplotlib plots/diagrams, and persist immutable execution evidence bundles.

---

## Architecture

Athena strictly separates orchestration/harness intelligence from the UI (`PySide6` is never imported by non-UI packages):

- **Desktop Workbench (`src/athena/desktop/`)** — PySide6 workbench with light/dark theme (`theme.py`), Research Home, PyMuPDF Paper Reader, Code/Diff Editor, AI Assistant with inline approval cards, and Execution/Plot viewer, communicating with `AgentService` via `QThread` workers and a thread-safe `EventBus`.
- **LangGraph Orchestration (`src/athena/graph/`)** — Supervisor router (`supervisor.py`) delegating across `learning`, `coding` (bounded repair loop + `interrupt()` approval gate), and `general` workflows with SQLite checkpoint persistence (`routing.py`).
- **Agent Harness (`src/athena/core/harness/`)** — Custom runtime (`runtime.py`), deterministic context assembly (`context.py`), execution budgets (`budget.py`), policy engine & approval flow (`policy.py`, `approval.py`, `dispatcher.py`), and provider-independent `ModelClient` adapters:
  - `OpenAIChatClient` (`/v1/chat/completions` + `beta.chat.completions.parse`)
  - `OpenAIResponsesClient` (`/v1/responses` `create` + `parse`)
  - `ModelConfig` validation, exponential-backoff retries on transient errors, workload-based model selection (`WorkloadType`), and benchmarking (`benchmark.py`).
- **Tool System (`src/athena/tools/`)** — Permission-scoped `ToolRegistry` covering workspace file tools, paper search/citation tools, `bwrap` script/pytest execution tools, and Matplotlib/diagram visualization tools.
- **Linux Sandbox & Persistence (`src/athena/sandbox/`, `src/athena/verification/`, `src/athena/memory/`)** — Project containment (`workspace.py`), `bwrap` command builder & runner (`isolation.py`, `runner.py`), `PytestVerifier` (`pytest_runner.py`), and immutable `EvidenceStore` (`evidence.py`).

---

## Repository Layout

```text
athena/
├── docs/
│   ├── SDD.md                  # System Design Document (v2.0)
│   ├── MODEL_ARCHITECTURE.md   # Model & API architecture + migration phases
│   └── PLAN_10_DAYS.md         # Engineering plan
├── src/athena/
│   ├── config.py               # AthenaConfig & ExecutionBudgetConfig
│   ├── cli.py                  # Interactive Learning Graph CLI
│   ├── core/
│   │   ├── events/             # EventBus & AthenaEvent types
│   │   ├── harness/            # Runtime, policy, dispatcher, model clients, benchmark
│   │   ├── messages.py         # Normalized HarnessMessage, ModelResponse, TokenUsage
│   │   └── state.py            # Shared LangGraph AthenaState
│   ├── desktop/                # PySide6 GUI, theme, panels, widgets, workers, AgentService
│   ├── graph/                  # Supervisor, coding subgraph, learning subgraph, routing
│   ├── memory/                 # EvidenceStore (SQLite + immutable execution bundles)
│   ├── research/               # PyMuPDF PDF parsing & BM25/section retrieval
│   ├── sandbox/                # Workspace layout, bwrap isolation, runner, artifact collector
│   ├── tools/                  # Registry + workspace, paper, execution, visualization tools
│   ├── verification/           # PytestVerifier, numerical checks, VerificationReport
│   └── visualization/          # Headless Agg Matplotlib plotting & SVG/Mermaid diagrams
├── tests/
│   ├── unit/                   # Harness, model clients, policy, tools, UI shell, benchmarks
│   ├── graph/                  # Supervisor, coding, and learning graph tests
│   ├── integration/            # End-to-end bwrap + Matplotlib + desktop workbench tests
│   └── sandbox/                # Hardened bwrap isolation & verifier tests
├── .env.example
└── pyproject.toml
```

---

## Prerequisites & Installation

- **Python** `>=3.11`
- **Linux** with `/usr/bin/bwrap` (Bubblewrap) for isolated sandbox execution

Create and activate a virtual environment, then install Athena with all optional dependency groups:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[research,desktop,dev]"
```

---

## Configuration

Copy `.env.example` to `.env` and set your OpenAI API key and model options:

```bash
cp .env.example .env
```

Key environment variables (read by `AthenaConfig` in `src/athena/config.py`):

| Variable | Default | Description |
|---|---|---|
| `OPENAI_API_KEY` | — | OpenAI API key |
| `OPENAI_MODEL` (or `ATHENA_MODEL`) | `gpt-6-luna` | Default model across workflows |
| `OPENAI_API_MODE` | `chat_completions` | `chat_completions` or `responses` |
| `OPENAI_REASONING_EFFORT` | unset (`none` for chat tools) | `none`, `minimal`, `low`, `medium`, `high`, or `xhigh` |
| `ATHENA_ROUTING_MODEL` / `ATHENA_LEARNING_MODEL` / `ATHENA_CODING_MODEL` / `ATHENA_GENERAL_MODEL` / `ATHENA_COMPLEX_MODEL` | unset | Optional per-workload model overrides |

### Example `.env` Configurations

**Chat Completions (with function tools):**
```env
OPENAI_API_KEY=your-openai-api-key-here
OPENAI_MODEL=gpt-6-luna
OPENAI_API_MODE=chat_completions
OPENAI_REASONING_EFFORT=none
```

**Responses API (with reasoning):**
```env
OPENAI_API_KEY=your-openai-api-key-here
OPENAI_MODEL=gpt-6-luna
OPENAI_API_MODE=responses
OPENAI_REASONING_EFFORT=low
```

---

## Usage

### Launch the Desktop Workbench

```bash
.venv/bin/python -m athena.desktop
```

### Run the Learning Graph CLI

```bash
.venv/bin/python src/athena/cli.py
```

### Run the Model & API Benchmark

Benchmarks latency, token usage, tool-call reliability, and structured-output reliability across configured candidates (`gpt-6-luna` on Chat Completions & Responses, `gpt-6.2-sol` on Responses):

```bash
.venv/bin/python -m athena.core.harness.benchmark
```

---

## Workspace & Evidence Storage

Each project created in the workbench is stored under `athena_workspace/projects/<project-id>/`:

- `paper/` — Imported PDF papers
- `source/` — Implementation modules (mounted onto `PYTHONPATH=/workspace/source:/workspace` inside `bwrap`)
- `tests/` — `pytest` verification suites
- `experiments/`, `environments/`, `artifacts/` — Experiment scripts, project-local virtualenvs, and collected outputs
- `outputs/plots/` — Generated PNG/SVG visualizations
- `outputs/checkpoints.sqlite` — LangGraph thread state & tool traces
- `outputs/evidence.sqlite` & `outputs/execution_<id>/` — Immutable `stdout.log`, `stderr.log`, `execution.json`, and captured artifacts per verification run

---

## Running Tests

Run unit, UI shell, and LangGraph tests (no network or `bwrap` namespaces required):

```bash
.venv/bin/pytest tests/unit tests/graph tests/test_learning_graph.py -v
```

Run the full test suite including `bwrap` sandbox and end-to-end integration tests (requires Linux user namespaces):

```bash
.venv/bin/pytest -v
```
