# Athena — Full Research Paper Companion & Harness Evolution Plan

> Complements [ROADMAP.md](ROADMAP.md) (Rust/Tauri runtime, streaming, and standalone packaging) and builds on [SDD.md](SDD.md) (the Research-to-Verification Loop).

Today Athena has a strong foundation for **local PDF ingestion + sandboxed coding/verification** (`PyMuPDFParser`, `PaperIndex`, `HarnessRuntime`, `PolicyEngine`, `bwrap`, `PytestVerifier`, `EvidenceStore`), and now a multi-workspace Rust/Tauri v2 shell (`app/`).

This document brainstorms the **full architecture** to turn Athena into an end-to-end **AI Research Paper Companion**:
**Discover → Dissect & Learn → Cross-Check with External Code & Reviews → Implement & Benchmark → Synthesize into a Permanent Research Brain**.

---

## 1. Upgrading the Agent Harness (`src/athena/core/harness/`)

Athena's harness (`runtime.py`, `context.py`, `policy.py`, `dispatcher.py`, `budget.py`, `model_client.py`) already enforces strict separation between orchestration and execution. Upgrading it unlocks richer, safer research tools without losing determinism or security.

### 1.1 Multimodal `HarnessMessage` & Vision Support
- **Current state:** `HarnessMessage.content` (`src/athena/core/messages.py`) is text-only (`str`), and `OpenAIChatClient` / `OpenAIResponsesClient` serialize text messages only.
- **Upgrade:** Support structured content blocks (`text`, `image_path` / base64 image) in `HarnessMessage` and provider adapters so the model can:
  - Inspect cropped PDF figures, architecture diagrams, and result tables (`paper/assets/*.png`).
  - Visually critique generated Matplotlib plots (`outputs/plots/*.png`) for clipped labels, wrong scales, or unexpected curves during repair loops.

### 1.2 Streaming Tokens + Parallel Read-Only Tool Execution
- **Current state:** `HarnessRuntime.run_step()` calls `model_client.generate()` synchronously and dispatches tool calls sequentially.
- **Upgrade:**
  - Add `ModelClient.stream()` emitting token deltas over `EventBus` so `Athena Assistant` streams answers in real time.
  - Execute batches of independent `Permission.READ` / `Permission.SEARCH` tool calls concurrently (e.g., querying arXiv + Semantic Scholar + GitHub + local `PaperIndex` in one parallel wave before the next model turn).

### 1.3 Smarter `ContextManager` (Compaction, Pointers & Prompt Caching)
- **Current state:** `ContextManager` (`src/athena/core/harness/context.py`) uses a 4-chars-per-token heuristic (`estimate_text_tokens`) and drops older history or truncates sections mid-string.
- **Upgrade:**
  - **Working Research Memory Block:** When history approaches `max_context_tokens`, compact older turns into a structured summary (`current_hypothesis`, `verified_claims`, `open_questions`, `key_citations`) instead of silently dropping context.
  - **Artifacts by Reference (Pointer Pattern):** Store large tool outputs (e.g., full 40-page paper dumps, long GitHub files, pytest tracebacks) on disk/SQLite and pass concise excerpts + `ref_id` to the model so context doesn't bloat.
  - **Cache-Friendly Prefix Ordering:** Keep `system_prompt` + `PaperCard` summary + project manifest stable at the front of `AssembledContext` to maximize provider prompt caching.

### 1.4 Hardened `PolicyEngine` for Web Search & External Code (`policy.py`)
- **Current state:** `PolicyContext` (`src/athena/core/harness/policy.py`) treats `Permission.NETWORK` as a coarse approval gate and `EvidenceReference` marks retrieved PDF excerpts as `untrusted_data=True`.
- **Upgrade:**
  - **Domain Allowlists & SSRF Protection:** Add `allowed_domains` and `blocked_ip_ranges` to `PolicyContext`. Separate **trusted academic/code read APIs** (`export.arxiv.org`, `api.semanticscholar.org`, `api.openalex.org`, `api.openreview.net`, `api.github.com`, `raw.githubusercontent.com`, `paperswithcode.com`, `huggingface.co`, `pypi.org`) from arbitrary web fetches.
  - **Configurable Auto-Approval Tiers:** Allow users to opt into frictionless read-only discovery (`Permission.SEARCH` / allowlisted `GET` metadata lookups) while **always requiring explicit human approval** (`requires_approval=True`) for:
    - Downloading binaries/PDFs or cloning repositories to disk
    - Writing project code or installing packages (`Permission.INSTALL`)
    - Executing code (`Permission.EXECUTE`)
  - **Universal Taint Wrapping (`<untrusted_external_data>`):** Tag *every* web search snippet, OpenReview comment, external GitHub file, and PDF chunk as untrusted data inside `ContextManager` so prompt injections embedded in papers or READMEs cannot trigger `WRITE` / `EXECUTE` / `INSTALL` calls.
  - **Response Caps & Timeouts:** Enforce byte-size limits (e.g., max 256 KB per fetched text file, max 50 MB per PDF) and strict timeouts per `ToolDefinition`.

### 1.5 Companion-Oriented `WorkloadType` & Subagent Delegation
- **Current state:** `WorkloadType` (`src/athena/core/harness/model_config.py`) defines `ROUTING`, `LEARNING`, `CODING`, `GENERAL`, `COMPLEX_REASONING`.
- **Upgrade:**
  - Add specialized workloads:
    - `DISCOVERY` — fast, cheap query expansion, relevance scoring, and paper triage.
    - `VISION_PAPER` — multimodal parsing of equations, plots, and architecture figures.
    - `AUDITOR` — high-reasoning skeptic checking derivations, assumptions, and paper-vs-code mismatches.
  - Add **provider adapters** beyond OpenAI (Anthropic, local Ollama / OpenAI-compatible endpoints) for offline or privacy-sensitive paper reading.
  - Add a bounded **`SubagentTool` (`spawn_research_worker`)**: allow the supervisor to launch isolated, read-only sub-runs (e.g., *"Read these 5 cited papers and summarize how each handles KV-cache eviction"*) with their own `BudgetTracker` so long searches don't pollute the main chat thread.

### 1.6 Companion Evaluation Harness (`benchmark.py`)
- Extend `src/athena/core/harness/benchmark.py` with automated quality evals:
  - **Citation Grounding Check:** Verify every `[Paper, p. X, §Y]` claim actually exists in the cited chunk.
  - **Prompt Injection Suite:** Test untrusted PDFs & GitHub READMEs containing malicious tool instructions.
  - **Equation-to-Code Faithfulness:** Test whether generated implementations match reference equations and numerical invariants.

---

## 2. New Tool Ecosystem (`src/athena/tools/`)

### 2.1 Web & Academic Paper Discovery (`src/athena/tools/discovery/`)
| Tool | Permission | Purpose |
|---|---|---|
| `search_related_papers` | `NETWORK` (allowlisted) | Multi-source search across **arXiv**, **Semantic Scholar**, **OpenAlex**, and **HuggingFace Daily Papers** with filters (`year_from`, `min_citations`, `venue`, `limit`). Returns title, authors, abstract, citation count, PDF URL, and IDs. |
| `chase_citation_graph` | `NETWORK` (allowlisted) | Given an arXiv ID / DOI / title, fetches **backward references** (foundational work it builds on) and **forward citations** (newer papers improving or critiquing it), ranked by citation velocity and semantic relevance. |
| `lookup_openreview_and_errata` | `NETWORK` (allowlisted) | Fetches **OpenReview** peer reviews, reviewer scores, stated weaknesses, and author rebuttals (for ICLR/NeurIPS/ICML papers), plus searching for known errata/blog posts. |
| `search_web_research` | `NETWORK` (gated) | General web search scoped for technical explainers, author blog posts, benchmark leaderboards, and forum discussions (with domain filtering and untrusted-data tagging). |
| `fetch_and_ingest_paper` | `NETWORK` + `WRITE` (approval) | Downloads an academic PDF from a verified arXiv/ACL/OpenReview URL directly into `paper/`, verifies SHA-256, ingests into `PaperIndex`, and extracts a `PaperCard`. |
| `export_bibtex` | `READ` | Generates clean `.bib` entries for any ingested or discovered paper. |

### 2.2 Related Implementations & Reference Code Search (`src/athena/tools/code_search/`)
| Tool | Permission | Purpose |
|---|---|---|
| `find_paper_implementations` | `NETWORK` (allowlisted) | Queries **Papers With Code**, **GitHub**, and **HuggingFace Hub** for official and top community implementations (stars, framework: PyTorch/JAX/Triton/Rust, license, last updated). |
| `search_github_code` | `NETWORK` (allowlisted) | Searches GitHub repositories and code snippets (`q="scaled_dot_product_attention"`, `language=python`, `path=modeling_*.py`) to see how practitioners implement a specific paper technique. |
| `inspect_remote_repo_tree` | `NETWORK` (allowlisted) | Lists files/directories of a remote GitHub repo via API without cloning or executing anything locally. |
| `read_remote_repo_slice` | `NETWORK` (allowlisted) | Reads targeted line ranges of a remote file (e.g., `model.py:120-210`, `README.md`, `requirements.txt`), tagged as untrusted external data. |
| `clone_reference_repo` | `NETWORK` + `WRITE` (approval) | Shallow-clones a reference repo strictly into `<project_root>/references/<repo>` (never executed on host; mounted **read-only** if referenced inside `bwrap`). |
| `diff_paper_against_reference` | `READ` | Compares a paper's stated algorithm/hyperparameters against an inspected official repo file to surface **paper-vs-code discrepancies** (e.g., different normalization placement, undocumented learning-rate warmup, missing bias terms). |
| `lookup_package_compatibility` | `NETWORK` (allowlisted) | Queries PyPI / crate registries for package versions and Python compatibility before proposing `environments/default` installs. |

### 2.3 Deep Multimodal PDF, Equation & Figure Tools (`src/athena/tools/paper/`)
| Tool | Permission | Purpose |
|---|---|---|
| `extract_figures_and_tables` | `READ` / `WRITE` | Renders/crops figures and tables from PDF pages into `paper/assets/<doc_id>/` paired with their captions and page coordinates. |
| `inspect_figure_vision` | `READ` | Sends a cropped PDF figure, table image, or plot PNG to a vision `ModelClient` to extract values, architecture connections, and trends. |
| `build_symbol_glossary` | `READ` | Scans earlier pages/sections of a paper to define every mathematical symbol ($Q, K, V, d_k, \tau, \beta$) appearing in a selected equation. |
| `extract_bibliography` | `READ` | Parses a paper's `References` section into structured records ready to feed straight into `chase_citation_graph` or `fetch_and_ingest_paper`. |
| `check_equation_sanity` | `EXECUTE` (bwrap) | Uses SymPy / NumPy inside `bwrap` to verify tensor dimensions, gradient flow, boundary limits, or variance proofs (e.g., checking $\text{Var}(q \cdot k / \sqrt{d_k}) = 1$). |

### 2.4 Personal Research Brain & Verification Traceability (`src/athena/tools/knowledge/`)
| Tool | Permission | Purpose |
|---|---|---|
| `save_concept_note` | `WRITE` | Creates/updates persistent Zettelkasten Markdown notes in `knowledge/<slug>.md` linked to papers, equations, `source/` files, and `EvidenceRecord` IDs. |
| `search_cross_project_memory` | `READ` / `SEARCH` | Searches papers, concept notes, and verified code snippets **across all projects** in `athena_workspace/projects/`. |
| `link_claim_to_evidence` | `WRITE` | Links a specific paper claim/table/equation (`doc_id`, `page`, `claim`) to a `pytest` nodeid or benchmark `execution_id` (`Verified`, `Discrepancy`, `Untested`). |
| `save_reader_annotation` | `WRITE` | Persists highlights, bookmarks, margin questions, and reading status (`last_page`) in `outputs/reader.sqlite`. |
| `export_research_digest` | `WRITE` | Compiles a clean Markdown / LaTeX / Obsidian-ready report combining `PaperCard` summaries, derivations, verified claims, code links, and plots. |

### 2.5 Experimentation & Differential Testing (`src/athena/tools/execution/`)
| Tool | Permission | Purpose |
|---|---|---|
| `provision_project_env` | `INSTALL` (approval) | Creates/updates `<project_root>/environments/default` via `uv` so project experiment deps (`torch`, `einops`, `scipy`) stay isolated from Athena's AI engine. |
| `run_ablation_sweep` | `EXECUTE` (approval) | Runs parameterized toy-scale experiments in `bwrap`, captures structured `metrics.json` (`latency_ms`, `peak_mem_mb`, `loss`, `accuracy`), and stores runs in `EvidenceStore`. |
| `differential_test_reference` | `EXECUTE` (approval) | Runs Athena's generated `source/` implementation side-by-side against an inspected reference implementation (`references/`) on shared random inputs inside `bwrap` and checks numerical agreement. |

---

## 3. New Companion Workflows (`src/athena/graph/`)

Expand `src/athena/graph/supervisor.py` beyond `learning` / `coding` / `general` so the supervisor routes naturally across the entire research lifecycle:

1. **Literature Scout (`discovery/graph.py`)**
   - *Flow:* Topic or anchor paper → expand queries → parallel search (arXiv + Semantic Scholar + OpenReview + GitHub/PapersWithCode) → deduplicate & rank by relevance/citations/code availability → present curated shortlist → user selects papers/repos to import.
2. **Active Reading & Socratic Tutor (`learning/graph.py` v2)**
   - *Flow:* Triggered directly from **Paper Reader** selections or chat → resolves unknown symbols via `build_symbol_glossary` → explains at selectable depth (*Intuition*, *Math Derivation*, *Code Mapping*) → runs comprehension check (`interrupt()`) → saves mastery & notes to `Knowledge Workspace`.
3. **Paper Auditor / Skeptic (`audit/graph.py`)**
   - *Flow:* Reads paper methodology + results + OpenReview critiques + official GitHub repo (if available) → outputs a structured **Critical Audit**:
     - Unstated assumptions & missing ablations
     - Hyperparameter sensitivity & baseline fairness warnings
     - Discrepancies between paper equations/text and official code
4. **Paper-to-Code & Differential Verifier (`coding/graph.py` v2)**
   - *Flow:* Reads paper section (+ optional reference repo slice) → extracts testable invariants (shapes, symmetries, numerical identities) → generates minimal diffs + `pytest`/benchmark suite → human approval gate → `bwrap` execution + Matplotlib plot generation → updates Claim-to-Test badges (`Verified` / `Discrepancy`).
5. **Cross-Paper Synthesis (`synthesis/graph.py`)**
   - *Flow:* Takes 2–10 papers in a project → builds a cited comparison matrix (`Research Workspace`) → creates linked Zettelkasten concept notes (`Knowledge Workspace`) → generates a lineage graph (`Foundational → Current → Follow-ups`).

---

## 4. Companion UX & Power-User Brainstorm (`app/ui/`)

Ideas specifically tailored to Athena's 7-screen Tauri workbench:

- **Right-Click / Selection Floating Toolbar in `Paper Reader` (`pdf.js`):**
  - Highlight any text or equation → instant pill menu: `Explain`, `Derive Math`, `Define Symbols`, `Implement & Test`, `Search Related Code`, `Save Note`.
- **Citation Lineage & Implementation Graph (`Visualization` tab):**
  - Interactive node graph showing: `Prior Work` → `This Paper` → `Follow-up Papers`, alongside attached `Official/Community GitHub Repos` and `Your Verified Implementations`.
- **Paper-vs-Code Sync Split View:**
  - Open `§3.2 Eq. (1)` in the left pane and `source/attention.py` (or a fetched GitHub reference file) in the right pane with synchronized symbol highlights.
- **Reading Queue & Paper Inbox (`Research Home`):**
  - Track papers by status (`Queued`, `Reading (p. 4/15)`, `Implemented`, `Verified`), filterable via `⌘K Quick Open` across **all** projects.
- **Skeptic / Reproducibility Scorecard:**
  - At-a-glance badge per paper: `Code Available?`, `OpenReview Score / Weaknesses`, `Claims Verified Locally (3/4)`.
- **Audio / Lecture Script Mode:**
  - Generate a crisp 5-minute spoken-style walkthrough script (or structured reading guide) of a paper tailored to the user's current notes and prerequisites.
- **Zero-Friction Keyboard Shortcuts:**
  - `⌘K` Global Search (papers, sections, notes, files, GitHub repos)
  - `⌘⇧F` Search across all ingested papers & notes
  - `⌘E` Explain current PDF selection
  - `⌘Enter` Approve pending patch / run tests

---

## 5. Recommended Implementation Sequence

1. **Harness & Storage Foundation:**
   - Persistent SQLite store (`outputs/research.sqlite`) for `PaperIndex`, `PaperCard`, highlights, and reading progress.
   - `PolicyContext` domain allowlist + universal `<untrusted_external_data>` wrapping + streaming `ModelClient`.
2. **Discovery & Reference Code Tools (High Immediate Value):**
   - `search_related_papers` (arXiv + Semantic Scholar + OpenAlex), `chase_citation_graph`, `lookup_openreview_and_errata`, and `find_paper_implementations` + `read_remote_repo_slice` (GitHub / PapersWithCode).
3. **Reader & Synthesis UX (`app/ui/`):**
   - Self-hosted `pdf.js` with text selection actions + citation jump, populated `Research Workspace` matrix + Paper Auditor view, and editable `Knowledge Workspace` notes.
4. **Deep Verification & Multimodal Loop:**
   - `HarnessMessage` vision support for cropped figures & plots, Claim-to-Test traceability badges, `run_ablation_sweep` metrics comparison, and `differential_test_reference`.
