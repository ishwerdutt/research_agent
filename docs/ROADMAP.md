# Athena — Future Engineering & Shipping Roadmap

This roadmap documents the current architectural bottlenecks observed across Athena's Python AI engine (`src/athena/`) and Rust/Tauri desktop shell (`app/`), along with a phased plan to evolve the project into a fast, offline-capable, distributable research workbench.

---

## Current Bottlenecks Audit

### 1. Perceived Latency & Synchronous Turn Execution
- **No token/progress streaming:** `OpenAIChatClient`, `OpenAIResponsesClient`, `HarnessRuntime`, and `AgentService` run synchronously per turn (`graph.invoke(...)`). Users see only coarse `EventBus` lifecycle milestones until the entire LangGraph run completes.
- **Single-request serial loop & no cancellation:** `EngineServer` (`src/athena/engine/stdio_server.py`) processes NDJSON stdin lines sequentially and has no `cancel_run` request or cancellation token to abort hung LLM calls or long `bwrap` runs.
- **Cold graph compilation per turn:** `AgentService._compile_project_graph()` rebuilds `ToolRegistry`, `ToolDispatcher`, and compiles the supervisor `StateGraph` on every `start_task()` and `resume_task()` call.
- **Offline tracing timeouts:** When `LANGSMITH_TRACING` is enabled in `.env` without network access, LangSmith multipart uploads stall test/engine runs with connection retries.

### 2. PDF Ingestion, Retrieval & Reader Performance
- **In-memory-only `PaperIndex`:** `AgentService.get_paper_index()` re-parses every PDF in `paper/` from scratch on first access and stores `BM25Retriever` chunks only in RAM—cold starts get slower as projects accumulate papers.
- **Lexical-only search & heuristic sectioning:** `PyMuPDFParser` (`src/athena/research/parser.py`) uses font-size/regex heuristics (`_NUMBERED_HEADING_RE`) and `BM25Retriever` performs lexical matching only—no hybrid dense embeddings, equation blocks, or table/figure extraction.
- **Heavy PDF transport to WebView:** `app/ui/main.js` currently fetches the full PDF via `read_project_file_base64` into `<iframe src="data:application/pdf;base64,...">`, which consumes excess memory on large papers and cannot jump programmatically to exact page bounding boxes when a citation chip is clicked.

### 3. Frontend Offline Reliability & Editor Ergonomics
- **External CDN dependencies:** `app/ui/index.html` currently loads `cdn.tailwindcss.com`, Google Fonts (`Geist`, `Geist Mono`, `Metrophobic`), and `Material Symbols Outlined` over HTTPS. Running offline degrades typography, icons, and uncached Tailwind utilities.
- **Textarea code editor & synthetic diff view:** `Coding Workspace` uses a plain `<textarea>` without syntax highlighting/line numbers and renders `ProposedFilePatch.content` directly instead of computing a true unified diff against the on-disk file.
- **No persisted chat thread history in UI:** LangGraph writes state to `outputs/checkpoints.sqlite`, but `EngineServer` does not yet expose `list_threads` / `get_thread_history`, so restarting the app or switching projects clears visible conversation history.

### 4. Coding Harness & Sandbox Ergonomics
- **Full-file replacement patches:** `ProposedFilePatch` (`src/athena/graph/coding/graph.py`) regenerates full file contents rather than targeted line edits/diffs, increasing token cost and risking accidental overwrites of manual edits.
- **Per-project sandbox environment isolation:** `SandboxEnvironmentResolver` (`src/athena/sandbox/environment.py`) falls back to the host/app virtualenv when `environments/default` is absent, coupling AI engine dependencies (`langgraph`, `pymupdf`) with project experiment dependencies.
- **Linux-only sandboxing:** `BwrapCommandBuilder` (`src/athena/sandbox/isolation.py`) requires `/usr/bin/bwrap` and Linux user namespaces (unavailable on macOS/Windows and blocked inside nested containers without userns).

### 5. Distribution & Packaging
- **Dev-only Python discovery:** `EngineLaunchConfig::discover()` (`app/src-tauri/src/engine.rs`) resolves `.venv/bin/python` and `src/` from the repository layout. End-user installers (`.rpm`, `.AppImage`, `.deb`) need a self-contained bundled Python runtime.
- **Split test & CI story:** Python (`pytest`) and Rust (`cargo test`) run separately with no automated build/smoke pipeline verifying the compiled desktop binary + bundled engine together.

---

## Phased Execution Plan

### Phase 1 — Responsiveness, Streaming & Persistence (High Impact, Low Risk)

1. **Token Streaming & Cancellation in `athena.engine`**
   - Add `EventType.TOKEN_DELTA` (or `STREAM_CHUNK`) in `src/athena/core/events/event_types.py` and streaming support in `OpenAIChatClient` / `OpenAIResponsesClient` for non-structured chat turns.
   - Move `EngineServer` request execution onto a worker thread/task pool keyed by `run_id`, and add a `cancel_run` NDJSON method so the UI Stop button aborts active LLM calls or kills active `bwrap` child process groups.
   - Cache compiled `StateGraph` instances per `(project_id, workspace_root)` inside `AgentService` instead of recompiling on every turn.

2. **Persistent Thread History & Searchable Evidence**
   - Expose `list_threads` and `get_thread_history` in `AgentService` / `athena.engine` reading from `outputs/checkpoints.sqlite`.
   - Expose `get_execution_detail(project_id, execution_id)` returning `stdout.log`, `stderr.log`, and `execution.json` so `Experiment Workspace` displays full logs and diffs on click.

3. **Persistent Paper Index (SQLite + FTS5)**
   - Persist `ResearchPaper`, `PaperPage`, `PaperSection`, and `DocumentChunk` keyed by file `sha256` inside `<project_root>/outputs/paper_index.sqlite` so opening a project with 10+ PDFs is instant and incremental.

---

### Phase 2 — Offline-Ready Frontend & Real Workbench Polish

1. **Bundle Frontend Assets Locally (Zero CDN Dependency)**
   - Add a lightweight `app/` Vite + TypeScript build (`npm run build` → `app/dist/`, pointed to by `tauri.conf.json` `frontendDist`) compiling Tailwind CSS locally and bundling `@fontsource` fonts + local icon SVGs/woff2.
   - Self-host **`pdf.js`** in `app/ui` so clicking `[section, p. X]` in **Athena Assistant**, **Research Workspace**, or **Knowledge Workspace** jumps directly to page `X` and highlights matched excerpts.
   - Replace the `<textarea>` in **Coding Workspace** with **CodeMirror 6** (lightweight, fast syntax highlighting + real unified diff view via `@codemirror/merge`).

2. **True Disk-vs-Patch Diffs & Knowledge Notes**
   - Add a Rust or Python `preview_patch_diff` command using `build_unified_diff` (`src/athena/sandbox/workspace.py`) so the `Proposed Change` banner shows exact `+/-` hunks against disk.
   - Persist user-created concept notes in **Knowledge Workspace** (e.g., `knowledge/*.md` or SQLite) instead of deriving the Knowledge tab solely from PDF sections.

---

### Phase 3 — Smarter AI Harness & Isolated Project Environments

1. **Diff-Based Editing & Faster Repair Loops**
   - Support search/replace or unified-diff patches alongside full-file creation in `src/athena/graph/coding/graph.py` so small bugfixes during the bounded repair loop don't regenerate entire files.
   - Add a configurable offline/local-first tracing guard (`ATHENA_DISABLE_TRACING=1` or explicit opt-in) so offline runs never hang on LangSmith retries.

2. **Managed Per-Project Python Environments**
   - Add an Environment Manager action in `athena.engine` + UI (`uv venv` / `pip` into `environments/default`) so users can install `torch`, `scipy`, or `matplotlib` per project without touching the bundled Athena AI runtime.
   - Mount project virtualenvs cleanly via `SandboxEnvironmentResolver`.

3. **Cross-Platform Sandbox Abstraction**
   - Extract a formal `SandboxBackend` interface in `src/athena/sandbox/` (and eventually mirror it in Rust if moving sandbox control host-side):
     - Linux: `BwrapBackend` (`/usr/bin/bwrap`)
     - Fallback / macOS / Windows: container backend (Docker/Podman) or explicitly gated local venv runner with clear UI warning badge.

---

### Phase 4 — Standalone Packaging & Release Automation

1. **Bundle Relocatable Python Runtime with Tauri**
   - Package a headless Python distribution (`python-build-standalone` + locked `uv` environment excluding `PySide6`) inside `app/src-tauri/resources/python-engine/`.
   - Update `EngineLaunchConfig::discover()` (`app/src-tauri/src/engine.rs`) to check bundled `resource_dir/python-engine` first in release builds, falling back to `.venv/bin/python` during development.

2. **Desktop Installers & CI Verification**
   - Build native Linux artifacts via Tauri (`tauri build` → `.AppImage`, `.rpm`, `.deb`), keeping `/usr/bin/bwrap` as a declared Linux runtime dependency/check on startup.
   - Add a CI pipeline running:
     - `pytest` unit/graph/engine contract tests (with `LANGSMITH_TRACING=false`)
     - `cargo test --manifest-path app/src-tauri/Cargo.toml`
     - `cargo build --release` smoke test verifying the `ready` NDJSON handshake from the packaged sidecar.
