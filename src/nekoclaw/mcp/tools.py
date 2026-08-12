"""Convert MCP tools to LangChain StructuredTool objects.

Each MCP tool becomes a StructuredTool with:
- name: {server}__{tool} (double underscore)
- description: MCP tool description + parameter summary
- func: sync wrapper calling MCPManager.call_tool()
"""
from __future__ import annotations

from typing import Any

from langchain_core.tools import StructuredTool

from nekoclaw.mcp.client import MCPManager, MCPToolDef


def build_mcp_tools(manager: MCPManager) -> list[StructuredTool]:
    """Build LangChain StructuredTools from all connected MCP servers.

    Results are cached on the manager — repeated calls return the same
    list without rebuilding StructuredTool objects.

    Args:
        manager: A started MCPManager instance.

    Returns:
        List of StructuredTool objects, one per MCP tool.
        Empty list if manager is not running or has no tools.
    """
    if not manager.is_running:
        return []

    # Return cached tools if available
    if manager._cached_tools is not None:
        return manager._cached_tools

    tools = [_build_single_tool(manager, tool_def) for tool_def in manager.list_all_tools()]
    manager._cached_tools = tools
    return tools


def build_mcp_catalog(mcp_tools: list[StructuredTool]) -> str:
    """Build a human-readable catalog of MCP tools for prompt injection.

    Args:
        mcp_tools: List of MCP StructuredTool objects.

    Returns:
        Formatted markdown string, or empty string if no tools.
    """
    if not mcp_tools:
        return ""
    lines = ["\n\n## Available MCP Tools"]
    for tool in mcp_tools:
        first_line = tool.description.split("\n")[0]
        lines.append(f"- **{tool.name}**: {first_line}")
    return "\n".join(lines)


def _build_single_tool(manager: MCPManager, tool_def: MCPToolDef) -> StructuredTool:
    """Convert a single MCP tool to a StructuredTool."""
    name = _mcp_tool_name(tool_def.server_name, tool_def.name)
    description = _schema_to_description(tool_def.description, tool_def.input_schema)

    server = tool_def.server_name
    tool = tool_def.name

    def _call(**kwargs: Any) -> Any:
        return manager.call_tool(server, tool, kwargs)

    return StructuredTool.from_function(
        name=name,
        func=_call,
        description=description,
        args_schema=tool_def.input_schema,
        infer_schema=False,
    )


def _mcp_tool_name(server_name: str, tool_name: str) -> str:
    """Format the LangChain tool name: {server}__{tool}."""
    return f"{server_name}__{tool_name}"


def _schema_to_description(description: str, schema: dict[str, Any]) -> str:
    """Build a tool description from MCP tool description + input schema."""
    parts = [description] if description else []

    properties = schema.get("properties", {})
    required = set(schema.get("required", []))

    if properties:
        param_lines = []
        for param_name, param_info in properties.items():
            param_type = param_info.get("type", "any")
            param_desc = param_info.get("description", "")
            req = " (required)" if param_name in required else ""
            line = f"- {param_name}: {param_type}{req}"
            if param_desc:
                line += f" — {param_desc}"
            param_lines.append(line)
        if param_lines:
            parts.append("Parameters:\n" + "\n".join(param_lines))

    return "\n\n".join(parts) if parts else f"MCP tool from server"
