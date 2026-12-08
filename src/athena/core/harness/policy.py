from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from athena.core.harness.errors import PolicyDeniedError
from athena.tools.base import Permission, ToolDefinition

DEFAULT_PATH_FIELDS: tuple[str, ...] = (
    "path",
    "file_path",
    "target_path",
    "source_path",
    "directory",
    "dir_path",
    "paths",
)

DEFAULT_APPROVAL_PERMISSIONS: frozenset[Permission] = frozenset(
    {
        Permission.EXECUTE,
        Permission.INSTALL,
        Permission.NETWORK,
        Permission.DELETE,
    }
)


@dataclass(frozen=True)
class PolicyContext:
    """Execution-time security context evaluated by PolicyEngine."""

    workspace_root: Path | None = None
    allowed_permissions: frozenset[Permission] | None = None
    denied_permissions: frozenset[Permission] = frozenset()
    approval_required_permissions: frozenset[Permission] = DEFAULT_APPROVAL_PERMISSIONS
    require_approval_for_writes: bool = False
    approved_call_ids: frozenset[str] = frozenset()
    rejected_call_ids: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PolicyDecision:
    """Outcome of a PolicyEngine authorization evaluation."""

    allowed: bool
    requires_approval: bool = False
    reason: str = ""
    checked_paths: tuple[Path, ...] = field(default_factory=tuple)


class PolicyEngine:
    """Enforces permission boundaries, workspace path containment, and approval rules."""

    def __init__(self, path_fields: tuple[str, ...] = DEFAULT_PATH_FIELDS) -> None:
        self._default_path_fields = frozenset(path_fields)

    def evaluate(
        self,
        tool_def: ToolDefinition,
        args: BaseModel | Mapping[str, Any],
        context: PolicyContext | None = None,
    ) -> PolicyDecision:
        """Evaluate whether a tool invocation is permitted under context."""
        ctx = context or PolicyContext()

        if tool_def.permission in ctx.denied_permissions:
            return PolicyDecision(
                allowed=False,
                reason=(
                    f"Permission '{tool_def.permission.value}' is explicitly denied "
                    f"for tool '{tool_def.name}'."
                ),
            )

        if (
            ctx.allowed_permissions is not None
            and tool_def.permission not in ctx.allowed_permissions
        ):
            return PolicyDecision(
                allowed=False,
                reason=(
                    f"Permission '{tool_def.permission.value}' for tool '{tool_def.name}' "
                    "is not in allowed_permissions."
                ),
            )

        arg_map = args.model_dump() if isinstance(args, BaseModel) else dict(args)
        checked_paths, path_error = self._validate_workspace_paths(
            tool_def=tool_def,
            arg_map=arg_map,
            workspace_root=ctx.workspace_root,
        )
        if path_error is not None:
            return PolicyDecision(allowed=False, reason=path_error)

        requires_approval = (
            tool_def.requires_approval
            or tool_def.permission in ctx.approval_required_permissions
            or (ctx.require_approval_for_writes and tool_def.permission == Permission.WRITE)
        )
        reason = (
            f"Approval required for '{tool_def.name}' ({tool_def.permission.value})."
            if requires_approval
            else "Authorized."
        )
        return PolicyDecision(
            allowed=True,
            requires_approval=requires_approval,
            reason=reason,
            checked_paths=tuple(checked_paths),
        )

    def authorize(
        self,
        tool_def: ToolDefinition,
        args: BaseModel | Mapping[str, Any],
        context: PolicyContext | None = None,
    ) -> PolicyDecision:
        """Authorize a tool call or raise PolicyDeniedError if blocked."""
        decision = self.evaluate(tool_def, args, context)
        if not decision.allowed:
            raise PolicyDeniedError(decision.reason)
        return decision

    def _validate_workspace_paths(
        self,
        tool_def: ToolDefinition,
        arg_map: dict[str, Any],
        workspace_root: Path | None,
    ) -> tuple[list[Path], str | None]:
        fields_to_check = list(tool_def.path_fields) + [
            key
            for key in arg_map
            if key in self._default_path_fields and key not in tool_def.path_fields
        ]
        raw_entries: list[tuple[str, str | Path]] = []
        for field_name in fields_to_check:
            if field_name not in arg_map:
                continue
            value = arg_map[field_name]
            if value is None:
                continue
            if isinstance(value, (str, Path)):
                raw_entries.append((field_name, value))
            elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
                for item in value:
                    if not isinstance(item, (str, Path)):
                        return [], (
                            f"Invalid path item in '{field_name}' for tool '{tool_def.name}'."
                        )
                    raw_entries.append((field_name, item))
            else:
                return [], f"Invalid path value in '{field_name}' for tool '{tool_def.name}'."

        if not raw_entries:
            return [], None

        if workspace_root is None:
            return [], (
                f"Tool '{tool_def.name}' requires workspace_root in PolicyContext "
                "for path validation."
            )

        resolved_root = workspace_root.resolve()
        resolved_paths: list[Path] = []
        for field_name, raw_value in raw_entries:
            raw_str = str(raw_value)
            if not raw_str.strip() or "\x00" in raw_str:
                return [], (
                    f"Path argument '{field_name}' for tool '{tool_def.name}' is invalid."
                )
            candidate = (resolved_root / Path(raw_str)).resolve()
            if not candidate.is_relative_to(resolved_root):
                return [], (
                    f"Path '{raw_str}' in '{field_name}' escapes workspace root "
                    f"'{resolved_root}'."
                )
            resolved_paths.append(candidate)

        return resolved_paths, None
