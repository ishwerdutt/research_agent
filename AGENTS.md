# AGENTS.md — Athena Engineering Guide

Athena is a research-paper workbench, knowledge-graph intelligence platform, and sandboxed coding-agent harness centered on the **Research-to-Verification Loop** (read & cite PDFs -> learn/explore -> implement code & tests with human approval -> execute in Linux `bwrap` sandbox -> verify & persist immutable evidence).

> Note: `README.md` only describes the original PySide6 desktop app. This repository has expanded to include a headless NDJSON engine, a 9-stage Knowledge Graph pipeline, a FastAPI service, a Tauri v2 Rust desktop shell, and a Svelte 5 web frontend.

---

## Repository Map

| Path | Role | Stack |
|---|---|---|
| `src/athena/core/` | Shared `AthenaState`, normalized messages (`HarnessMessage`, `ModelResponse`), `EventBus`, and agent harness (`runtime.py`, `context.py`, `budget.py`, `policy.py`, `approval.py`, `dispatcher.py`, `model_client.py`, `model_config.py`, `providers/`, `benchmark.py`) | Python 3.11+, Pydantic, OpenAI SDK |
| `src/athena/graph/` | LangGraph orchestration: `supervisor.py` routes between `learning/`, `coding/` (bounded repair loop + `interrupt()` approval gate), and `general`, with SQLite checkpointing (`routing.py`) | LangGraph |
| `src/athena/tools/` | Permission-scoped `ToolRegistry` (`base.py`, `registry.py`) and tool groups: `workspace/`, `paper/`, `execution/`, `visualization/`, `kg/` | Python, Pydantic |
| `src/athena/research/` | PyMuPDF PDF parser (`parser.py`), chunking, models, and lexical `BM25` `PaperIndex` (`retrieval.py`) | PyMuPDF |
| `src/athena/sandbox/` | Project workspace layout/containment (`workspace.py`), venv resolution (`environment.py`), hardened `bwrap` command builder & runner (`isolation.py`, `runner.py`), artifact collection (`artifacts.py`) | Linux `/usr/bin/bwrap` |
| `src/athena/verification/` | `PytestVerifier` (JUnit XML), numerical checks, `VerificationReport` | pytest |
| `src/athena/memory/` | Immutable `EvidenceStore` (SQLite + `outputs/execution_<id>/` bundles) | SQLite |
| `src/athena/visualization/` | Headless Agg Matplotlib plotting & SVG/Mermaid diagrams | Matplotlib, NumPy |
| `src/athena/kg/` | Knowledge Graph subsystem: `schemas.py` (`EntityType`, `RelationshipType`, `CitationPurpose`), `config.py`, `parsing/` (GROBID + PyMuPDF fallback), `extraction/`, `resolution/` (entity & citation resolution), `validation/` (`EvidenceValidator`), `intelligence/` (`ContextualExplainer`), `storage/` (Neo4j/Postgres/Qdrant schemas + `InMemoryKGStore`), `evaluation/`, and 9-stage LangGraph workflow (`workflow/graph.py`) | LangGraph, Pydantic, httpx, lxml |
| `src/athena/engine/` | Headless NDJSON stdio server (`__main__.py`, `stdio_server.py`, `protocol.py`) + sync `EngineKGBridge` (`kg_bridge.py`). Consumed by the Tauri shell | Python stdlib + `AgentService` |
| `src/athena/api/` | FastAPI KG backend (`main.py`, `dependencies.py`, `worker.py`, `schemas.py`, `routes/{papers,graph,entities,citations,reviews}.py`) with SSE ingestion progress | FastAPI, sse-starlette |
| `src/athena/desktop/` | GUI-agnostic `AgentService` (`services/agent_service.py`) **plus** legacy PySide6 desktop app (`app.py`, `windows/`, `panels/`, `widgets/`, `workers/`, `theme.py`) | PySide6 (UI only) |
| `app/src-tauri/` | Tauri v2 Rust desktop shell: spawns `python -m athena.engine` (`engine.rs`), defines matching NDJSON structs (`protocol.rs`), exposes IPC commands with path containment (`commands.rs`, `lib.rs`) | Rust, Tauri v2, Tokio |
| `app/ui/` | Tauri WebView frontend (`index.html`, `main.js`, `styles.css`, vendored `vendor/cytoscape.min.js`) | Vanilla JS, Cytoscape, Tailwind CDN |
| `frontend/` | Standalone Svelte 5 KG web UI (`src/App.svelte`, `src/lib/api/client.ts`, `src/lib/components/`) proxying `/api` and `/health` to `:8000` | Svelte 5, TS, Vite, Cytoscape, `pdfjs-dist` |
| `docker/docker-compose.yml` | Local backing services: Neo4j 5.26 (`7474/7687`), Postgres 16 (`5432`), Qdrant v1.13.4 (`6333/6334`), GROBID 0.8.1 (`8070`) | Docker Compose |
| `docs/` | `SDD.md`, `MODEL_ARCHITECTURE.md`, `PLAN_10_DAYS.md`, `ROADMAP.md`, `RESEARCH_COMPANION_PLAN.md` | Markdown |

### Legacy Modules — Do Not Extend for New Features
- `src/athena/graph/legacy.py`
- `src/athena/llm.py` (use `src/athena/core/harness/model_client.py` instead)
- `src/athena/schemas.py`
- `src/athena/state.py` (use `src/athena/core/state.py` instead)

---

## Key Architecture & Invariants

1. **Strict UI Isolation (Enforced by Test)**
   - Non-UI packages (`core`, `graph`, `tools`, `sandbox`, `research`, `verification`, `memory`, `visualization`, `desktop.services`, `engine`) must **never** import `PySide6`.
   - Verified in an isolated subprocess by `tests/unit/test_architecture_boundaries.py`.

2. **Provider-Independent Model Layer**
   - LangGraph nodes and harness runtime call `ModelClient` (`src/athena/core/harness/model_client.py`), never OpenAI SDK methods directly.
   - `ModelConfig` (`src/athena/core/harness/model_config.py`) validates `OPENAI_API_MODE` (`chat_completions` vs `responses`), per-workload overrides (`ATHENA_{ROUTING,LEARNING,CODING,GENERAL,COMPLEX}_MODEL`), and reasoning effort rules:
     - `gpt-6*` / `gpt-5*` on `/v1/chat/completions` require `reasoning_effort="none"` when function tools are attached.
     - For KG LangChain clients, use `build_kg_chat_model()` (`src/athena/kg/config.py`), which omits unsupported `temperature=0.0` on reasoning models.

3. **Policy Engine & Workspace Containment**
   - Every tool invocation passes through `ToolRegistry` and `PolicyEngine` (`src/athena/core/harness/policy.py`).
   - Default approval-required permissions: `EXECUTE`, `INSTALL`, `NETWORK`, `DELETE`.
   - All path arguments in Python tools and Tauri commands (`resolve_contained_path` in `app/src-tauri/src/commands.rs`) must resolve strictly inside `workspace_root` / `project_root`.

4. **Headless Engine NDJSON Protocol Contract**
   - `python -m athena.engine` reserves `stdout` strictly for NDJSON frames (`ready`, `event`, `response`) and redirects `sys.stdout = sys.stderr` at startup. Never `print()` to stdout inside engine-reachable code.
   - Adding or modifying an engine RPC method requires keeping both sides in sync:
     - Python: `src/athena/engine/protocol.py` (`EngineMethod`, serializers) and `src/athena/engine/stdio_server.py` (`_dispatch`)
     - Rust: `app/src-tauri/src/protocol.rs`, `app/src-tauri/src/engine.rs`, `app/src-tauri/src/commands.rs`, and `app/src-tauri/src/lib.rs` (`generate_handler!`)

5. **Linux Bubblewrap Sandbox**
   - `BwrapCommandBuilder` (`src/athena/sandbox/isolation.py`) runs code with `--unshare-pid`, `--die-with-parent`, `--clearenv`, and `--unshare-net` (unless `allow_network=True`).
   - Structured workspaces mount `paper/` and `project.toml`/`pyproject.toml` read-only and bind `source/`, `tests/`, `experiments/`, `outputs/`, `artifacts/`, and `environments/` writable under `/workspace`.
   - Note: requires `/usr/bin/bwrap` and Linux user namespaces.

6. **KG 9-Stage Ingestion Workflow & Current Storage Reality**
   - `build_ingestion_graph()` (`src/athena/kg/workflow/graph.py`) runs: `document_loader` -> `metadata_extractor` -> `reference_extractor` -> `entity_extractor` -> `relationship_extractor` -> `entity_resolver` -> conditional `human_merge_gate` (`interrupt()`) -> `citation_resolver` -> `evidence_validator` -> `graph_persister`.
   - **Important:** Although `docker/docker-compose.yml` and `src/athena/kg/storage/{neo4j,postgres,qdrant}_schema.py` exist, both `EngineKGBridge` and FastAPI `AppContainer` currently wire **`InMemoryKGStore`** (with `MemorySaver` checkpointing). `EngineKGBridge` persists snapshots to `<workspace>/kg_store.json`.

7. **Current Runtime Caveats**
   - `EngineServer` processes stdin requests sequentially (no token streaming or `cancel_run` yet).
   - `EngineKGBridge` executes async KG calls via `asyncio.run(...)` inside sync methods—safe in `EngineServer`, unsafe if called directly from an already-running event loop.
   - `AgentService._compile_project_graph()` rebuilds the registry, dispatcher, and supervisor `StateGraph` on each turn.
   - Keep `LANGSMITH_TRACING=false` when running offline or in tests to avoid network retry stalls.
   - `app/ui/index.html` still loads Tailwind CDN, Google Fonts, and Material Symbols over HTTPS (Cytoscape is vendored locally in `app/ui/vendor/`).
   - Do not commit or overwrite live project data under `athena_workspace/`.

---

## Development & Verification Commands

### Python Environment
```bash
# Install all extras (research, desktop, kg, dev)
.venv/bin/pip install -e ".[research,desktop,kg,dev]"
```

### Run Applications
```bash
# Headless NDJSON engine (used by Tauri shell)
.venv/bin/python -m athena.engine --workspace athena_workspace

# Legacy PySide6 desktop workbench
.venv/bin/python -m athena.desktop

# Learning Graph CLI
.venv/bin/python src/athena/cli.py

# FastAPI KG backend (port 8000)
.venv/bin/uvicorn athena.api.main:create_app --factory --reload --port 8000

# Backing services (Neo4j, Postgres, Qdrant, GROBID)
docker compose -f docker/docker-compose.yml up -d

# Svelte 5 KG frontend (port 5173, proxies /api -> :8000)
cd frontend && npm run dev

# Model & API benchmark
.venv/bin/python -m athena.core.harness.benchmark
```

### Tests & Checks
```bash
# Fast architecture boundary check
.venv/bin/pytest tests/unit/test_architecture_boundaries.py -v

# Unit, KG, graph, and evaluation tests (no network or bwrap required)
LANGSMITH_TRACING=false .venv/bin/pytest tests/unit tests/graph tests/evaluation tests/test_learning_graph.py -v

# Full Python suite (requires Linux user namespaces / bwrap for sandbox & integration tests)
LANGSMITH_TRACING=false .venv/bin/pytest -v

# Rust/Tauri tests (includes Python engine sidecar roundtrip E2E test)
cargo test --manifest-path app/src-tauri/Cargo.toml

# Svelte 5 type check & build
cd frontend && npm run check && npm run build
```

---

## Workspace Project Layout

Each project lives under `athena_workspace/projects/<project-id>/`:
- `project.toml` — project metadata
- `paper/` — imported PDFs
- `source/` — implementation modules (`PYTHONPATH=/workspace/source:/workspace` in `bwrap`)
- `tests/` — `pytest` verification suites
- `experiments/`, `environments/`, `artifacts/` — experiment scripts, local venvs, outputs
- `outputs/plots/` — generated PNG/SVG visualizations
- `outputs/checkpoints.sqlite` — LangGraph thread state & traces
- `outputs/evidence.sqlite` & `outputs/execution_<id>/` — immutable execution logs & artifacts

---

## Environment Variables (`.env.example`)

- **Core / LLM**: `OPENAI_API_KEY`, `OPENAI_MODEL` (or `ATHENA_MODEL`, default `gpt-6-luna`), `OPENAI_API_MODE` (`chat_completions` | `responses`), `OPENAI_REASONING_EFFORT`, `LANGSMITH_TRACING`
- **Per-workload overrides**: `ATHENA_ROUTING_MODEL`, `ATHENA_LEARNING_MODEL`, `ATHENA_CODING_MODEL`, `ATHENA_GENERAL_MODEL`, `ATHENA_COMPLEX_MODEL`
- **KG / Services**: `ATHENA_NEO4J_URI`, `ATHENA_NEO4J_USER`, `ATHENA_NEO4J_PASSWORD`, `ATHENA_POSTGRES_DSN`, `ATHENA_QDRANT_URL`, `ATHENA_GROBID_URL`, `ATHENA_USE_GROBID`, `ATHENA_KG_PDF_DIR`
- **Embeddings / Metadata**: `ATHENA_EMBEDDING_MODEL`, `ATHENA_EMBEDDING_DIMENSIONS`, `ATHENA_S2_API_KEY`, `ATHENA_CROSSREF_MAILTO`
- **Tauri Engine Discovery**: `ATHENA_PYTHON`, `ATHENA_WORKSPACE`
