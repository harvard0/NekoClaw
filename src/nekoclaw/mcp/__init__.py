"""MCP Client integration for NekoClaw."""
from __future__ import annotations

from nekoclaw.mcp.client import MCPManager, MCPToolDef
from nekoclaw.mcp.config import MCPServerConfig, find_mcp_config_path, load_mcp_config
from nekoclaw.mcp.tools import build_mcp_catalog, build_mcp_tools

__all__ = [
    "MCPManager",
    "MCPToolDef",
    "MCPServerConfig",
    "build_mcp_catalog",
    "build_mcp_tools",
    "find_mcp_config_path",
    "load_mcp_config",
]
