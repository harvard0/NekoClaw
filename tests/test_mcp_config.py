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


def test_find_mcp_config_returns_none_when_no_workspace(tmp_path: Path, monkeypatch) -> None:
    # Use a tmpdir with no .agents/mcp.json in any parent
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    monkeypatch.chdir(isolated)
    result = find_mcp_config_path()
    assert result is None
