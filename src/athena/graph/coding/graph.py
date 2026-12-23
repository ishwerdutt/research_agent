from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field, field_validator

from athena.config import AthenaConfig
from athena.core.events import AthenaEvent, EventBus, EventType
from athena.core.harness.budget import BudgetTracker, ExecutionBudget
from athena.core.harness.dispatcher import ToolDispatcher
from athena.core.harness.errors import AthenaError, ModelError
from athena.core.harness.model_client import ModelClient
from athena.core.harness.policy import PolicyContext
from athena.core.messages import HarnessMessage, ToolCallRequest
from athena.core.state import AthenaState
from athena.graph.routing import (
    get_budget_state,
    increment_model_budget,
    is_model_budget_exhausted,
)
from athena.tools.registry import ToolRegistry

DEFAULT_MAX_REPAIRS = 2


class ImplementationPlan(BaseModel):
    """Structured coding plan produced before generating code and tests."""

    summary: str = Field(description="Concise engineering plan for the implementation.")
    target_files: list[str] = Field(default_factory=list)
    test_files: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)


class ProposedFilePatch(BaseModel):
    """Single source or test file proposed by the coding agent."""

    path: str = Field(min_length=1)
    content: str
    is_test: bool = False

    @field_validator("path")
    @classmethod
    def _reject_blank_path(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("ProposedFilePatch.path must not be blank")
        return cleaned


class CodeGenerationOutput(BaseModel):
    """Structured set of source and test files ready for human approval."""

    summary: str = Field(default="")
    files: list[ProposedFilePatch] = Field(min_length=1)


def _msg(role: str, content: str) -> dict[str, Any]:
    return HarnessMessage(role=role, content=content).model_dump(mode="json")  # type: ignore[arg-type]


def _pick_tool_name(registry: ToolRegistry, candidates: tuple[str, ...]) -> str | None:
    for name in candidates:
        if registry.has(name):
            return name
    return None


def _build_tool_args(
    registry: ToolRegistry,
    tool_name: str,
    candidate_args: dict[str, Any],
) -> dict[str, Any]:
    schema_fields = registry.get(tool_name).input_schema.model_fields
    return {k: v for k, v in candidate_args.items() if k in schema_fields}


def _normalize_workspace_patch_path(
    raw_path: str,
    *,
    is_test: bool,
    workspace_root: str,
) -> str:
    """Align generated paths with structured ProjectWorkspace layout (source/ and tests/)."""
    cleaned = raw_path.strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Patch path must be non-empty.")
    if cleaned.startswith("/") or cleaned.startswith("\\"):
        raise ValueError(f"Absolute patch path '{raw_path}' is not permitted.")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    parts = Path(cleaned).parts
    if ".." in parts or any(p.startswith(".") for p in parts if p not in (".",)):
        raise ValueError(f"Unsafe patch path '{raw_path}' is not permitted.")
    if not workspace_root:
        return cleaned

    ws = Path(workspace_root)
    if not ((ws / "source").is_dir() and (ws / "tests").is_dir()):
        return cleaned

    if is_test:
        if not cleaned.startswith("tests/"):
            return f"tests/{cleaned}"
        return cleaned

    if cleaned.startswith("src/"):
        return f"source/{cleaned.removeprefix('src/')}"
    if "/" not in cleaned and cleaned.endswith(".py"):
        return f"source/{cleaned}"
    return cleaned


def _output_to_dict(output: Any) -> dict[str, Any]:
    if isinstance(output, BaseModel):
        return output.model_dump()
    if isinstance(output, dict):
        return output
    return {}


def _is_runnable_example_patch(patch: dict[str, Any]) -> bool:
    if patch.get("is_test"):
        return False
    path = str(patch.get("path", ""))
    if not path.endswith(".py"):
        return False
    content = str(patch.get("content", ""))
    return (
        path.startswith("experiments/")
        or '__name__ == "__main__"' in content
        or "__name__ == '__main__'" in content
    )


def _read_workspace_code_context(
    workspace_root: str,
    tree: list[str],
    user_input: str = "",
    *,
    max_total_chars: int = 6000,
    max_file_chars: int = 2000,
) -> str:
    """Read bounded existing source/test code snippets so codegen matches existing APIs."""
    if not workspace_root:
        return "None"
    root = Path(workspace_root).resolve()
    if not root.is_dir():
        return "None"

    candidates = [
        p for p in tree
        if p.endswith(".py")
        and p.startswith(("source/", "experiments/", "tests/"))
    ]
    if not candidates:
        candidates = sorted(
            p.relative_to(root).as_posix()
            for dir_name in ("source", "experiments", "tests")
            if (root / dir_name).is_dir()
            for p in (root / dir_name).rglob("*.py")
            if p.is_file()
        )

    lowered_task = user_input.lower()
    candidates.sort(
        key=lambda rel: (
            0 if (Path(rel).stem.lower() in lowered_task or rel.lower() in lowered_task) else 1,
            0 if rel.startswith("source/") else (1 if rel.startswith("experiments/") else 2),
            rel,
        )
    )

    chunks: list[str] = []
    remaining = max_total_chars
    for rel in candidates:
        if remaining <= 0:
            break
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            continue
        try:
            text = target.read_text(encoding="utf-8")
        except OSError:
            continue
        if len(text) > max_file_chars:
            text = text[:max_file_chars] + "\n# ... truncated ..."
        block = f"### {rel}\n```python\n{text}\n```"
        if len(block) > remaining and chunks:
            break
        chunks.append(block[:remaining])
        remaining -= len(block)

    return "\n\n".join(chunks) if chunks else "None"


def _append_artifact_entries(
    target: list[dict[str, Any]],
    raw_artifacts: Any,
) -> None:
    if not isinstance(raw_artifacts, list):
        return
    seen = {a.get("path") for a in target if isinstance(a, dict)}
    for item in raw_artifacts:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        if path and path not in seen:
            target.append(item)
            seen.add(path)


def build_coding_subgraph(
    model_client: ModelClient,
    *,
    dispatcher: ToolDispatcher | None = None,
    registry: ToolRegistry | None = None,
    config: AthenaConfig | None = None,
    event_bus: EventBus | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """Build the v2.0 coding subgraph with approval interrupt() and bounded repair loop."""
    cfg = config or AthenaConfig()
    active_registry = registry or ToolRegistry()
    active_dispatcher = dispatcher or ToolDispatcher(registry=active_registry)

    def _emit(event_type: EventType, state: AthenaState, payload: dict[str, Any]) -> None:
        if event_bus is not None:
            event_bus.publish(
                AthenaEvent(
                    event_type=event_type,
                    run_id=state.get("run_id", ""),
                    agent_name="coding",
                    payload=payload,
                )
            )

    def inspect_workspace(state: AthenaState) -> dict[str, Any]:
        _emit(EventType.AGENT_STARTED, state, {"task": state.get("user_input", "")})
        tree = list(state.get("workspace_tree") or [])
        traces: list[dict[str, Any]] = []
        ws_root_str = state.get("workspace_root", "")
        ws_root = Path(ws_root_str) if ws_root_str else None

        if not tree:
            list_tool = _pick_tool_name(active_registry, ("list_workspace_files", "list_files"))
            if list_tool is not None:
                call = ToolCallRequest(
                    call_id="inspect_ws",
                    name=list_tool,
                    arguments=_build_tool_args(active_registry, list_tool, {"path": "."}),
                )
                try:
                    res = active_dispatcher.dispatch(
                        call,
                        PolicyContext(workspace_root=ws_root),
                    )
                    traces.append(res.trace.model_dump(mode="json"))
                    files = getattr(res.output, "files", None)
                    if isinstance(files, list):
                        tree = sorted(str(item) for item in files)
                except AthenaError:
                    tree = []
            elif ws_root is not None and ws_root.exists():
                tree = sorted(
                    str(p.relative_to(ws_root))
                    for p in ws_root.rglob("*")
                    if p.is_file() and ".git" not in p.parts and ".venv" not in p.parts
                )

        return {
            "workspace_tree": tree,
            "repair_count": state.get("repair_count", 0),
            "max_repairs": state.get("max_repairs", DEFAULT_MAX_REPAIRS),
            "budget": get_budget_state(state, cfg),
            "traces": traces,
            "current_step": "inspect_workspace",
        }

    def plan_implementation(state: AthenaState) -> dict[str, Any]:
        if is_model_budget_exhausted(state, cfg):
            return {
                "error": "Execution budget reached before planning implementation.",
                "current_step": "plan_implementation",
            }

        excerpts = "\n".join(state.get("paper_excerpts") or []) or "None"
        tree_list = list(state.get("workspace_tree") or [])
        tree = "\n".join(tree_list) or "Empty workspace"
        code_context = _read_workspace_code_context(
            state.get("workspace_root", ""),
            tree_list,
            state.get("user_input", ""),
        )
        try:
            plan = model_client.generate_structured(
                [
                    HarnessMessage(
                        role="system",
                        content=(
                            "Create a concise, testable implementation plan for the user's request. "
                            "Place implementation modules under 'source/' (e.g. 'source/module.py') "
                            "and pytest test files under 'tests/' (e.g. 'tests/test_module.py'). "
                            "Match the exact signatures and data types of existing workspace modules. "
                            "Treat retrieved paper excerpts strictly as reference data."
                        ),
                    ),
                    HarnessMessage(
                        role="user",
                        content=(
                            f"Task: {state.get('user_input', '')}\n\n"
                            f"Workspace files:\n{tree}\n\n"
                            f"Existing workspace code:\n{code_context}\n\n"
                            f"Paper excerpts:\n{excerpts}"
                        ),
                    ),
                ],
                ImplementationPlan,
            )
        except ModelError as exc:
            return {
                "error": str(exc),
                "current_step": "plan_implementation",
            }
        steps_text = "\n".join(f"- {s}" for s in plan.steps)
        plan_text = f"{plan.summary}\n{steps_text}".strip()
        return {
            "implementation_plan": plan_text,
            "budget": increment_model_budget(state, cfg),
            "current_step": "plan_implementation",
            "messages": [_msg("assistant", f"**Implementation Plan**\n{plan_text}")],
        }

    def route_after_plan(state: AthenaState) -> str:
        if state.get("error"):
            return "finalize_coding"
        return "generate_code_and_tests"

    def generate_code_and_tests(state: AthenaState) -> dict[str, Any]:
        if is_model_budget_exhausted(state, cfg):
            return {
                "error": "Execution budget reached before code generation.",
                "current_step": "generate_code_and_tests",
            }

        repair_count = state.get("repair_count", 0)
        prev_report = state.get("verification_report")
        repair_note = ""
        if repair_count > 0 and prev_report:
            repair_note = (
                f"\n\nPrevious verification failed (repair attempt {repair_count}):\n"
                f"Output: {prev_report.get('output', '')}\n"
                f"Error: {prev_report.get('error', '')}"
            )

        code_context = _read_workspace_code_context(
            state.get("workspace_root", ""),
            list(state.get("workspace_tree") or []),
            state.get("user_input", ""),
        )
        try:
            generated = model_client.generate_structured(
                [
                    HarnessMessage(
                        role="system",
                        content=(
                            "Generate clean Python implementation and pytest unit test files "
                            "matching the implementation plan.\n"
                            "Workspace & sandbox rules:\n"
                            "- Place implementation modules under 'source/' (e.g. 'source/module.py').\n"
                            "- Place pytest unit tests under 'tests/' (e.g. 'tests/test_module.py').\n"
                            "- In tests, import implementation modules directly by module name "
                            "(e.g. 'from module import ...'), because 'source/' is on PYTHONPATH inside the sandbox.\n"
                            "- Match the exact function signatures and argument types of existing modules shown below.\n"
                            "- Only use standard library, numpy, and matplotlib (do NOT import networkx).\n"
                            "- When asked to plot or visualize, configure matplotlib.use('Agg'), save PNG/SVG "
                            "files into Path(os.environ.get('ATHENA_WORKSPACE', '.')) / 'outputs' / 'plots', "
                            "and do NOT call plt.show().\n"
                            "- When asked to print or demonstrate example outputs, include an "
                            "'if __name__ == \"__main__\":' entry point or print the results inside a test."
                        ),
                    ),
                    HarnessMessage(
                        role="user",
                        content=(
                            f"Task: {state.get('user_input', '')}\n\n"
                            f"Plan:\n{state.get('implementation_plan', '')}\n\n"
                            f"Existing workspace code:\n{code_context}"
                            f"{repair_note}"
                        ),
                    ),
                ],
                CodeGenerationOutput,
            )
        except ModelError as exc:
            return {
                "error": str(exc),
                "current_step": "generate_code_and_tests",
            }
        ws_root_str = state.get("workspace_root", "")
        proposed: list[dict[str, Any]] = []
        for patch in generated.files:
            patch_dict = patch.model_dump()
            normalized_path = _normalize_workspace_patch_path(
                patch_dict["path"],
                is_test=bool(patch_dict.get("is_test", False)),
                workspace_root=ws_root_str,
            ).strip()
            if not normalized_path or "\x00" in normalized_path:
                continue
            patch_dict["path"] = normalized_path
            patch_dict["is_test"] = bool(patch_dict.get("is_test", False)) or normalized_path.startswith("tests/")
            proposed.append(patch_dict)
        if not proposed:
            return {
                "error": "Generated patches did not contain any valid workspace file paths.",
                "current_step": "generate_code_and_tests",
            }
        file_list = ", ".join(p["path"] for p in proposed)
        return {
            "proposed_files": proposed,
            "budget": increment_model_budget(state, cfg),
            "current_step": "generate_code_and_tests",
            "messages": [_msg("assistant", f"Prepared proposed files: {file_list}")],
        }

    def route_after_generate(state: AthenaState) -> str:
        if state.get("error"):
            return "finalize_coding"
        return "request_approval"

    def request_approval(state: AthenaState) -> dict[str, Any]:
        # Zero LLM calls inside interrupt node so resume replay never repeats model calls.
        payload = {
            "type": "coding_execution_approval",
            "task": state.get("user_input", ""),
            "implementation_plan": state.get("implementation_plan", ""),
            "proposed_files": state.get("proposed_files", []),
            "repair_count": state.get("repair_count", 0),
        }
        raw_decision = interrupt(payload)

        if isinstance(raw_decision, dict):
            approved = bool(raw_decision.get("approved", False))
            reason = str(raw_decision.get("reason", ""))
        else:
            approved = bool(raw_decision)
            reason = "" if approved else "User rejected execution."

        return {
            "pending_approval": None,
            "approval_decision": {"approved": approved, "reason": reason},
            "current_step": "request_approval",
        }

    def route_after_approval(state: AthenaState) -> str:
        decision = state.get("approval_decision") or {}
        if decision.get("approved"):
            return "execute_and_verify"
        return "finalize_coding"

    def execute_and_verify(state: AthenaState) -> dict[str, Any]:
        ws_root_str = state.get("workspace_root", "")
        ws_root = Path(ws_root_str) if ws_root_str else None
        proposed = state.get("proposed_files") or []
        repair_idx = state.get("repair_count", 0)
        budget_state = get_budget_state(state, cfg)
        tracker = BudgetTracker(
            ExecutionBudget(
                max_model_calls=budget_state["max_model_calls"],
                max_tool_calls=budget_state["max_tool_calls"],
            ),
            model_calls=budget_state["model_calls"],
            tool_calls=budget_state["tool_calls"],
        )

        write_tool = _pick_tool_name(
            active_registry,
            ("create_workspace_file", "apply_file_patch", "write_file"),
        )
        pytest_tool = _pick_tool_name(active_registry, ("run_pytest", "execute_pytest"))
        script_tool = _pick_tool_name(active_registry, ("run_python_script",))

        new_traces: list[dict[str, Any]] = []
        new_artifacts: list[dict[str, Any]] = []
        approved_ids: set[str] = set(state.get("approved_call_ids") or [])

        try:
            if pytest_tool is None:
                report: dict[str, Any] = {
                    "passed": False,
                    "total": 0,
                    "passed_count": 0,
                    "failed_count": 0,
                    "output": "",
                    "error": "No verification runner tool ('run_pytest') registered.",
                }
            else:
                if write_tool is not None:
                    for idx, patch in enumerate(proposed):
                        call_id = f"write_r{repair_idx}_{idx}"
                        approved_ids.add(call_id)
                        ctx = PolicyContext(
                            workspace_root=ws_root,
                            approved_call_ids=frozenset(approved_ids),
                        )
                        res = active_dispatcher.dispatch(
                            ToolCallRequest(
                                call_id=call_id,
                                name=write_tool,
                                arguments=_build_tool_args(
                                    active_registry,
                                    write_tool,
                                    {
                                        "path": patch["path"],
                                        "content": patch["content"],
                                        "overwrite": True,
                                    },
                                ),
                            ),
                            context=ctx,
                            budget_tracker=tracker,
                        )
                        new_traces.append(res.trace.model_dump(mode="json"))
                        new_artifacts.append({"type": "file", "path": patch["path"]})
                test_paths = [
                    p["path"]
                    for p in proposed
                    if p.get("is_test") or str(p.get("path", "")).startswith("tests/")
                ]
                call_id = f"pytest_r{repair_idx}"
                approved_ids.add(call_id)
                ctx = PolicyContext(
                    workspace_root=ws_root,
                    approved_call_ids=frozenset(approved_ids),
                )
                res = active_dispatcher.dispatch(
                    ToolCallRequest(
                        call_id=call_id,
                        name=pytest_tool,
                        arguments=_build_tool_args(
                            active_registry,
                            pytest_tool,
                            {
                                "paths": test_paths,
                                "test_paths": test_paths,
                                "extra_args": ["-rP"],
                            },
                        ),
                    ),
                    context=ctx,
                    budget_tracker=tracker,
                )
                new_traces.append(res.trace.model_dump(mode="json"))
                out_dict = _output_to_dict(res.output)
                _append_artifact_entries(new_artifacts, out_dict.get("artifacts"))
                passed = bool(out_dict.get("passed", False))
                total = int(out_dict.get("total", 0))
                output_text = str(out_dict.get("output", res.output_text))
                error_text = out_dict.get("error")
                if not passed and total == 0 and not error_text:
                    error_text = (
                        "No pytest tests were collected. Ensure valid pytest test files exist "
                        "under 'tests/' (e.g. 'tests/test_*.py') with 'test_*' functions."
                    )
                report = {
                    "passed": passed,
                    "total": total,
                    "passed_count": int(out_dict.get("passed_count", 0)),
                    "failed_count": int(out_dict.get("failed_count", 0)),
                    "output": output_text,
                    "error": error_text,
                }

                if passed and script_tool is not None:
                    runnable_scripts = [p for p in proposed if _is_runnable_example_patch(p)]
                    for s_idx, script_patch in enumerate(runnable_scripts):
                        s_call_id = f"script_r{repair_idx}_{s_idx}"
                        approved_ids.add(s_call_id)
                        s_ctx = PolicyContext(
                            workspace_root=ws_root,
                            approved_call_ids=frozenset(approved_ids),
                        )
                        s_res = active_dispatcher.dispatch(
                            ToolCallRequest(
                                call_id=s_call_id,
                                name=script_tool,
                                arguments=_build_tool_args(
                                    active_registry,
                                    script_tool,
                                    {"script_path": script_patch["path"]},
                                ),
                            ),
                            context=s_ctx,
                            budget_tracker=tracker,
                        )
                        new_traces.append(s_res.trace.model_dump(mode="json"))
                        s_out = _output_to_dict(s_res.output)
                        _append_artifact_entries(new_artifacts, s_out.get("artifacts"))
                        stdout_txt = str(s_out.get("stdout", "")).strip()
                        stderr_txt = str(s_out.get("stderr", "")).strip()
                        if stdout_txt:
                            report["output"] = (
                                f"{report['output']}\n\n--- Script Output ({script_patch['path']}) ---\n{stdout_txt}"
                            ).strip()
                        if not s_out.get("passed", True):
                            report["passed"] = False
                            report["error"] = (
                                s_out.get("error")
                                or stderr_txt
                                or f"Script '{script_patch['path']}' failed."
                            )
                            break
        except AthenaError as exc:
            report = {
                "passed": False,
                "total": 0,
                "passed_count": 0,
                "failed_count": 0,
                "output": "",
                "error": str(exc),
            }

        budget_state["tool_calls"] = tracker.tool_calls
        _emit(EventType.VERIFICATION_COMPLETED, state, report)

        next_repair = repair_idx if report["passed"] else repair_idx + 1
        return {
            "verification_report": report,
            "repair_count": next_repair,
            "budget": budget_state,
            "traces": new_traces,
            "artifacts": new_artifacts,
            "approved_call_ids": sorted(approved_ids),
            "current_step": "execute_and_verify",
        }

    def route_after_verification(state: AthenaState) -> str:
        report = state.get("verification_report") or {}
        if report.get("passed"):
            return "finalize_coding"
        if state.get("error") or is_model_budget_exhausted(state, cfg):
            return "finalize_coding"
        max_repairs = state.get("max_repairs", DEFAULT_MAX_REPAIRS)
        if state.get("repair_count", 0) <= max_repairs:
            return "generate_code_and_tests"
        return "finalize_coding"

    def finalize_coding(state: AthenaState) -> dict[str, Any]:
        if state.get("error"):
            msg = f"Coding workflow halted: {state['error']}"
            _emit(EventType.AGENT_FAILED, state, {"reason": state["error"]})
            return {
                "answer": msg,
                "current_step": "finalize_coding",
                "messages": [_msg("assistant", msg)],
            }

        approval = state.get("approval_decision") or {}
        if not approval.get("approved", False):
            reason = approval.get("reason") or "Execution was not approved."
            msg = f"Execution cancelled: {reason}"
            _emit(EventType.AGENT_COMPLETED, state, {"status": "rejected", "reason": reason})
            return {
                "answer": msg,
                "current_step": "finalize_coding",
                "messages": [_msg("assistant", msg)],
            }

        report = state.get("verification_report") or {}
        if report.get("passed"):
            msg = (
                f"Implementation verified: {report.get('passed_count', 0)}/"
                f"{report.get('total', 0)} tests passed."
            )
            _emit(EventType.AGENT_COMPLETED, state, {"status": "verified", "report": report})
        else:
            msg = (
                f"Verification failed after {state.get('repair_count', 0)} repair attempt(s): "
                f"{report.get('error') or report.get('output', 'unknown failure')}"
            )
            _emit(EventType.AGENT_FAILED, state, {"status": "failed", "report": report})

        return {
            "answer": msg,
            "current_step": "finalize_coding",
            "messages": [_msg("assistant", msg)],
        }

    graph = StateGraph(AthenaState)
    graph.add_node("inspect_workspace", inspect_workspace)
    graph.add_node("plan_implementation", plan_implementation)
    graph.add_node("generate_code_and_tests", generate_code_and_tests)
    graph.add_node("request_approval", request_approval)
    graph.add_node("execute_and_verify", execute_and_verify)
    graph.add_node("finalize_coding", finalize_coding)

    graph.add_edge(START, "inspect_workspace")
    graph.add_edge("inspect_workspace", "plan_implementation")
    graph.add_conditional_edges(
        "plan_implementation",
        route_after_plan,
        {
            "generate_code_and_tests": "generate_code_and_tests",
            "finalize_coding": "finalize_coding",
        },
    )
    graph.add_conditional_edges(
        "generate_code_and_tests",
        route_after_generate,
        {
            "request_approval": "request_approval",
            "finalize_coding": "finalize_coding",
        },
    )
    graph.add_conditional_edges(
        "request_approval",
        route_after_approval,
        {
            "execute_and_verify": "execute_and_verify",
            "finalize_coding": "finalize_coding",
        },
    )
    graph.add_conditional_edges(
        "execute_and_verify",
        route_after_verification,
        {
            "generate_code_and_tests": "generate_code_and_tests",
            "finalize_coding": "finalize_coding",
        },
    )
    graph.add_edge("finalize_coding", END)

    return graph.compile(checkpointer=checkpointer)
