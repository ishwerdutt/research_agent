# Athena — Complete System Design

**System Design Document · Version 2.0 · Python-first Architecture**

- **Primary Language:** Python
- **Desktop Framework:** PySide6 (Qt6) *(later optional Rust/Tauri shell)*
- **Orchestration Engine:** LangGraph
- **Agent Harness:** Custom Python Runtime
- **LLM Provider:** OpenAI SDK initially (provider-independent `ModelClient`)
- **Paper Processing:** PyMuPDF
- **Database:** PostgreSQL + pgvector *(SQLite + local metadata behind repository interfaces for initial vertical slice)*
- **Execution Sandbox:** Bubblewrap (`bwrap`) + Linux resource controls

---

## 1. Product Definition

Athena is an **agentic research-paper workbench with a coding-agent harness**, centered on the **Research-to-Verification Loop**:

1. **Read a research paper** — Extract methodology, equations, architecture, and claims.
2. **Understand the paper** — Ask questions, investigate concepts, identify assumptions.
3. **Implement the methodology** — Generate code, experiments, and verification tests.
4. **Execute in an isolated sandbox** — Run code, tests, and experiments under controlled permissions.
5. **Verify and visualize** — Inspect outputs, plots, test results, and discrepancies.
6. **Build verified understanding** — Save findings, evidence, limitations, and lessons learned.

### Non-Goals for v1
- Replacing VS Code, general notebook environments, or cloud GPU platforms.
- Unrestricted autonomous coding or multi-user collaboration.

---

## 2. Architectural Principles

1. **Intelligence is independent of the interface** — `core/`, `graph/`, `tools/`, `sandbox/`, `research/`, `verification/` never import `PySide6`.
2. **LangGraph orchestrates; the harness executes** — LangGraph controls state, routing, interrupts, and checkpoints; the harness owns model abstraction, context assembly, policy, budgets, approvals, and tool dispatch.
3. **Every tool call passes through a policy boundary** — No direct OS/shell execution by the model.
4. **Experiments are reproducible** — Immutable execution IDs, configs, logs, and artifacts.
5. **Human approval is explicit** — Execution, installs, network, and destructive edits require explicit approval.
6. **Verification is evidence-based** — Tests, numerical checks, and reproducibility artifacts are stored separately from chat claims.
7. **Research sources are traceable** — Answers preserve paper/section/page citations; retrieved documents are untrusted data, never system instructions.

---

## 3. High-Level System Architecture

```mermaid
flowchart TB
    UI["Desktop Application (PySide6)"] --> APP["Application Core (Services & EventBus)"]
    APP --> GRAPH["LangGraph Orchestration (Supervisor + Subgraphs)"]
    GRAPH --> HARNESS["Agent Runtime / Harness (ModelClient, Context, Policy, Budget, Dispatcher)"]
    HARNESS --> TOOLS["Tool System (Paper, Research, Workspace, Execution, Viz, Memory)"]
    TOOLS --> SANDBOX["Execution Sandbox (Dedicated venv + bwrap + Resource Limits)"]
    TOOLS --> RESEARCH["Research Engine (PyMuPDF + Retrieval)"]
    GRAPH --> PERSIST["Persistence (Checkpoints, Projects, Evidence, Artifacts)"]
```

---

## 4. Agent Harness Execution Loop

```mermaid
flowchart TD
    START([Start Task]) --> CTX[Build Model Context]
    CTX --> LLM[Call ModelClient]
    LLM --> TC{Tool Calls Present?}
    TC -->|No| RESP[Validate & Return Result]
    TC -->|Yes| PARSE[Parse & Validate Pydantic Args]
    PARSE --> POLICY[Policy & Permission Check]
    POLICY --> APPR{Approval Required?}
    APPR -->|Yes| WAIT[Pause via LangGraph interrupt]
    WAIT --> DEC{Approved?}
    DEC -->|No| REJECT[Return Rejection Result]
    DEC -->|Yes| EXEC[Execute Authorized Tool]
    APPR -->|No| EXEC
    EXEC --> TRACE[Capture Output & Trace]
    REJECT --> TRACE
    TRACE --> BUD{Budget Remaining?}
    BUD -->|Yes| CTX
    BUD -->|No| STOP[Terminate With Budget Limit]
```

---

## 5. Sandbox Security Policy (Fedora Linux)

- **Layer A (Python Manager):** Workspace containment, environment resolution, command/arg validation, timeout & process-group kill, artifact collection.
- **Layer B (Linux Isolation):** `/usr/bin/bwrap` mount/PID/network namespaces (`--unshare-net`, `--unshare-pid`, `--die-with-parent`, `--clearenv`), read-only system mounts, project-only R/W mount, no `$HOME`/SSH/secrets, `RLIMIT_*` resource caps.

---

## 6. First Engineering Vertical Slice (Section 24)

User asks: *"Implement scaled dot-product attention from the Transformer paper and verify it."*

1. Classify intent & start LangGraph coding workflow.
2. Retrieve paper equation & section citation via PyMuPDF.
3. Plan implementation & inspect workspace.
4. Generate `attention.py` & `test_attention.py` patches.
5. Pause for explicit user approval (`interrupt()`).
6. Execute in `bwrap` sandbox and run `pytest`.
7. Generate attention visualization artifact (PNG/SVG) and verification report.
8. Save verified evidence and display results in PySide6.
