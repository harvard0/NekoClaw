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

_DEFAULT_MCP_CONFIG = Path(".agents/mcp.json")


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


def find_mcp_config_path(workspace: Path | None = None) -> Path | None:
    """Find the MCP config file path.

    Resolution order (same as Skill system):
    1. workspace / .agents/mcp.json
    2. cwd / .agents/mcp.json
    3. Walk up cwd parents looking for .agents/mcp.json

    Args:
        workspace: Current workspace path, checked first.

    Returns:
        Path to mcp.json if found, None otherwise.
    """
    # Priority 1: workspace
    if workspace is not None:
        candidate = workspace / _DEFAULT_MCP_CONFIG
        if candidate.is_file():
            return candidate

    # Priority 2: cwd, then walk up
    cwd = Path.cwd()
    candidate = cwd / _DEFAULT_MCP_CONFIG
    if candidate.is_file():
        return candidate

    for parent in cwd.parents:
        candidate = parent / _DEFAULT_MCP_CONFIG
        if candidate.is_file():
            return candidate

    return None
