import pytest
from pydantic import BaseModel

from athena.core.harness.errors import ToolError
from athena.tools import Permission, ToolDefinition, ToolRegistry


class _ReadInput(BaseModel):
    path: str


class _ReadOutput(BaseModel):
    content: str


class _SearchInput(BaseModel):
    query: str


class _SearchOutput(BaseModel):
    hits: list[str]


def _make_read_tool() -> ToolDefinition:
    return ToolDefinition(
        name="read_file",
        description="Read a file from workspace.",
        input_schema=_ReadInput,
        output_schema=_ReadOutput,
        handler=lambda args: _ReadOutput(content=f"read:{args.path}"),
        permission=Permission.READ,
        timeout_seconds=15.0,
        path_fields=("path",),
    )


def _make_search_tool() -> ToolDefinition:
    return ToolDefinition(
        name="search_paper",
        description="Search paper chunks.",
        input_schema=_SearchInput,
        output_schema=_SearchOutput,
        handler=lambda args: _SearchOutput(hits=[args.query]),
        permission=Permission.SEARCH,
    )


def test_permission_enum_values() -> None:
    assert {p.name for p in Permission} == {
        "READ",
        "SEARCH",
        "WRITE",
        "EXECUTE",
        "INSTALL",
        "NETWORK",
        "DELETE",
    }


def test_tool_definition_validation_and_openai_schema() -> None:
    tool = _make_read_tool()
    schema = tool.to_openai_schema()
    assert schema["type"] == "function"
    assert schema["function"]["name"] == "read_file"
    assert "path" in schema["function"]["parameters"]["properties"]

    with pytest.raises(ValueError, match="non-empty"):
        ToolDefinition(
            name="  ",
            description="bad",
            input_schema=_ReadInput,
            output_schema=_ReadOutput,
            handler=lambda x: x,
            permission=Permission.READ,
        )

    with pytest.raises(ValueError, match="positive"):
        ToolDefinition(
            name="bad_timeout",
            description="bad",
            input_schema=_ReadInput,
            output_schema=_ReadOutput,
            handler=lambda x: x,
            permission=Permission.READ,
            timeout_seconds=0,
        )

    with pytest.raises(TypeError, match="BaseModel"):
        ToolDefinition(
            name="bad_schema",
            description="bad",
            input_schema=dict,  # type: ignore[arg-type]
            output_schema=_ReadOutput,
            handler=lambda x: x,
            permission=Permission.READ,
        )


def test_registry_register_lookup_and_permission_filtering() -> None:
    read_tool = _make_read_tool()
    search_tool = _make_search_tool()
    write_tool = ToolDefinition(
        name="write_file",
        description="Write a file.",
        input_schema=_ReadInput,
        output_schema=_ReadOutput,
        handler=lambda args: _ReadOutput(content="ok"),
        permission=Permission.WRITE,
        requires_approval=True,
    )

    registry = ToolRegistry([read_tool, search_tool, write_tool])
    assert len(registry) == 3
    assert "read_file" in registry
    assert registry.has("search_paper")
    assert registry.get("write_file") is write_tool

    with pytest.raises(ToolError, match="already registered"):
        registry.register(read_tool)

    registry.register(read_tool, overwrite=True)

    with pytest.raises(ToolError, match="Unknown tool"):
        registry.get("nonexistent")

    read_only = registry.for_permissions([Permission.READ, Permission.SEARCH])
    assert [t.name for t in read_only.list_tools()] == ["read_file", "search_paper"]

    openai_tools = registry.to_openai_tools(allowed_permissions=[Permission.READ])
    assert len(openai_tools) == 1
    assert openai_tools[0]["function"]["name"] == "read_file"
