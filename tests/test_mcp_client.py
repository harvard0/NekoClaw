from __future__ import annotations

import pytest

from nekoclaw.mcp.client import MCPManager
from nekoclaw.mcp.config import MCPServerConfig


def test_manager_from_config_empty() -> None:
    manager = MCPManager.from_config([])
    assert manager.is_running is False
    assert manager.server_names == []


def test_manager_shutdown_without_start_is_noop() -> None:
    manager = MCPManager.from_config([])
    manager.shutdown()  # should not raise


def test_manager_is_running_false_initially() -> None:
    manager = MCPManager.from_config([
        MCPServerConfig(name="test", command="echo"),
    ])
    assert manager.is_running is False


def test_manager_list_all_tools_empty_when_not_started() -> None:
    manager = MCPManager.from_config([
        MCPServerConfig(name="test", command="echo"),
    ])
    assert manager.list_all_tools() == []


def test_manager_double_shutdown_is_idempotent() -> None:
    manager = MCPManager.from_config([])
    manager.start()
    manager.shutdown()
    manager.shutdown()  # should not raise
    assert manager.is_running is False
