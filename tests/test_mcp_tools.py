from __future__ import annotations

from unittest.mock import MagicMock

from nekoclaw.mcp.client import MCPManager, MCPToolDef
from nekoclaw.mcp.tools import build_mcp_tools, _mcp_tool_name, _schema_to_description


def test_build_mcp_tools_empty_when_not_running() -> None:
    manager = MagicMock(spec=MCPManager)
    manager.is_running = False
    manager.list_all_tools.return_value = []

    tools = build_mcp_tools(manager)
    assert tools == []


def test_build_mcp_tools_empty_when_no_tools() -> None:
    manager = MagicMock(spec=MCPManager)
    manager.is_running = True
    manager.list_all_tools.return_value = []

    tools = build_mcp_tools(manager)
    assert tools == []


def test_build_mcp_tools_converts_tool() -> None:
    manager = MagicMock(spec=MCPManager)
    manager.is_running = True
    manager.list_all_tools.return_value = [
        MCPToolDef(
            server_name="fs",
            name="read_file",
            description="Read a file from disk",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path"},
                },
                "required": ["path"],
            },
        )
    ]
    manager.call_tool.return_value = {"ok": True, "content": "file contents"}

    tools = build_mcp_tools(manager)

    assert len(tools) == 1
    tool = tools[0]
    assert tool.name == "fs__read_file"
    assert "Read a file" in tool.description

    result = tool.invoke({"path": "/tmp/test.txt"})
    assert result["ok"] is True
    manager.call_tool.assert_called_once_with("fs", "read_file", {"path": "/tmp/test.txt"})


def test_mcp_tool_name_formatting() -> None:
    assert _mcp_tool_name("fs", "read_file") == "fs__read_file"
    assert _mcp_tool_name("my-server", "tool-name") == "my-server__tool-name"


def test_schema_to_description_extracts_params() -> None:
    schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path"},
            "limit": {"type": "integer"},
        },
        "required": ["path"],
    }
    desc = _schema_to_description("Read a file", schema)
    assert "Read a file" in desc
    assert "path" in desc
    assert "required" in desc.lower()


def test_build_mcp_tools_handles_call_error() -> None:
    manager = MagicMock(spec=MCPManager)
    manager.is_running = True
    manager.list_all_tools.return_value = [
        MCPToolDef(
            server_name="test",
            name="fail_tool",
            description="A tool that fails",
            input_schema={"type": "object", "properties": {}},
        )
    ]
    manager.call_tool.return_value = {"ok": False, "error": "server crashed"}

    tools = build_mcp_tools(manager)
    result = tools[0].invoke({})

    assert result["ok"] is False
    assert "server crashed" in result["error"]
