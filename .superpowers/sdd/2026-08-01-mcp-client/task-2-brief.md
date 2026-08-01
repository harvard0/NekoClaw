# Task 2: Config parser — `src/nekoclaw/mcp/config.py`

**Files:**
- Create: `src/nekoclaw/mcp/__init__.py`
- Create: `src/nekoclaw/mcp/config.py`
- Create: `tests/test_mcp_config.py`

**Interfaces:**
- Produces: `MCPServerConfig` dataclass, `load_mcp_config(path: Path) -> list[MCPServerConfig]`

## Steps

### Step 1: Write failing tests

```python
# tests/test_mcp_config.py
from __future__ import annotations

import json
from pathlib import Path

from nekoclaw.mcp.config import MCPServerConfig, load_mcp_config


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
```

### Step 2: Run tests to verify they fail

Run: `uv run pytest tests/test_mcp_config.py -v`
Expected: FAIL (module not found)

### Step 3: Create the mcp package and config module

```python
# src/nekoclaw/mcp/__init__.py
"""MCP Client integration for NekoClaw."""
from __future__ import annotations
```

```python
# src/nekoclaw/mcp/config.py
"""MCP configuration parser.

Reads .agents/mcp.json and produces a list of MCPServerConfig objects.
Missing or malformed files return an empty list (no error).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class MCPServerConfig:
    """Configuration for a single MCP server."""
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


def load_mcp_config(path: Path) -> list[MCPServerConfig]:
    """Load MCP server configurations from a JSON file.

    Args:
        path: Path to the mcp.json config file.

    Returns:
        List of valid MCPServerConfig objects.
        Returns empty list if file is missing, invalid, or has no servers.
    """
    if not path.exists() or not path.is_file():
        return []

    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("failed to load mcp config %s: %s", path, exc)
        return []

    if not isinstance(data, dict):
        return []

    servers_raw = data.get("mcpServers")
    if not isinstance(servers_raw, dict):
        return []

    configs: list[MCPServerConfig] = []
    for name, entry in servers_raw.items():
        if not isinstance(entry, dict):
            continue
        command = entry.get("command")
        if not command or not isinstance(command, str):
            logger.warning("mcp server %r missing command, skipping", name)
            continue
        args = entry.get("args") or []
        env = entry.get("env") or {}
        configs.append(MCPServerConfig(
            name=name,
            command=command,
            args=list(args) if isinstance(args, list) else [],
            env=dict(env) if isinstance(env, dict) else {},
        ))

    return configs
```

### Step 4: Run tests to verify they pass

Run: `uv run pytest tests/test_mcp_config.py -v`
Expected: 6 PASS

### Step 5: Commit

```bash
git add src/nekoclaw/mcp/__init__.py src/nekoclaw/mcp/config.py tests/test_mcp_config.py
git commit -m "feat(mcp): add config parser for .agents/mcp.json"
```
