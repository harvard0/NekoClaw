from __future__ import annotations

import json
from pathlib import Path

from nekoclaw.mcp.config import MCPServerConfig, find_mcp_config_path, load_mcp_config


def test_load_valid_config(tmp_path: Path) -> None:
    config = {
        "mcpServers": {
            "fs": {
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
                "env": {"DEBUG": "1"},
            },
            "sqlite": {
                "command": "uvx",
                "args": ["mcp-server-sqlite"],
            },
        }
    }
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    result = load_mcp_config(path)

    assert len(result) == 2
    assert result[0].name == "fs"
    assert result[0].command == "npx"
    assert result[0].args == ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
    assert result[0].env == {"DEBUG": "1"}
    assert result[1].name == "sqlite"
    assert result[1].command == "uvx"
    assert result[1].args == ["mcp-server-sqlite"]
    assert result[1].env == {}


def test_load_missing_file_returns_empty(tmp_path: Path) -> None:
    result = load_mcp_config(tmp_path / "nonexistent.json")
    assert result == []


def test_load_empty_mcp_servers_returns_empty(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    path.write_text('{"mcpServers": {}}', encoding="utf-8")

    result = load_mcp_config(path)
    assert result == []


def test_load_invalid_json_returns_empty(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    path.write_text("not json", encoding="utf-8")

    result = load_mcp_config(path)
    assert result == []


def test_load_skips_server_missing_command(tmp_path: Path) -> None:
    config = {
        "mcpServers": {
            "bad": {"args": ["something"]},
            "good": {"command": "echo"},
        }
    }
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    result = load_mcp_config(path)

    assert len(result) == 1
    assert result[0].name == "good"


def test_server_config_defaults() -> None:
    cfg = MCPServerConfig(name="test", command="echo")
    assert cfg.args == []
    assert cfg.env == {}


def test_find_mcp_config_in_workspace(tmp_path: Path) -> None:
    config_dir = tmp_path / ".agents"
    config_dir.mkdir()
    config_file = config_dir / "mcp.json"
    config_file.write_text('{"mcpServers": {}}', encoding="utf-8")

    result = find_mcp_config_path(workspace=tmp_path)

    assert result is not None
    assert result == config_file


def test_find_mcp_config_falls_back_to_cwd(tmp_path: Path, monkeypatch) -> None:
    config_dir = tmp_path / ".agents"
    config_dir.mkdir()
    config_file = config_dir / "mcp.json"
    config_file.write_text('{"mcpServers": {}}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    # No workspace, but cwd has .agents/mcp.json
    result = find_mcp_config_path()

    assert result is not None
    assert result == config_file


def test_find_mcp_config_walks_up_parent(tmp_path: Path, monkeypatch) -> None:
    config_dir = tmp_path / ".agents"
    config_dir.mkdir()
    config_file = config_dir / "mcp.json"
    config_file.write_text('{"mcpServers": {}}', encoding="utf-8")
    child = tmp_path / "sub" / "dir"
    child.mkdir(parents=True)
    monkeypatch.chdir(child)

    # No workspace, cwd is deep child — should walk up to find mcp.json
    result = find_mcp_config_path()

    assert result is not None
    assert result == config_file


def test_find_mcp_config_workspace_takes_priority_over_cwd(tmp_path: Path, monkeypatch) -> None:
    # Workspace has its own mcp.json
    ws = tmp_path / "workspace"
    ws_config = ws / ".agents"
    ws_config.mkdir(parents=True)
    ws_file = ws_config / "mcp.json"
    ws_file.write_text('{"mcpServers": {"ws": {"command": "echo"}}}', encoding="utf-8")
    # Cwd has a different mcp.json
    cwd_config = tmp_path / ".agents"
    cwd_config.mkdir(parents=True, exist_ok=True)
    cwd_file = cwd_config / "mcp.json"
    cwd_file.write_text('{"mcpServers": {"cwd": {"command": "echo"}}}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = find_mcp_config_path(workspace=ws)

    assert result == ws_file


def test_find_mcp_config_returns_none_when_no_workspace(tmp_path: Path, monkeypatch) -> None:
    # Use a tmpdir with no .agents/mcp.json in any parent
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    monkeypatch.chdir(isolated)
    result = find_mcp_config_path()
    assert result is None
