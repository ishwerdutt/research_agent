# Athena — Comprehensive Engineering, Scientific & Frontend Audit

> **Status:** Living audit document (maintained across remediation waves)
> **Date:** 2026-12-23 · **Branch:** `feat/webapp`
> **Perspectives:** Senior Research Scientist (NLP / IR / Verification / Reproducibility) · Senior Systems & Security Engineer · Senior Frontend Developer & UX/A11y Engineer
> **Test Baseline (prior to remediation):** 110/110 Python unit/graph/KG/eval tests + 9/9 real-`bwrap` sandbox/integration tests + 3/3 Rust/Tauri tests + Svelte 5 `svelte-check` / `vite build` (0 errors, 0 warnings).

---

## Executive Summary

Four parallel read-only specialist audits inspected the entire repository (`core/`, `graph/`, `tools/`, `sandbox/`, `verification/`, `memory/`, `visualization/`, `research/`, `kg/`, `tests/evaluation/`, `api/`, `engine/`, `desktop/`, `app/src-tauri/`, `app/ui/`, `docker/`, and `frontend/`).

While Athena's core architecture and happy-path tests are genuinely functional (real `gpt-6-luna` calls, real `bwrap` isolation, real PyMuPDF + BM25, real 569-node / 1,353-edge KG), the deep audit uncovered **15 P0 critical defects**, **35+ P1 high-severity scientific/reliability/UX bugs**, and substantial P2/P3 improvement opportunities across security containment, scientific validity, concurrency, schema parity, and frontend research ergonomics.

### Audit Coverage & Severity Key

| Severity | Meaning |
|---|---|
| **P0** | Critical security/containment hole, data loss/corruption, verification bypass, or completely broken user flow |
| **P1** | Major scientific accuracy/rigor flaw, race condition, memory/FD leak, contract mismatch, or severe UX bug |
| **P2** | Important algorithmic, research-workflow, performance, or architectural improvement |
| **P3** | Accessibility, contrast, keyboard navigation, responsive layout, hygiene, and polish |

| Subagent Scope | Directories Inspected |
|---|---|
| **1. Core Harness & Verification** | `src/athena/{core,graph,tools,sandbox,verification,memory,visualization}/`, `config.py`, `cli.py`, `agent_service.py` |
| **2. Research, KG & IR** | `src/athena/{research,kg}/`, `tests/evaluation/` |
| **3. Backend, Engine & Tauri** | `src/athena/{api,engine,desktop}/`, `app/{src-tauri,ui}/`, `docker/`, `pyproject.toml`, `.env.example` |
| **4. Svelte 5 Frontend & UX** | `frontend/` (config, CSS, API clients, `App.svelte`, all 16 components) |

---

## 0. Verification of Prior Fixes (Issues #1–#19)

| Area | Prior Fix Status | Residual Defect Found |
|---|---|---|
| `ArtifactCollector` excludes `execution_*` & `*.sqlite*` (#1) | Verified, **gap** | Follows symlinks outside workspace (P0-2); `part.startswith("execution_")` too broad (P2). |
| `athena_workspace/` untracked (#2) | Verified | Local files preserved. |
| `worker.py` early `awaiting_review`, task cleanup, `logger.exception` (#3) | Verified, **gaps** | `snapshot` terminal events cause infinite SSE reconnect (P0-13); `parser_warnings` omitted from `JobStatusResponse` & `awaiting_review`/`snapshot` frames; `_subscribers` leaks empty keys; `progress_pct` can regress. |
| Atomic `kg_store.json` snapshot & `reviews.py` 409 (#4, #9) | Verified, **gaps** | Unsynchronized `to_thread` dict iteration + cross-process race (P1); `metadata_cache` & `jobs` dropped on save; `skipped` count ignored + dangling edges on partial load; `reviews.py` mutates `decision` *before* checking `worker.resume()`. |
| CORS origins (#5) | Verified | Narrowed to local Vite ports; still no FastAPI auth or global security headers (P1). |
| `write_project_file` / PDF upload / `files/raw` guardrails (#6) | **Partial** | Missing in Tauri Rust `commands.rs` (P0-11) & PySide6; `files/raw` denylist misses `.svgz`/`.xht`/`.xsl`/`.xslt`/`.mhtml` (P1); `download_paper_pdf` lacks containment + `nosniff` (P0-12); `ingest-kg` reads PDF unbounded. |
| `App.svelte` lazy-loading (#7) | Verified, **gap** | Initial chunk 139.84 kB; missing `{:catch}` blocks on `{#await}` loaders. |
| `max_chunks` & `on_chunk_progress` (#8) | Verified, **gaps** | `max_chunks` truncates persisted BM25 index (not just LLM extraction) (P1); `on_chunk_progress` can emit out of order; `EngineKGBridge` skips both `on_chunk_progress` and `parser_warnings`. |
| `AgentService` graph cache (#11) | Verified, **gaps** | No lock, shared unbounded `TraceCollector` mixes traces across runs, `SqliteSaver` FD leaked on invalidation, cache ignores config changes (P1). |
| `mode_hint` & UI context (#12) | Verified, **bug** | Stale `route`/`error`/`approved_call_ids`/`budget`/`repair_count` persist across `thread_id` reuse (P0-4). |
| `parser_warnings` surfacing (#13) | Verified, **gaps** | Missing from `JobStatusResponse`, `awaiting_review`, `EngineKGBridge`, and `Sync Project Paper` only toasts `warns[0]`. |
| Honest `/workbench/status` & `refreshKg()` errors (#14) | Verified, **minor** | Lazy-instantiates `AgentService`/`OpenAIModelClient` just to read config; `_tcp_reachable` doesn't catch `ValueError` on malformed port. |
| `InMemoryKGStore.search_passages` Okapi BM25 (#15) | Verified, **gaps** | 1-char scientific queries return arbitrary chunks with `score=1.0`; `normalize_entity_name` strips math/Greek/decimals/versions (P1). |
| `MENTIONS` toggle (#16) | **Bug** | Conflicts with second independent `showMentions` checkbox inside `KnowledgeGraph.svelte` (P1). |
| `Sync Project Paper` / `ingest-kg` (#17) | **Bug** | Permanently locks `syncingKg = true` on deduplicated papers (P0-13); generates new `uuid4()` instead of reusing `matched.document_id`; `EngineKGBridge` omits `sha256` so dedup misses engine-ingested papers. |
| `BottomPanel` Sandbox tab (#18) | Verified, **gap** | `Execution Logs` & `Agent Activity` still duplicate the same array; `Artifacts` non-clickable. |
| `ExplorerPanel` Synthesize with AI (#19) | Verified | Raw markdown/citations still unrendered (P2). |

---

## 1. P0 — Critical Bugs, Security Holes & Integrity Failures

### Core, Sandbox & Verification

- [x] **P0-1: Writable `outputs/` and `environments/` bind-mounts break `EvidenceStore` immutability and sandbox containment** *(Fixed: `environments/` read-only, existing `execution_*` read-only, `evidence.sqlite*`/`checkpoints.sqlite*` masked to `/dev/null` in `isolation.py`)*
  - *Location:* `src/athena/sandbox/isolation.py:91-101` (`BwrapCommandBuilder._append_workspace_mounts`)
  - *Root cause:* In structured workspaces, `outputs/` (holding `evidence.sqlite`, `checkpoints.sqlite`, immutable `execution_<id>/` bundles) and `environments/` (mounted at `/venv`) are mounted read-write inside `bwrap`.
  - *Impact:* Untrusted code can delete/forge historical evidence, corrupt LangGraph checkpoints, or backdoor `/venv` for future runs.
  - *Fix:* Mount `environments/` read-only at runtime; give each sandbox run an isolated scratch output dir (`outputs/_run_<id>/`) and mount `evidence.sqlite`, `checkpoints.sqlite`, and past `execution_*` bundles inaccessible or read-only.

- [x] **P0-2: Symlink escape in `ArtifactCollector` reads and hashes host files outside workspace** *(Fixed: `is_symlink()` + `resolve().is_relative_to(resolved_root)` in `artifacts.py` and `evidence.py`)*
  - *Location:* `src/athena/sandbox/artifacts.py:57-62, 78-94`; related `src/athena/memory/evidence.py:123`
  - *Root cause:* Checks `entry.is_file()` without rejecting symlinks or checking `entry.resolve().is_relative_to(resolved_root)`.
  - *Impact:* A symlink created by sandboxed code to `~/.ssh/id_rsa` or `.env` gets hashed/collected; intra-workspace symlinks can copy `paper/` or `checkpoints.sqlite` into evidence bundles.
  - *Fix:* Skip `entry.is_symlink()` and enforce `entry.resolve().is_relative_to(resolved_root)` in both `ArtifactCollector` and `EvidenceStore.save()`.

- [x] **P0-3: Unrestricted pytest `extra_args` + writable JUnit XML allow verification tampering & host file read** *(Fixed: flag allowlist including `-rP`, `--junitxml` placed last, `--` before paths, `O_NOFOLLOW` + 5 MiB cap in `pytest_runner.py` & `runner.py`)*
  - *Location:* `src/athena/verification/pytest_runner.py:30-51`, `src/athena/sandbox/runner.py:155-160`, `src/athena/tools/execution/runner_tools.py:42`
  - *Root cause:* `--junitxml` writes to sandbox-writable `outputs/_junit_<id>.xml`; `extra_args` is appended *after* `--junitxml` (and before `*target_args` without `--`); host read `junit_host_path.read_text()` doesn't reject symlinks or cap file size.
  - *Impact:* Flags like `--junitxml`, `-p`, `-c`, `-k nonexistent` can forge/override verification; replacing `_junit_*.xml` with a symlink reads host files or OOMs the host.
  - *Fix:* Allowlist safe pytest flags, insert `--` before target paths, place `--junitxml` *last* in a run-scoped dir, reject symlinks (`O_NOFOLLOW`), and cap XML size.

- [x] **P0-4: Multi-turn state poisoning on `thread_id` reuse in `AgentService`** *(Fixed: explicit per-turn field reset in `AgentService.start_task()`)*
  - *Location:* `src/athena/desktop/services/agent_service.py:199-219`, `src/athena/graph/supervisor.py:106-114`, `src/athena/graph/routing.py:77`
  - *Root cause:* `start_task()` never resets per-turn state fields on checkpointed threads.
  - *Impact:* Prior `error` forces all future turns into `general_node`; prior `mode_hint` sticks `state["route"]` forever; prior `approved_call_ids` (`write_r0_0`, `pytest_r0`) can auto-approve future tool calls; prior `repair_count`/`budget` block future turns; prior `verification_report` mints fake `EvidenceRecord`s on non-coding turns; reducer lists accumulate across turns.
  - *Fix:* Explicitly reset per-turn fields in `initial_state` at the start of each new `start_task()` (keep only intentional multi-turn history like `messages`).

- [x] **P0-5: Zero-test / all-skipped runs pass verification and mark all claims verified** *(Fixed: `passed > 0` required in `report.py`, summary-line stdout parser, nested `<testsuite>`, `xfailed`/`xpassed` handling)*
  - *Location:* `src/athena/verification/report.py:209-221` (`build_verification_report`)
  - *Root cause:* `success = execution.exit_code == 0 and not execution.timed_out and combined_failed == 0` does not require `passed > 0`.
  - *Impact:* `@pytest.mark.skip`-only or empty test suites mark every claim in `verified_claims` as verified.
  - *Fix:* Require `total > 0 and passed > 0` (and distinguish `skipped` / `inconclusive` explicitly).

- [x] **P0-6: Incomplete sandbox env blocklist & unstructured `.env` masking** *(Fixed: strict `_ALLOWED_ENV_KEYS` allowlist, `--unshare-ipc`/`--unshare-uts`/`--new-session`, recursive `.env*` & `.git/config` masking in `isolation.py`)*
  - *Location:* `src/athena/sandbox/isolation.py:12, 107-109, 129-132`
  - *Root cause:* `_BLOCKED_ENV_KEYS` only blocks `LD_PRELOAD`, `LD_LIBRARY_PATH`, `PYTHONPATH` — omitting `LD_AUDIT`, `LD_DEBUG`, `PYTHONSTARTUP`, `PYTHONHOME`, `PYTHONUSERBASE`, `PYTHONINSPECT`, `PATH`, `BASH_ENV`, `ENV`, `MPLCONFIGDIR`. Unstructured workspaces mask only root `.env` (not `.env.local`, nested `**/.env`, `.git/config`).
  - *Fix:* Replace blocklist with a strict allowlist and mask `.env*` / `.git/config` recursively (or prefer structured mounts only).

- [x] **P0-7: Patch path normalization silently strips traversal/dotfiles & write tools don't protect `paper/`/`outputs/*.sqlite`** *(Fixed: strict rejection in `coding/graph.py` and `_ensure_writable_workspace_path` in `file_tools.py`)*
  - *Location:* `src/athena/graph/coding/graph.py:76-97, 485-505`, `src/athena/tools/workspace/file_tools.py:208-228, 254-275`
  - *Root cause:* `raw_path.strip().lstrip("./")` silently rewrites `../evil.py` → `source/evil.py`, `.env` → `env`, `/etc/passwd` → `etc/passwd` instead of rejecting. Tool-level writes do not enforce editable directory boundaries.
  - *Fix:* Reject absolute paths, `..` segments, and hidden/protected paths with `PolicyDeniedError`; enforce `source/`/`tests/`/`experiments/` allowlist at the tool layer.

### Research & Knowledge Graph

- [x] **P0-8: `EvidenceValidator` token-overlap fallback passes negated, numerically corrupted, short, and stitched quotes** *(Fixed: `-\n -> ""`, NFKC/soft-hyphen norm, sign/number/unit preservation, negation polarity & local window check, stricter `is_inferred` threshold)*
  - *Location:* `src/athena/kg/validation/evidence_validator.py:10, 13-27, 155-165`
  - *Root cause:* Strips `%`, `+`, `−`, `<`, `>`, `.`, `=` and drops tokens `len <= 2` (`95`, `10`, `80`, `ms`, `GB`, `p`, `32`). No negation check, no stop-word exclusion, no minimum content-token length, no locality window, no duplicate-token penalty, and no check that `source_entity`/`target_entity` appear in the quote.
  - *Impact:* `"BERT is better than RoBERTa"` passes against `"BERT is not better than RoBERTa"` at 100%; `"−3.2% drop"` passes against `"+3.2% gain"`; `"80 ms"` passes against `"80 s"`; trimming leading `"not "` passes exact substring match.
  - *Fix:* Preserve signs/operators/decimals/units, enforce negation-window equality, require ≥4 content tokens (excluding stop words) within a bounded contiguous span, penalize duplicate-token inflation, verify endpoint mentions, and validate `MENTIONS`/`CITES` spans.

- [x] **P0-9: `_infer_reference_title` splits on author initials & poisons citation resolution/cache** *(Fixed: initial-aware split & strict bibliography check in `pipeline_loader.py`; call-local `httpx.AsyncClient`, polite `mailto`, URL-encoded DOIs, title similarity gating in `citation_resolver.py`)*
  - *Location:* `src/athena/kg/parsing/pipeline_loader.py:73-79`
  - *Root cause:* `re.split(r"(?:et al\.\s+|\.\s+)", raw_text)` turns `"[1] A. Vaswani, N. Shazeer. Attention Is All You Need. NeurIPS 2017."` into title `"Vaswani, N"`. Paired with `CitationResolver` accepting top-1 S2/Crossref hits without similarity checks (`citation_resolver.py:173-198, 231-239, 276-286`), garbage titles permanently poison `metadata_cache` and create bogus `PaperNode` stubs.
  - *Fix:* Parse author initials properly (ignore single-letter initials followed by `.`), require title/year/author similarity before accepting external metadata, and add cache TTL.

- [ ] **P0-10: Neo4j `find_exact_or_alias` & `find_paper` compare normalized stripped strings against raw punctuated properties** *(Partial: queries now use `coalesce(normalized_name/normalized_title, ...)`; transactional stub-ID reuse in `Neo4jKGRepository.persist_ingestion` remains open for Neo4j activation)*
  - *Location:* `src/athena/kg/storage/repositories.py:382-389, 415`
  - *Root cause:* `toLower(e.canonical_name) IN $names` fails for hyphenated/punctuated names (`"Retrieval-Augmented Generation"` vs `"retrieval augmented generation"`). Also `persist_ingestion` lacks transactional stub-ID reuse (violating `paper_doi_unique`).
  - *Fix:* Persist indexed `normalized_name` / `normalized_title` / lowercase `doi` properties and query those inside a transaction.

### Backend, Engine & Tauri Shell

- [ ] **P0-11: Tauri Rust shell trusts arbitrary `project_root` with unrestricted writes, `csp: null`, and remote Tailwind CDN** *(Partial: editable-dir allowlist, 50 MiB/`%PDF-`/symlink refusal, symlink-safe `collect_tree`, and strict CSP shipped; server-side `project_id -> project_root` lookup and local Tailwind bundling remain open)*
  - *Location:* `app/src-tauri/src/commands.rs:29-56, 193-216, 249-289`; `app/src-tauri/tauri.conf.json:10, 22`; `app/ui/index.html:7`
  - *Root cause:* All 5 filesystem IPC commands accept `project_root: String` directly from WebView without verifying containment under `workspace_base_dir/projects/`. `write_project_file` has no editable-dir allowlist; `save_uploaded_paper` has no size/magic check or symlink refusal. Combined with `"withGlobalTauri": true`, `"csp": null`, and unpinned Tailwind CDN without SRI, WebView XSS or CDN compromise grants full host file R/W.
  - *Fix:* Resolve project roots server-side from `project_id`, enforce editable-dir allowlist + `%PDF-` + size limits + symlink refusal, configure strict CSP, and vendor/compile Tailwind locally.

- [x] **P0-12: Arbitrary local file read via `GET /api/v1/papers/{document_id}/pdf` + unvalidated `EngineKGBridge` `pdf_path`** *(Fixed: containment + `nosniff` in `papers.py`, workspace containment in `stdio_server.py`, PDF magic + `sha256` + failure status in `kg_bridge.py`)*
  - *Location:* `src/athena/engine/stdio_server.py:295-302`, `src/athena/engine/kg_bridge.py:61-80`, `src/athena/api/routes/papers.py:113-124`
  - *Root cause:* `kg_ingest_paper` stores arbitrary `pdf_path` verbatim in `kg_store.json`; `download_paper_pdf` serves `Path(doc["storage_path"])` without `is_relative_to(container.pdf_dir.resolve())` or `X-Content-Type-Options: nosniff`. Also `EngineServer._dispatch("ingest_paper")` copies non-PDFs into `project/paper/` before validating.
  - *Fix:* Validate containment + `%PDF-` + size before copying/storing; enforce `pdf_dir`/workspace containment + `nosniff` on `download_paper_pdf`.

### Frontend & Interactive Flows

- [x] **P0-13: `Sync Project Paper` permanently locks `syncingKg = true` & infinite SSE reconnect on terminal `snapshot`** *(Fixed in `App.svelte`, `UploadModal.svelte`, and `worker.py`)*
  - *Location:* `frontend/src/App.svelte:515-555, 945`; `frontend/src/lib/components/UploadModal.svelte:48-75`; `src/athena/api/worker.py:218-226`
  - *Root cause:*
    1. `syncActivePaperToKg()` returns early on `if (res.deduplicated)` without resetting `syncingKg = false` (no `finally`).
    2. Neither `App.svelte` nor `UploadModal.svelte` handles `ev.event === 'snapshot'` with terminal status (`completed` / `failed`), causing native `EventSource` to auto-reconnect forever while UI spinners hang.
  - *Fix:* Reset `syncingKg` cleanly (and handle in-flight/interrupted deduplicated jobs); handle terminal `snapshot` states by closing `EventSource` and completing UI state; add `onerror` + `onDestroy` cleanup.

- [x] **P0-14: Cross-store `docId` mismatch breaks KG "Jump to page" and displays wrong-paper PDF & highlights** *(Fixed via explicit `readerSource`, `selectKgPaper`, and matched highlights in `App.svelte`)*
  - *Location:* `frontend/src/App.svelte:124-133, 860-870, 990-994`; `src/athena/api/routes/workbench.py:343`
  - *Root cause:* `readerPdfUrl` prioritizes `activeProjectPaper` over `activeKgDocId` (and checks a dead `screen === 'knowledge'` branch). Jumping from a KG citation opens the **project paper's PDF** at the KG paper's page number. Conversely, reading a project paper displays `kgHighlights` belonging to an unrelated `activeKgDocId`.
  - *Fix:* Track explicit `readerSource: { kind: 'project'; paper: ProjectPaper } | { kind: 'kg'; docId: string } | null`, link project papers ↔ KG docs via SHA-256, and call `selectKgPaper(docId)` when jumping.

- [x] **P0-15: Learning comprehension check (`awaiting_answer`) wraps answer in `{ answer: ans }`, breaking `"skip"` and evaluator** *(Fixed on both frontend and `learning/graph.py`)*
  - *Location:* `frontend/src/App.svelte:1030`; `src/athena/graph/learning/graph.py:25, 210-227`
  - *Root cause:* Frontend calls `resumeAssistant({ answer: ans })`; backend runs `str(user_answer).strip()`, yielding `"{'answer': 'skip'}"` — `_SKIP_COMMANDS` never matches and the LLM grades a Python dict literal string.
  - *Fix:* Extract `user_answer["answer"]` when `isinstance(user_answer, dict)` in `learning/graph.py` AND send plain string `ans` from `App.svelte`.

---

## 2. P1 — High-Severity Scientific, Reliability, Concurrency & UX Defects

### Core Harness, Verification & Visualization
- **Graph cache concurrency, trace corruption & FD leak** (`agent_service.py:67, 154, 242-274`; `runtime.py:100, 379`): no lock, shared unbounded `TraceCollector` interleaves concurrent run traces, `SqliteSaver` connection never closed on invalidation, config changes ignored, `self._model_client` unused.
- **Fabricated provenance in `_persist_verification_evidence`** (`agent_service.py:318-323, 356-393`): calls `ArtifactCollector().collect(root, {})` with empty baseline (re-copies *all* existing workspace files into every new bundle) and constructs a synthetic `ExecutionResult(command=["pytest"], duration_seconds=0.0)`, discarding real test cases and claims.
- **`EvidenceStore` leaks SQLite connections & writes non-atomically** (`memory/evidence.py:54-57, 102-196`): `with sqlite3.connect(...)` never closes connections; creates bundle dir before DB `INSERT` (orphaned dir blocks retries); stores absolute host paths; ignores `timed_out` when `report is None`; never verifies SHA-256 on read.
- **Learning budget guaranteed to fail & drops paper context** (`config.py:36, 55`; `routing.py:31-35`; `learning/graph.py:54, 95, 107-164, 219-254, 307-330`): `max_model_calls=12` < 15 minimum for a 4-concept happy path; no `ModelError` catch; `steps[0]` unguarded; drops `paper_excerpts`/`citations`; conflates skipped/exhausted concepts with mastered; imports legacy `src/athena/schemas.py`.
- **Import-time `ChatOpenAI` instantiation** (`graph/__init__.py:10`; `graph/legacy.py:430`; `cli.py:12`): importing `athena.graph` executes `build_learning_graph()` at module import time.
- **Verification parsing bugs** (`verification/report.py:64, 77, 141-151, 180-198`): `_parse_stdout_counts` runs `.search()` over entire stdout (printed `"1 error"` corrupts counts); `parse_junit_xml` skips nested `<testsuite>` and uses stdlib `ET.fromstring` on untrusted XML; `parse_json_report` treats `xfailed`/`xpassed` as `passed`.
- **Numerical verification bugs & dead helper** (`verification/numerical.py:23-30, 107-148`): `assert_allclose` allows `NaN` tolerances & rejects `complex`; `infer_shape` treats `str`/`bytes`/`dict` as scalars; `render_numerical_test_helpers()` crashes on `ndarray`, treats `bool` as numeric, and is never wired into `coding/graph.py`.
- **`RLIMIT_AS` breaks NumPy/OpenBLAS in `bwrap`** (`sandbox/runner.py:40-48, 117, 160`): 1536 MB `RLIMIT_AS` without `OPENBLAS_NUM_THREADS=1`/`OMP_NUM_THREADS=1`; missing `RLIMIT_FSIZE`/`RLIMIT_NPROC`/`RLIMIT_NOFILE`; `RLIMIT_CPU` counts thread CPU seconds.
- **`general_node` drops history, budget fields, artifacts, citations & approval interrupts** (`graph/supervisor.py:141-177`; partial budget in `coding/graph.py:466-474`).
- **Context assembly & token accounting flaws** (`core/harness/context.py:15-19, 63-128, 183-199, 233-275`; `runtime.py:153-195, 264-273, 313-325`): unescaped `</retrieved_paper_excerpts>` XML breakout; `4 chars/token` underestimates code/LaTeX/JSON ~2.5×; omits tool-schema tokens; orphaned `assistant.tool_calls` left after budget halt/truncation; `_format_list_section` breaks on first oversized item.
- **Truncated outputs silently accepted** (`runtime.py:153-195`; `openai_responses.py:219, 249`): `finish_reason="length"` and Responses `status="incomplete"` ignored.
- **Retry multiplication (`3×3 = 9`)** (`openai_chat.py:66`; `openai_responses.py:132`): OpenAI SDK `max_retries=2` stacks with `call_with_retries(..., max_retries=2)`.
- **SVG XML corruption, broken cycle layers, Mermaid escaping, pyplot thread-safety** (`visualization/diagrams.py:79-80, 132-135, 212-215`; `plotting.py:147, 191`): truncates *after* `html.escape()`; `layers.setdefault` is a no-op on pre-populated dict (cycles collapse to layer 0); unescaped Mermaid HTML/backticks; `weights[0]` `IndexError`; global `plt.subplots()`.
- **Coding graph replay & environment escape** (`coding/graph.py:435-445, 485-513`; `sandbox/environment.py:36-38`): duplicate `APPROVAL_REQUIRED` event on resume; writes files before verifying `pytest_tool` exists; `environment_name="../outputs"` escapes `environments/`.

### Research Parsing, KG, Resolution & Evaluation
- **BM25 scientific tokenization & 1-char query bug** (`kg/storage/repositories.py:188-262`; `research/retrieval.py:18-23`): 1-char queries (`"Q"`, `"p"`, `"k"`) return arbitrary chunks at `score=1.0`; `normalize_entity_name` destroys Greek letters, math operators, decimals (`1.5`), and versions (`GPT-4`→`gpt`, `β-VAE`→`vae`, `C++`→`c`, `François`→`fran ois`); `BM25Retriever` docstring falsely claims math-symbol preservation.
- **`max_chunks` truncates persisted BM25 tail index** (`kg/workflow/graph.py:100-104, 423`): drops Experiments/Results/Conclusion from both extraction *and* retrieval; runs before `is_extractable_chunk()`.
- **Out-of-order `on_chunk_progress` & non-monotonic `progress_pct`** (`extractors.py:113-116`; `worker.py:193`).
- **Snapshot drops `metadata_cache` & `jobs`, ignores `skipped`, lacks cross-process lock** (`kg/storage/snapshot.py:48-129`; `dependencies.py:45`).
- **PDF parsing & chunking quality** (`research/parser.py`, `research/chunking.py`): raw content-stream order breaks 2-column papers; kerning/ligatures/super-subscripts lost; no running header/footer stripping; dead `is_bold_short` regex misses bold unnumbered headings; `_NUMBERED_HEADING_RE` false-matches `"2024 Benchmark Results"`; no `find_tables()` or scanned-PDF warning; hard page boundaries sever cross-page sentences; headings stripped from `chunk.text`; raw char overlap cuts mid-word.
- **GROBID & fallback citation bugs** (`grobid_client.py:37-40, 122, 143-161`; `pipeline_loader.py:16-18, 25-49, 60-61, 86, 114-157`): `<ref target="#b0 #b1">` unsplit; misses `<note>`/`<table>`/`<figure>` citations, `<orgName>`, `arXiv` IDs; fallback grabs first 4-digit year on page 1, treats `"Reference Model"` as bibliography, misses author-year & `[1-4]` ranges, splits sentences on `et al.`/`Fig.`; `_locate_page_for_snippet` drops `<=4`-char tokens (`BM25`, `RAG`, `BERT`, `DPR`).
- **Extraction leaks & failure modes** (`kg/workflow/graph.py:168-188, 374-391`; `extractors.py:20, 52-55, 72-82, 144-155`): entities matched by `(page, section)` instead of `source_chunk_id` (cross-chunk leakage); zero grounding check on extracted entities; no `result is None` check or `return_exceptions=True` (1 malformed chunk restarts entire paper 3×); `is_extractable_chunk` drops `"Cross-References"`; `entity_resolver` node lacks `retry_policy`.
- **Schema & prompt gaps** (`kg/schemas.py:16-45`; `extraction/prompts.py:3-51`): missing `Metric`, `Task`, `Model`, `Hyperparameter`, `Theorem`/`Proof`, `Equation`, `Baseline`/`Ablation`, `OUTPERFORMS`, `TRAINED_ON`, `MEASURED_BY`, `AFFILIATED_WITH`, numeric qualifiers; prompts request deterministic edges (`CITES`, `MENTIONS`, `AUTHORED_BY`) and lack untrusted-data fencing.
- **Entity & citation resolution bugs** (`normalizer.py`, `entity_resolver.py`, `citation_resolver.py`): `_is_subsequence` produces bogus aliases (`"model in the training loop"` → `ML`); global `acronym_map` overwrites collisions & scans References; `name_to_entity_id` drops `entity_type`; `researcher:` IDs collide on homonyms; order-dependent non-union-find `_dedupe_in_batch`; shared `httpx.AsyncClient` race closing client mid-flight (`citation_resolver.py:432-443`); no 429 retry/backoff, missing `mailto` on Crossref title search, unencoded DOIs, concurrent stub-paper duplicates.
- **`EvidenceValidator` hyphen-wrap bug & unvalidated edge types** (`evidence_validator.py:9, 15`; `graph.py:374-415`): replaces `-\n` with `"-"` instead of `""`, falsely rejecting `"transformer"` against `"trans-\nformer"`; `is_inferred=True` shares `0.45` threshold.
- **`ContextualExplainer` encourages hallucinated titles** (`kg/intelligence/explainer.py:16, 110-128`): prompt requires `[Paper Title, p. 3]` while `facts_text` omits paper title, confidence, and `is_inferred`; zero post-generation citation check or LLM error fallback.
- **Evaluation metrics flawed** (`kg/evaluation/metrics.py:39-48, 60-144`; `runner.py:138-150`): `evaluate_citations` is recall-only; `duplicate_detection_accuracy` rewards over-merging everything into 1 node (`1.0`); vacuous `1.0` defaults on empty sets; `evaluate_retrieval_mrr` ignores span/chunk (page-only); synthetic 1-page golden corpus tests plumbing only.
- **Neo4j parity gaps** (`repositories.py:424-509`; `neo4j_schema.py`): no transaction, stub-ID reuse, `metadata_json` parsing, `depth`/type filters, or `search_passages`/`find_shortest_path`.

### Backend, Engine & Security
- **Split-brain `EngineKGBridge` vs `AppContainer.store` in FastAPI** (`api/dependencies.py:92-100`; `agent_service.py:74-84`): assistant KG tools instantiate a *second* `InMemoryKGStore` and overwrite each other's `kg_store.json`.
- **Cross-paper edges rewritten into self-loops & dropped on reload** (`kg/storage/repositories.py:131-135`): `edge.target_id.startswith("paper:")` rewrites cited ingested papers to the citing paper's ID; `model_copy(update=...)` bypasses validator until reload silently drops them.
- **Thread-safety & lost-update races in `save_kg_snapshot`** (`api/worker.py:157-161`; `snapshot.py:99-127`): iterates live dicts in `asyncio.to_thread` with no lock; concurrent writes race on `os.replace`; snapshot failure flips already-completed job to `"failed"`.
- **Symlink loop / host directory leak in tree collectors** (`api/routes/workbench.py:139-159`; `app/src-tauri/src/commands.rs:58-95`; `desktop/panels/project_explorer.py:95-106`).
- **Active-content inline serving bypass in `files/raw`** (`api/routes/workbench.py:39, 422-442`): denylist misses `.svgz`, `.xht`, `.xsl`, `.xslt`, `.mhtml` (all served `inline`); also serves `*.sqlite`.
- **HITL merge mutation before `resume()` validation + ghost merges + `EngineKGBridge` validation gaps** (`api/routes/reviews.py:38-52`; `worker.py:72-93`; `kg_bridge.py:92-119`).
- **No auth or global security headers on FastAPI** (`api/main.py:25-52`).

### Frontend & UX
- **`EventSource` leaks, missing `onerror`, Escape bypass & stale modal state** (`App.svelte:269-274, 532-555, 1084-1105, 1123-1134`; `UploadModal.svelte:18-23, 47-75`): Escape closes `UploadModal` without calling `closeModal()`, leaving SSE running; reopening retains stale file/progress; `MergeReviewModal.onResolved` uses blind `setTimeout(400)`.
- **`PdfReader` PDF.js leaks, concurrent render race & blurry non-HiDPI canvas** (`PdfReader.svelte:48-89, 107-120`): never calls `task.destroy()` / `doc.destroy()` / `renderTask.cancel()`; doesn't clear/reset page on URL switch; no `window.devicePixelRatio` scaling.
- **Dual conflicting `MENTIONS` toggles & Cytoscape layout thrashing** (`App.svelte:100, 949-955`; `KnowledgeGraph.svelte:64, 66, 162-239, 313`): full `cy.elements().remove(); cy.add(...); cy.layout().run(); cy.fit()` on every toggle/expand; no `ResizeObserver`; no background-tap deselection; `dbltap` fires `tap` twice; `handleFindPath` doesn't merge returned nodes/edges; isolated search hits dropped; dead `activeRelTypes`; backend `entity_types` AND-filter returns 0 edges for single-type clicks (`repositories.py:301-309`).
- **Async race conditions & missing `try/catch`** (`App.svelte:336-365, 413-447, 579-697`; `MergeReviewModal.svelte:15-22`; `ExperimentsView.svelte:23-35`; `ResearchView.svelte:19-30`): rapid switching lets stale responses overwrite state; `onCopyCode` fakes success toast without awaiting clipboard.
- **TypeScript / API contract mismatches**:
  - `workbench.ts:87-89`: expects `passed_tests`/`failed_tests`/`total_tests`, backend sends `passed`/`failed`/`total`.
  - `client.ts:193-196`: `findPath()` types `has_more`/`next_cursor` which backend omits.
  - `client.ts:143`: untyped `streamJob` callback (hid P0-13).
  - `client.ts:118-124, 130, 132`: raw error JSON text; unencoded `docId`.
  - Missing fields on `PaperSummary` (`parser_warnings`, `error_message`), `KGNodeDTO`, `KGEdgeDTO`, discriminated `interrupt_payload`, and read-only dir indicator on `WorkspaceFileNode`.

---

## 3. P2 — Important Improvements (Research Scientist & Frontend Dev)

### Backend, Engine, Packaging & Desktop
- Unbounded `_PROJECT_LOCKS` leak + missing locks across `upload`/`search`/`write`/`ingest-kg` + silent PDF filename overwrite race (`workbench.py`).
- `ingest-kg` generates new `uuid4()` instead of reusing `matched.document_id`; `EngineKGBridge` omits `sha256` (breaks dedup), `parser_warnings`, and failure status updates; `persist_ingestion` overwrites existing stub metadata wholesale.
- Blocking sync disk/PDF/SQLite I/O on FastAPI async endpoints (offload via `asyncio.to_thread`).
- `IngestionWorker` leaks empty `_subscribers` keys & unbounded queues; `create_app()` lacks `lifespan` cleanup.
- Python/Rust NDJSON protocol drift (`start_task` missing `mode_hint`/`active_file`/`selected_node_id`/`max_repairs`, `EngineReadyFrame` missing `storage`/`services`, event-ordering race, unchecked `limit=-1`, missing RPC timeout in `engine.rs:263-294`, `shutdown()` doesn't kill hung child).
- `pyproject.toml`: `kg` extra omits `pymupdf` (fails on `pip install -e ".[kg]"`).
- `docker/docker-compose.yml`: binds Neo4j/Postgres/Qdrant/GROBID to `0.0.0.0` with no auth on Qdrant/GROBID and default dev passwords.
- Legacy PySide6 desktop bugs (`main_window.py`, `project_explorer.py`, `pdf_reader.py`, `theme.py`): project switch mid-worker, double-fire on `itemActivated`+`itemClicked`, `QThread` shutdown race, `opacity` invalid QSS.
- Postgres DDL (`UUID` vs string IDs, missing columns/indexes/TTL) & Qdrant schema (no dimension/distance check, no sparse hybrid vector).
- Core polish: `AthenaConfig.temperature` silently ignored; `reasoning_effort="none"` forced on `chat_completions` even without tools; `EventBus` drops critical events & crashes on listener exceptions; `benchmark.py` records `0` tokens on structured trials; `dispatcher.py` ignores `timeout_seconds`; `diagrams.py` `RL` edge directions & missing SVG groups; `plotting.py` `_sanitize_filename` stripping `../` & missing `NaN`/`Inf` validation; `coding/graph.py` prompt missing `paper_excerpts` framing; `kg_tools.py` missing untrusted-data framing & budget accounting.

### Frontend Research-Scientist UX & Performance
- **No Markdown or LaTeX/KaTeX rendering** in `AssistantPanel.svelte`, `ExplorerPanel.svelte` (so `[Paper Title, p. 3]` citations aren't clickable), `PdfReader.svelte`, or `ResearchView.svelte`.
- **No side-by-side Paper + Code split view** (`reader` and `coding` are mutually exclusive tabs).
- **No PDF.js `TextLayer` / bounding-box highlights / `Ctrl+F` / continuous scroll / fit-width** in `PdfReader.svelte`.
- **`CodingView.svelte` bugs:** `<textarea>` lacks `wrap="off"` (desyncs line-number gutter), `.diff-line` cuts off background on horizontal scroll, allows editing read-only dirs until 403, no file CRUD / side-by-side diff / "Reject with reason".
- **KG Explorer UX:** `onIngestCitedPaper` ignores `paperId`; `Find Path` `<datalist>` shows raw UUIDs scoped to 50 loaded nodes; `handleKgSearch` discards hits 2–20; no edge click inspection, legend, degree sizing, or citations tab.
- **`BottomPanel` & `ExperimentsView`:** `Execution Logs` & `Agent Activity` render identical arrays; `Artifacts` non-clickable; fixed 156px height; `ExperimentsView` omits `test_cases`, `verified_claims`, `unverified_claims`, artifacts, and run comparison.
- **No paper/project management** (delete/re-index failed papers, drag-and-drop, 50 MiB hint, `project_id` slug check).
- **No URL/hash routing or state persistence** across refresh; `App.svelte` is a 1,407-line monolith; missing `{:catch}` on lazy `{#await}` blocks; unvirtualized file tree/gutter/logs; `VisualizationsView` misses `.jpeg`/`.webp`/`.gif`, zoom, download, and `.csv` preview.

---

## 4. P3 — Accessibility, Contrast, Keyboard Nav, Responsive Layout & Hygiene

- **WCAG AA contrast failures (`frontend/src/app.css`):** light-mode `--accent: #d97707` on `#faf9f7` is ~3.26:1; white text on `button.accent` is ~3.41:1; no `:focus-visible` ring system (`outline: none` at `app.css:160`); `--surface-variant` missing in dark theme; unloaded fonts (`Inter`, `JetBrains Mono`, `Geist Mono`); hardcoded hex colors in `KnowledgeGraph.svelte` & `PdfReader.svelte`.
- **Keyboard & ARIA:** modals/drawers lack `aria-modal`, focus trap, focus restoration; `LandingSanctuary` drawer ignores `Escape`; `CommandPalette` lacks ArrowUp/Down + `listbox`/`option`; duplicate 7-item nav; tablists lack ArrowLeft/Right + `role="tabpanel"`; unlabeled icon buttons/inputs/filter pills; `ToastHost` uses `aria-live="polite"` for errors; native `confirm()` dialog; `Ctrl+L`/`Ctrl+J` override browser shortcuts; `Ctrl+Enter` vs `Enter` mismatch.
- **Responsive clipping:** `.sb-group` clips `KG`/`GROBID`/`Model`/`Ready` on long paper titles (`min-width: 0` + ellipsis missing); `<1120px` leaves 494px of side panels crushing `.center`; `CodingView` & `VisualizationsView` lack collapse breakpoints.
- **Backend/config polish:** `cursor.isdigit()` crashes on non-ASCII digits (`"²"`); `preview_patch_diff` unhandled `UnicodeDecodeError`; `_tcp_reachable` uncaught `ValueError` on bad port; duplicate `_read_upload_limited`; single corrupt `project.toml`/PDF breaks listings; `app/ui/main.js` ignores `activePaperIndex`, omits `'` in `escapeHtml`, missing `try/catch` around `invoke()`; `truncate_tool_output` head-only (drops pytest failure tail); `.env.example` missing 12+ env vars; `AGENTS.md` outdated note on `_compile_project_graph()`.

---

## 5. Prioritized Remediation Roadmap

### Wave 1 — Security, Containment & Data Integrity (All P0s)
1. Sandbox hardening (`isolation.py`, `artifacts.py`, `pytest_runner.py`, `evidence.py`, `file_tools.py`, `coding/graph.py`): read-only `environments/`, run-scoped writable outputs, symlink refusal, pytest flag allowlist + `--junitxml` last, full env allowlist, strict path rejection.
2. Backend & Tauri containment (`commands.rs`, `tauri.conf.json`, `app/ui/index.html`, `papers.py`, `workbench.py`, `stdio_server.py`): project-id resolution in Rust, strict CSP + local Tailwind, `download_paper_pdf` containment + `nosniff`, `files/raw` inline allowlist.
3. State & KG integrity (`agent_service.py`, `repositories.py`, `snapshot.py`, `dependencies.py`, `worker.py`, `reviews.py`): single shared KG store (eliminate split-brain), fix `startswith("paper:")` self-loop bug, lock + snapshot copy before `to_thread`, reset per-turn fields on `thread_id` reuse, validate `resume()` before mutating merge decisions.
4. Scientific correctness gates (`evidence_validator.py`, `report.py`, `pipeline_loader.py`, `citation_resolver.py`): negation/unit/span/endpoint validation, `passed > 0` verification requirement, fix `_infer_reference_title` author-initial split, call-local `httpx.AsyncClient`, Neo4j `normalized_name` properties.
5. Frontend P0 fixes (`App.svelte`, `UploadModal.svelte`, `learning/graph.py`, `KnowledgeGraph.svelte`): `readerSource` unification, `syncingKg` `finally`, terminal `snapshot` SSE handling + cleanup + Escape routing, plain-string `awaiting_answer`, remove duplicate `showMentions` toggle.

### Wave 2 — Retrieval, Parsing, Reliability & Contract Alignment (P1)
- Scientific BM25 tokenizer (stop 1-char/math/decimal loss, cached inverted index), extract-only `max_chunks`, monotonic `progress_pct`, `metadata_cache`+`jobs` snapshot persistence.
- `EvidenceStore` connection closing + atomic save + relative paths; `AgentService` cache lock + per-run `TraceCollector` + FD closing; learning budget & error handling; `ContextManager` XML escaping + tool-schema token accounting + tool-call pairing; retry deduplication; `finish_reason="length"` handling.
- PDF 2-column sorting, header/footer stripping, bold-unnumbered headings, `find_tables()`, cross-page chunking, GROBID multi-target `<ref>` & `teiCoordinates`.
- `EntityResolver` union-find + `entity_type` keying + `source_chunk_id` + `ContextualExplainer` paper titles & grounding check; fix evaluation metrics (precision/F1, cluster purity, span MRR).
- Frontend TS contract fixes, request-token race guards, `PdfReader` cleanup/cancel/HiDPI, Cytoscape `ResizeObserver`/incremental layout/`findPath` merge.

### Wave 3 — Research Scientist & Frontend Dev Experience (P2)
- Markdown + KaTeX rendering with clickable `[Paper, p. N]` links, side-by-side Paper + Code split mode, PDF.js `TextLayer` & highlight overlays, `CodingView` syntax highlighting/gutter/read-only/file CRUD/side-by-side diff, structured `VerificationReport` UI, real `BottomPanel` execution logs + clickable artifacts, URL hash routing, `App.svelte` store decomposition.
- `pyproject.toml` `pymupdf` in `kg`, Docker `127.0.0.1` bindings, FastAPI `lifespan` & `asyncio.to_thread`, Python/Rust NDJSON parity, Postgres/Qdrant DDL updates.

### Wave 4 — Accessibility, Theme & Polish (P3)
- WCAG AA accent tokens, `:focus-visible` ring system, modal focus traps + Escape handling, `CommandPalette` arrow nav, ARIA labels/tablists, responsive breakpoints, status bar ellipsis, `.env.example` & `AGENTS.md` updates.

---

## Change Log

| Date | Update |
|---|---|
| 2026-12-23 | Initial full-project 4-subagent audit created (15 P0s, 35+ P1s, full P2/P3 backlog). |
| 2026-12-23 | Issues `#20`–`#40` created. Wave 1A–1D remediations shipped & verified (13/15 P0s fully closed, 2 P0s partially fixed, core P1/P2/P3 items resolved; Python unit/eval/protocol, real-`bwrap` integration, Rust `cargo test`, and Svelte 5 `check`+`build` 0 errors/0 warnings all green). |
