# Athena v2.0 — 10-Day Implementation Plan

## Goal Description

Build the **Athena v2.0** vertical slice in `/home/carpenter/Desktop/dev/athena`: a Python-first **agentic research-paper workbench and coding-agent harness** orchestrated by **LangGraph**, executed inside a **Bubblewrap (`bwrap`)** Linux sandbox on Fedora, and surfaced through a **PySide6 (Qt6)** desktop interface—while keeping `core/`, `graph/`, `tools/`, `sandbox/`, `research/`, and `verification/` 100% independent of PySide6.

By Day 10, Athena will execute the full **Section 24 Vertical Slice**:

> *"Implement scaled dot-product attention from the paper and verify it."*
> Read PDF section → plan implementation → inspect project workspace → propose code & tests → pause via LangGraph `interrupt()` for user approval → execute in isolated `bwrap` sandbox → run `pytest` → generate attention heatmap artifact → save verification evidence → display in PySide6.

### Architecture Overview (Vertical Slice)

```mermaid
flowchart LR
    UI["PySide6 Desktop (QThread Workers)"] <-->|AthenaEvent| SVC["Application Services"]
    SVC --> GRAPH["LangGraph Supervisor + Subgraphs"]
    GRAPH --> HARNESS["Athena Harness (OpenAI SDK, Policy, Approval, Budget)"]
    HARNESS --> DISP["Tool Dispatcher"]
    DISP --> PAPER["PyMuPDF Paper Engine"]
    DISP --> WORKSPACE["Workspace Patch Tools"]
    DISP --> SANDBOX["bwrap Sandbox + pytest"]
    DISP --> VIZ["Matplotlib / Mermaid Artifacts"]
    SANDBOX --> EVIDENCE["Verification & Evidence Store"]
```

---

## User Review Required

> [!IMPORTANT]
> **1. Database scope for the 10-day slice:** SDD v2.0 targets PostgreSQL + pgvector long-term. To hit a working end-to-end workbench in 10 days without getting bogged down in Docker/pgvector ops on Day 1, this plan puts **storage behind repository interfaces** and starts with **SQLite (`SqliteSaver` checkpoints + local JSON/SQLite paper & evidence metadata) + BM25 lexical/section retrieval**. PostgreSQL + pgvector can swap in cleanly on Day 11+ without touching `core/`, `graph/`, or `desktop/`.

> [!IMPORTANT]
> **2. Raw `openai` SDK instead of `langchain-openai`:** The existing Day-0 prototype in `/home/carpenter/Desktop/dev/athena/src/athena/llm.py` uses `ChatOpenAI`. Per SDD v2.0, Day 1 replaces this with a native `openai` SDK `OpenAIModelClient` so tool calls, token accounting, and context assembly are owned directly by our harness.

> [!WARNING]
> **3. Active Workspace Switch:** This plan targets `/home/carpenter/Desktop/dev/athena`. Please open `/home/carpenter/Desktop/dev/athena` as your active workspace (and add an `.env` with `OPENAI_API_KEY`) before we begin Day 1 execution.

---

## Open Questions

1. **Storage for the 10-day slice:** Are you good starting with SQLite + local filesystem artifacts behind repository interfaces (swapping PostgreSQL + pgvector in later), or do you want PostgreSQL + pgvector wired from Day 1?
2. **Code Editor in PySide6 (Day 10):** Is a read/write `QPlainTextEdit` with line numbers + unified diff preview good for Day 10, leaving syntax-highlighting polish for after the vertical slice works?
3. **PDF Viewer in PySide6 (Day 10):** On Fedora KDE Wayland, rendering PDF pages via `PyMuPDF` (`page.get_pixmap()` → `QPixmap`) avoids `QtWebEngine`/PDF plugin quirks and makes page-jump citations trivial—would you prefer `PyMuPDF` page rendering over `QPdfView`?

---

## Proposed Changes (10-Day Schedule)

All new modules live under `/home/carpenter/Desktop/dev/athena`. Existing `/home/carpenter/Desktop/dev/chatbot` remains untouched.

---

### Day 1 — Foundation, Docs Sync & OpenAI SDK Model Runtime
**Goal:** Dedicated `.venv`, SDD v2.0 stored in `docs/SDD.md`, pure `openai` SDK model client, message models, and execution budgets.

#### [MODIFY] [pyproject.toml](file:///home/carpenter/Desktop/dev/athena/pyproject.toml)
- Add dependencies: `openai`, `langgraph`, `langgraph-checkpoint-sqlite`, `pydantic`, `python-dotenv`, `pymupdf`, `matplotlib`, `numpy`, `pytest`, `PySide6`.
- Configure `[tool.pytest.ini_options]` (`testpaths = ["tests"]`).

#### [MODIFY] [SDD.md](file:///home/carpenter/Desktop/dev/athena/docs/SDD.md)
- Replace v1.0 draft with the full **Athena System Design Document v2.0**.

#### [NEW] `src/athena/core/messages.py`, `src/athena/core/harness/model_client.py`, `src/athena/core/harness/budget.py`, `src/athena/core/harness/errors.py`
- Internal `Message` / `ToolCallRequest` / `ModelResponse` Pydantic types decoupled from OpenAI & LangChain.
- `ModelClient` `Protocol` (`generate`, `generate_structured`) + `OpenAIModelClient` using `openai.OpenAI`.
- `ExecutionBudget` dataclass (`max_model_calls`, `max_tool_calls`, `max_iterations`, `max_execution_seconds`, `max_context_tokens`, `max_tool_output_chars`) with immutable tracking helpers.

```python
class ModelClient(Protocol):
    def generate(
        self,
        messages: list[HarnessMessage],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> ModelResponse: ...

    def generate_structured(
        self,
        messages: list[HarnessMessage],
        output_schema: type[SchemaT],
        **kwargs: Any,
    ) -> SchemaT: ...
```

---

### Day 2 — Tool System, Policy Engine & Dispatcher
**Goal:** Policy-gated tool pipeline where no LLM output can execute an unauthorized operation.

#### [NEW] `src/athena/tools/base.py`, `src/athena/tools/registry.py`
- `Permission` enum (`READ`, `SEARCH`, `WRITE`, `EXECUTE`, `INSTALL`, `NETWORK`, `DELETE`).
- `ToolDefinition` with `input_schema: type[BaseModel]`, `output_schema: type[BaseModel]`, `permission`, `timeout_seconds`, `requires_approval`.
- `ToolRegistry` supporting workflow-scoped filtering (`for_permissions(...)` and OpenAI tool schema export).

#### [NEW] `src/athena/core/harness/policy.py`, `src/athena/core/harness/approval.py`, `src/athena/core/harness/dispatcher.py`, `src/athena/core/harness/trace.py`
- `PolicyEngine.authorize(tool_def, args, context)` enforcing workspace path containment and approval rules.
- `ToolDispatcher.dispatch(call)` running: registry lookup → Pydantic validation → policy check → approval check → handler execution → output validation & truncation → structured trace record.

---

### Day 3 — Harness Execution Loop, Context Manager & Event Bus
**Goal:** Complete agent harness loop emitting GUI-agnostic lifecycle events.

#### [NEW] `src/athena/core/events/event_types.py`, `src/athena/core/events/event_bus.py`
- `AthenaEvent` Pydantic schema (`agent_started`, `tool_call_requested`, `approval_required`, `tool_execution_started`, `tool_execution_completed`, `artifact_created`, `verification_completed`, `agent_completed`, `agent_failed`).
- Thread-safe `EventBus` (callbacks / queues) so Qt workers can subscribe later without `core/` importing PySide6.

#### [NEW] `src/athena/core/harness/context.py`, `src/athena/core/harness/runtime.py`
- Deterministic `ContextManager` assembling system prompt, active task, recent messages, retrieved paper excerpts, workspace tree, and remaining budget within `max_context_tokens`.
- `HarnessRuntime.run_step(...)` executing bounded model/tool turns and halting cleanly on budget exhaustion or pending approval.

---

### Day 4 — LangGraph Supervisor & Coding/Learning Subgraphs
**Goal:** Migrate the Phase 1 graph into `graph/` using the new harness, `SqliteSaver`, and `interrupt()` approval gates.

#### [NEW] `src/athena/core/state.py`, `src/athena/graph/supervisor.py`, `src/athena/graph/routing.py`, `src/athena/graph/coding/graph.py`, `src/athena/graph/learning/graph.py`
- Shared `AthenaState` (`TypedDict` with `operator.add` reducers, `budget`, `pending_approval`, `artifacts`, `knowledge_gaps`).
- `supervisor` routing between `learning`, `coding`, and `general`.
- `coding` subgraph: `inspect_workspace` → `plan_implementation` → `generate_code_and_tests` → `request_approval` (`interrupt()`) → `execute_and_verify` → bounded repair loop (`max_repairs=2`).
- Persistent checkpointing via `langgraph.checkpoint.sqlite.SqliteSaver` (with `MemorySaver` in unit tests).

---

### Day 5 — Project Workspaces & Safe Patch Tools
**Goal:** Paper-specific isolated project directories and non-destructive diff/patch workspace tools.

#### [NEW] `src/athena/sandbox/workspace.py`, `src/athena/tools/workspace/file_tools.py`
- `ProjectWorkspaceManager` creating and loading `athena_workspace/projects/<project_id>/` (`paper/`, `source/`, `tests/`, `experiments/`, `environments/`, `outputs/`, `artifacts/`, `project.toml`).
- Tools: `list_workspace_files`, `read_workspace_file`, `create_workspace_file`, `apply_file_patch`, `inspect_file_diff` (returning unified diffs for UI approval before writing).
- Strict path-traversal guard (`resolve().is_relative_to(project_root)`).

---

### Day 6 — Bubblewrap (`bwrap`) Sandbox & Execution Runner
**Goal:** Safely run untrusted LLM-generated Python & `pytest` inside `/usr/bin/bwrap` on Fedora.

#### [NEW] `src/athena/sandbox/isolation.py`, `src/athena/sandbox/environment.py`, `src/athena/sandbox/runner.py`, `src/athena/sandbox/artifacts.py`, `src/athena/sandbox/result.py`, `src/athena/tools/execution/runner_tools.py`
- `ExecutionRequest` & `ExecutionResult` Pydantic schemas.
- `BwrapCommandBuilder` mounting `/usr`, `/lib`, `/lib64`, `/bin` read-only, project `source/`, `tests/`, `experiments/`, `outputs/`, `environments/` read-write (or venv read-only), `--unshare-net` (network off by default), `--unshare-pid`, `--die-with-parent`, `--clearenv`, and no access to `$HOME`, `~/.ssh`, or host `.env`.
- Process-group timeout enforcement (`start_new_session=True` + `os.killpg`) and `resource` limits (`RLIMIT_AS`, `RLIMIT_CPU`).
- Tools: `run_python_script`, `run_pytest` (both `requires_approval=True`).

---

### Day 7 — Verification Engine & Evidence Store
**Goal:** Turn raw `pytest` / script outputs into structured verification evidence.

#### [NEW] `src/athena/verification/pytest_runner.py`, `src/athena/verification/numerical.py`, `src/athena/verification/report.py`, `src/athena/memory/evidence.py`
- JUnit XML / JSON test-result parsing into `VerificationReport` (`total`, `passed`, `failed`, `duration_seconds`, `artifacts`, `verified_claims`, `unverified_claims`).
- Numerical verification helpers (`assert_allclose`, shape/finiteness check templates for generated tests).
- `EvidenceStore` persisting immutable `execution_<id>/execution.json`, logs, and plots under `outputs/` + SQLite index.

---

### Day 8 — Paper Intelligence Engine (PyMuPDF + Lexical/Section Retrieval)
**Goal:** Ingest academic PDFs, preserve page & section structure, and return page-cited excerpts.

#### [NEW] `src/athena/research/models.py`, `src/athena/research/parser.py`, `src/athena/research/chunking.py`, `src/athena/research/retrieval.py`, `src/athena/tools/paper/paper_tools.py`
- `ResearchPaper`, `PaperSection`, `DocumentChunk`, `EvidenceReference` Pydantic models.
- `PyMuPDFParser` extracting metadata, document SHA-256 hash, pages, headings, and text blocks.
- Pure-Python **BM25** + section-aware chunk retrieval returning `EvidenceReference(document_id, page_number, section, excerpt)` (treating retrieved PDF text strictly as untrusted data, never system instructions).
- Tools: `get_paper_metadata`, `read_paper_section`, `get_paper_page`, `search_paper_content`.

---

### Day 9 — Visualization Engine
**Goal:** Generate inspectable plots and architecture diagrams as saved artifacts (never `exec()`-ing inside the Qt GUI process).

#### [NEW] `src/athena/visualization/plotting.py`, `src/athena/visualization/diagrams.py`, `src/athena/tools/visualization/viz_tools.py`
- Structured plot specs (`heatmap`, `line_curve`, `comparison_bar`) rendered safely via `matplotlib` (`Agg` backend) to PNG/SVG in `outputs/plots/`.
- Mermaid diagram specification builder (`generate_architecture_diagram`) saved as `.mmd` / `.svg`.
- Tools: `plot_data`, `generate_architecture_diagram`, `generate_attention_visualization`.

---

### Day 10 — PySide6 Desktop Workbench & End-to-End Vertical Slice
**Goal:** Responsive Qt6 research IDE wired to `ApplicationService` + `QThread` workers + approval dialog.

#### [NEW] `src/athena/desktop/app.py`, `src/athena/desktop/windows/main_window.py`, `src/athena/desktop/panels/*`, `src/athena/desktop/widgets/approval_widget.py`, `src/athena/desktop/workers/*`, `src/athena/desktop/services/agent_service.py`
- 5-panel workbench matching SDD Section 12.2:
  1. **Project Explorer** (switch/create paper projects, open files/artifacts)
  2. **PDF Reader** (`PyMuPDF` pixmap page viewer with page navigation & citation jump)
  3. **AI Assistant** (streaming status events, citations, inline **Approve / Reject** card for code patches & sandbox execution)
  4. **Code Editor** (`QPlainTextEdit` + diff viewer)
  5. **Execution & Visualization Panel** (`stdout`/`stderr`, test pass/fail badges, rendered PNG/SVG plots)
- `QThread` workers bridging `EventBus` → Qt signals so the UI never freezes.

---

## Verification Plan

### Automated Tests (run after each day's milestone)
```bash
# Inside /home/carpenter/Desktop/dev/athena
.venv/bin/python -m pytest -v
```
- **Days 1–3 (`tests/unit/`):** Fake `ModelClient` tests for OpenAI response parsing, `ExecutionBudget` exhaustion, `ToolRegistry` filtering, `PolicyEngine` path-escape rejection, and `ToolDispatcher` approval blocking.
- **Day 4 (`tests/graph/`):** LangGraph coding & learning flows with `SqliteSaver`, `interrupt()` pause/resume, and bounded repair loop.
- **Days 5–7 (`tests/sandbox/`):** Real `/usr/bin/bwrap` integration tests verifying:
  - Script inside sandbox **cannot** read `$HOME` or `.env` (permission denied / file not found).
  - Network is unreachable (`--unshare-net`).
  - Infinite-loop script is killed on timeout (`timed_out=True`, process group terminated).
  - `pytest` verification report accurately records passed/failed counts and plot artifacts.
- **Day 8 (`tests/unit/test_paper_retrieval.py`):** PyMuPDF ingestion on a sample multi-page PDF returning accurate `page_number` and `section` citations.
- **Day 10 (`tests/integration/test_vertical_slice.py`):** Headless end-to-end test of *"Implement scaled dot-product attention and verify it"* using `FakeModelClient` + real `bwrap` sandbox + real `pytest` + real `matplotlib` attention heatmap artifact.

### Manual Verification (Day 10 on Fedora KDE Wayland)
1. Launch `.venv/bin/python -m athena.desktop.main`.
2. Open a sample paper project (e.g., *Attention Is All You Need* PDF).
3. Ask Athena: *"Implement scaled dot-product attention from this paper and verify it."*
4. Confirm: PDF citation jumps to the right page, diff preview + sandbox approval widget pops up, approving runs `pytest` inside `bwrap`, attention heatmap renders in the Visualization panel, and closing/reopening the app restores the conversation checkpoint.
