"""Integration test for MCP client with a real MCP server.

Requires: npx and @modelcontextprotocol/server-everything (or a simpler server).
Skips if npx is not available.
"""
from __future__ import annotations

import shutil
import pytest
from pathlib import Path

from nekoclaw.mcp.config import MCPServerConfig, load_mcp_config
from nekoclaw.mcp.client import MCPManager
from nekoclaw.mcp.tools import build_mcp_tools


@pytest.fixture
def mcp_config_path() -> Path:
    """Path to a test mcp.json, or skip if not available."""
    config_path = Path(".agents/mcp.json")
    if not config_path.exists():
        pytest.skip("no .agents/mcp.json found")
    return config_path


def test_mcp_manager_starts_and_lists_tools(mcp_config_path: Path) -> None:
    """Start real MCP servers and verify tools are discovered."""
    configs = load_mcp_config(mcp_config_path)
    if not configs:
        pytest.skip("no mcp servers configured")

    manager = MCPManager.from_config(configs)
    try:
        manager.start()
        assert manager.is_running is True

        tools = manager.list_all_tools()
        # We just verify we get some tools; exact count depends on config
        assert len(tools) > 0

        # Verify tool structure
        for tool in tools:
            assert tool.server_name
            assert tool.name
            assert tool.description

        # Verify build_mcp_tools works
        langchain_tools = build_mcp_tools(manager)
        assert len(langchain_tools) == len(tools)
        for lt in langchain_tools:
            assert "__" in lt.name
    finally:
        manager.shutdown()
    assert manager.is_running is False
