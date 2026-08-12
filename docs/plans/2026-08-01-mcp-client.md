# MCP Client Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add MCP Client support so codeAgent can call tools from external MCP Servers configured in `.agents/mcp.json`.

**Architecture:** New `src/nekoclaw/mcp/` package with config parsing, async MCP session management via a background thread, and LangChain StructuredTool conversion. MCP tools are merged into codeAgent's tool list at runtime.

**Tech Stack:** `mcp` Python SDK, `langchain-core` StructuredTool, stdio transport, asyncio background thread

## Global Constraints

- Python ≥ 3.13
- `mcp` SDK version from PyPI (latest stable)
- All MCP tools use `{server}__{tool}` naming with double underscore
- Missing `.agents/mcp.json` = no MCP tools, no error
- No approval required for MCP tool calls

---

### Task 1: Add `mcp` dependency

**Files:**
- Modify: `pyproject.toml`

- [ ] **Step 1: Add mcp to dependencies**

```toml
# In pyproject.toml dependencies list, add:
"mcp>=1.0.0",
```

- [ ] **Step 2: Install the dependency**

Run: `uv sync`

Expected: installs successfully

- [ ] **Step 3: Verify import works**

Run: `uv run python -c "from mcp import ClientSession, StdioServerParameters; print('mcp ok')"`

Expected: prints `mcp ok`

- [ ] **Step 4: Commit**

```bash
git add pyproject.toml uv.lock
git commit -m "build: add mcp SDK dependency"
```

---

### Task 2: Config parser — `src/nekoclaw/mcp/config.py`

**Files:**
- Create: `src/nekoclaw/mcp/__init__.py`
- Create: `src/nekoclaw/mcp/config.py`
- Create: `tests/test_mcp_config.py`

**Interfaces:**
- Produces: `MCPServerConfig` dataclass, `load_mcp_config(path: Path) -> list[MCPServerConfig]`

- [ ] **Step 1: Write failing tests**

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

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_mcp_config.py -v`

Expected: FAIL (module not found)

- [ ] **Step 3: Create the mcp package and config module**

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

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_mcp_config.py -v`

Expected: 6 PASS

- [ ] **Step 5: Commit**

```bash
git add src/nekoclaw/mcp/__init__.py src/nekoclaw/mcp/config.py tests/test_mcp_config.py
git commit -m "feat(mcp): add config parser for .agents/mcp.json"
```

---

### Task 3: MCP Manager — `src/nekoclaw/mcp/client.py`

**Files:**
- Create: `src/nekoclaw/mcp/client.py`
- Create: `tests/test_mcp_client.py`

**Interfaces:**
- Consumes: `MCPServerConfig` from Task 2
- Produces: `MCPManager` class with `start()`, `shutdown()`, `list_all_tools()`, `call_tool()`, `is_running` property

- [ ] **Step 1: Write failing tests**

```python
# tests/test_mcp_client.py
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nekoclaw.mcp.client import MCPManager, MCPServerHandle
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_mcp_client.py -v`

Expected: FAIL (module not found)

- [ ] **Step 3: Implement MCPManager**

```python
# src/nekoclaw/mcp/client.py
"""MCP client manager.

Manages MCP server subprocess lifecycles and async sessions.
Provides sync wrappers for tool listing and calling.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from nekoclaw.mcp.config import MCPServerConfig

logger = logging.getLogger(__name__)


@dataclass
class MCPToolDef:
    """A tool exposed by an MCP server."""
    server_name: str
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class MCPServerHandle:
    """Internal handle for a running MCP server."""
    config: MCPServerConfig
    session: ClientSession | None = None
    tools: list[MCPToolDef] = field(default_factory=list)
    _context: Any = None  # async context manager stack


class MCPManager:
    """Manages multiple MCP server connections.

    Lifecycle:
        1. MCPManager.from_config(configs) — create
        2. manager.start() — start all servers, discover tools
        3. manager.list_all_tools() / manager.call_tool() — use
        4. manager.shutdown() — cleanup
    """

    def __init__(self, configs: list[MCPServerConfig]) -> None:
        self._configs = configs
        self._servers: dict[str, MCPServerHandle] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._running = False

    @classmethod
    def from_config(cls, configs: list[MCPServerConfig]) -> MCPManager:
        return cls(configs)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def server_names(self) -> list[str]:
        return [c.name for c in self._configs]

    def start(self) -> None:
        """Start all MCP servers and discover their tools."""
        if self._running:
            return
        if not self._configs:
            return

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

        # Run the async startup in the background loop
        future = asyncio.run_coroutine_threadsafe(self._start_all(), self._loop)
        try:
            future.result(timeout=30)
        except Exception:
            logger.exception("failed to start MCP servers")
            self.shutdown()
            return

        self._running = True

    def shutdown(self) -> None:
        """Close all sessions and stop the event loop."""
        if self._loop is not None and self._loop.is_running():
            future = asyncio.run_coroutine_threadsafe(self._shutdown_all(), self._loop)
            try:
                future.result(timeout=10)
            except Exception:
                logger.exception("error during MCP shutdown")
            self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread is not None:
                self._thread.join(timeout=5)
        self._running = False
        self._servers.clear()
        self._loop = None
        self._thread = None

    def list_all_tools(self) -> list[MCPToolDef]:
        """Return all discovered tools from all connected servers."""
        if not self._running:
            return []
        tools = []
        for handle in self._servers.values():
            tools.extend(handle.tools)
        return tools

    def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Call a tool on a specific server. Returns the result content."""
        if not self._running or self._loop is None:
            return {"ok": False, "error": "MCPManager is not running"}
        handle = self._servers.get(server_name)
        if handle is None or handle.session is None:
            return {"ok": False, "error": f"server {server_name!r} not connected"}
        future = asyncio.run_coroutine_threadsafe(
            self._call_tool(handle, tool_name, arguments),
            self._loop,
        )
        try:
            return future.result(timeout=60)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # --- internal async methods ---

    def _run_loop(self) -> None:
        if self._loop is not None:
            self._loop.run_forever()

    async def _start_all(self) -> None:
        for config in self._configs:
            try:
                await self._start_server(config)
            except Exception:
                logger.exception("failed to start mcp server %r", config.name)

    async def _start_server(self, config: MCPServerConfig) -> None:
        params = StdioServerParameters(
            command=config.command,
            args=config.args,
            env=config.env or None,
        )
        # stdio_client is an async context manager
        # We need to enter it and keep it alive
        cm = stdio_client(params)
        read_stream, write_stream = await cm.__aenter__()
        session = ClientSession(read_stream, write_stream)
        await session.__aenter__()
        await session.initialize()

        # Discover tools
        tools_result = await session.list_tools()
        tools = []
        for t in tools_result.tools:
            tools.append(MCPToolDef(
                server_name=config.name,
                name=t.name,
                description=t.description or "",
                input_schema=t.inputSchema if isinstance(t.inputSchema, dict) else {},
            ))

        handle = MCPServerHandle(
            config=config,
            session=session,
            tools=tools,
            _context=cm,
        )
        self._servers[config.name] = handle
        logger.info("mcp server %r started with %d tools", config.name, len(tools))

    async def _shutdown_all(self) -> None:
        for name, handle in self._servers.items():
            try:
                if handle.session is not None:
                    await handle.session.__aexit__(None, None, None)
                if handle._context is not None:
                    await handle._context.__aexit__(None, None, None)
            except Exception:
                logger.exception("error closing mcp server %r", name)

    async def _call_tool(self, handle: MCPServerHandle, tool_name: str, arguments: dict[str, Any]) -> Any:
        if handle.session is None:
            return {"ok": False, "error": "session not available"}
        result = await handle.session.call_tool(tool_name, arguments=arguments)
        # Extract content from MCP result
        contents = []
        for item in result.content:
            if hasattr(item, "text"):
                contents.append(item.text)
            else:
                contents.append(str(item))
        return {"ok": True, "content": "\n".join(contents)}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_mcp_client.py -v`

Expected: 4 PASS

- [ ] **Step 5: Commit**

```bash
git add src/nekoclaw/mcp/client.py tests/test_mcp_client.py
git commit -m "feat(mcp): add MCPManager with async session management"
```

---

### Task 4: Tool conversion — `src/nekoclaw/mcp/tools.py`

**Files:**
- Create: `src/nekoclaw/mcp/tools.py`
- Create: `tests/test_mcp_tools.py`

**Interfaces:**
- Consumes: `MCPManager`, `MCPToolDef` from Task 3
- Produces: `build_mcp_tools(manager: MCPManager) -> list[StructuredTool]`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_mcp_tools.py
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_mcp_tools.py -v`

Expected: FAIL (module not found)

- [ ] **Step 3: Implement tool conversion**

```python
# src/nekoclaw/mcp/tools.py
"""Convert MCP tools to LangChain StructuredTool objects.

Each MCP tool becomes a StructuredTool with:
- name: {server}__{tool} (double underscore)
- description: MCP tool description + parameter summary
- func: sync wrapper calling MCPManager.call_tool()
"""
from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import StructuredTool

from nekoclaw.mcp.client import MCPManager, MCPToolDef


def build_mcp_tools(manager: MCPManager) -> list[StructuredTool]:
    """Build LangChain StructuredTools from all connected MCP servers.

    Args:
        manager: An started MCPManager instance.

    Returns:
        List of StructuredTool objects, one per MCP tool.
        Empty list if manager is not running or has no tools.
    """
    if not manager.is_running:
        return []

    tools: list[StructuredTool] = []
    for tool_def in manager.list_all_tools():
        tools.append(_build_single_tool(manager, tool_def))
    return tools


def _build_single_tool(manager: MCPManager, tool_def: MCPToolDef) -> StructuredTool:
    """Convert a single MCP tool to a StructuredTool."""
    name = _mcp_tool_name(tool_def.server_name, tool_def.name)
    description = _schema_to_description(tool_def.description, tool_def.input_schema)

    def _call(arguments: dict[str, Any]) -> Any:
        return manager.call_tool(tool_def.server_name, tool_def.name, arguments)

    return StructuredTool.from_function(
        name=name,
        func=lambda arguments, _call=_call: _call(arguments),
        description=description,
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_mcp_tools.py -v`

Expected: 6 PASS

- [ ] **Step 5: Commit**

```bash
git add src/nekoclaw/mcp/tools.py tests/test_mcp_tools.py
git commit -m "feat(mcp): add MCP tool to LangChain StructuredTool conversion"
```

---

### Task 5: Integrate MCPManager into RuntimeState

**Files:**
- Modify: `src/nekoclaw/core/state.py`
- Modify: `tests/test_runtime.py`

**Interfaces:**
- Produces: `RuntimeState.mcp_manager: MCPManager | None` field

- [ ] **Step 1: Add mcp_manager field to RuntimeState**

In `src/nekoclaw/core/state.py`, add the import and field:

```python
# Add import at top:
from nekoclaw.mcp.client import MCPManager

# Add field to RuntimeState dataclass (after skill_registry):
mcp_manager: MCPManager | None = None
```

- [ ] **Step 2: Run existing tests to verify no breakage**

Run: `uv run pytest tests/test_runtime.py tests/test_tools.py -v`

Expected: All existing tests PASS (new field has default None, backward compatible)

- [ ] **Step 3: Commit**

```bash
git add src/nekoclaw/core/state.py
git commit -m "feat(core): add mcp_manager field to RuntimeState"
```

---

### Task 6: Wire MCPManager into create_runtime

**Files:**
- Modify: `src/nekoclaw/cli/app.py`

**Interfaces:**
- Consumes: `MCPManager.from_config()`, `load_mcp_config()` from Tasks 2-3
- Produces: MCPManager initialized and stored on RuntimeState

- [ ] **Step 1: Add MCP initialization to create_runtime**

In `src/nekoclaw/cli/app.py`, find the `create_runtime()` function and add MCP setup after SkillRegistry loading. The exact location depends on the current code structure. Add:

```python
# Add imports at top of file:
from nekoclaw.mcp.config import load_mcp_config
from nekoclaw.mcp.client import MCPManager

# In create_runtime(), after skill_registry is set up:
# Load and start MCP servers
mcp_config_path = Path(".agents/mcp.json")
mcp_configs = load_mcp_config(mcp_config_path)
mcp_manager = MCPManager.from_config(mcp_configs)
if mcp_configs:
    mcp_manager.start()
    # Log number of connected servers and tools
```

Set `runtime.mcp_manager = mcp_manager` after creating the RuntimeState.

- [ ] **Step 2: Add shutdown after task completion**

Find where the runtime lifecycle ends (after `stream_agent_events()` completes) and add:

```python
if runtime.mcp_manager is not None:
    runtime.mcp_manager.shutdown()
```

Also add this to the TUI session exit path.

- [ ] **Step 3: Run existing CLI tests**

Run: `uv run pytest tests/test_cli_smoke.py -v`

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add src/nekoclaw/cli/app.py
git commit -m "feat(cli): initialize and shutdown MCPManager in create_runtime"
```

---

### Task 7: Inject MCP tools into codeAgent

**Files:**
- Modify: `src/nekoclaw/agents/code_agent.py`

**Interfaces:**
- Consumes: `build_mcp_tools()` from Task 4, `RuntimeState.mcp_manager` from Task 5
- Produces: `mcp_tools` list, MCP tools available in codeAgent's tool list and prompt

- [ ] **Step 1: Add MCP tool import and merge**

In `src/nekoclaw/agents/code_agent.py`, in `run_code_agent()`. This task covers BOTH tool injection AND prompt catalog (Tasks 7+8 combined):

```python
# Add import at top:
from nekoclaw.mcp.tools import build_mcp_tools

# In run_code_agent(), after skill_tool is built and BEFORE model.bind_tools():
# 1. Build MCP tools
mcp_tools = build_mcp_tools(runtime.mcp_manager) if runtime.mcp_manager else []

# 2. Append MCP tool catalog to the system prompt
code_agent_prompt = inject_skills_into_state_prompt(state, CODE_AGENT_PROMPT)
if mcp_tools:
    mcp_catalog = "\n\n## Available MCP Tools\n"
    for tool in mcp_tools:
        first_line = tool.description.split("\n")[0]
        mcp_catalog += f"- **{tool.name}**: {first_line}\n"
    code_agent_prompt = code_agent_prompt + mcp_catalog

# 3. Bind all tools to the model
code_agent = model.bind_tools(build_tools(runtime) + mcp_tools + [_build_todo_update_tool(todos), skill_tool])

# 4. Update tools_dict to include MCP tools
tools_dict: dict[str, Any] = {tool.name: tool for tool in build_tools(runtime) + mcp_tools}
tools_dict["SkillLoadTool"] = skill_tool
```

- [ ] **Step 2: Run existing tests**

Run: `uv run pytest tests/test_tools.py tests/test_graph.py -v`

Expected: All PASS (MCP tools are empty when no manager configured)

- [ ] **Step 3: Commit**

```bash
git add src/nekoclaw/agents/code_agent.py
git commit -m "feat(agents): inject MCP tools into codeAgent tool list"
```

---

### Task 8: Integration test with real MCP server

**Files:**
- Create: `tests/test_mcp_integration.py`

**Interfaces:**
- End-to-end: config → MCPManager → tools → tool call

- [ ] **Step 1: Write integration test**

```python
# tests/test_mcp_integration.py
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
```

- [ ] **Step 2: Run the integration test**

Run: `uv run pytest tests/test_mcp_integration.py -v`

Expected: PASS (or SKIP if no `.agents/mcp.json` exists)

- [ ] **Step 3: Commit**

```bash
git add tests/test_mcp_integration.py
git commit -m "test(mcp): add integration test for MCP client"
```

---

### Task 9: Update exports and documentation

**Files:**
- Modify: `src/nekoclaw/mcp/__init__.py`
- Modify: `README.md`

- [ ] **Step 1: Update mcp package exports**

```python
# src/nekoclaw/mcp/__init__.py
"""MCP Client integration for NekoClaw."""
from __future__ import annotations

from nekoclaw.mcp.client import MCPManager, MCPToolDef
from nekoclaw.mcp.config import MCPServerConfig, load_mcp_config
from nekoclaw.mcp.tools import build_mcp_tools

__all__ = [
    "MCPManager",
    "MCPToolDef",
    "MCPServerConfig",
    "build_mcp_tools",
    "load_mcp_config",
]
```

- [ ] **Step 2: Add MCP section to README**

Add a section after the Skill system section:

```markdown
## MCP Client

NekoClaw supports connecting to external MCP (Model Context Protocol) servers,
giving codeAgent access to additional tools like database queries, filesystem
access, API integrations, and more.

### Configuration

Create `.agents/mcp.json` in your project root:

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/dir"],
      "env": {}
    },
    "sqlite": {
      "command": "uvx",
      "args": ["mcp-server-sqlite", "--db-path", "./data.db"]
    }
  }
}
```

### How It Works

1. On startup, NekoClaw reads `.agents/mcp.json` and starts each MCP server as a subprocess
2. Tools from all servers are discovered and converted to LangChain tools
3. codeAgent can call these tools alongside built-in tools (FileReadTool, BashTool, etc.)
4. MCP tools are named `{server}__{tool}` (e.g., `filesystem__read_file`)
5. Server subprocesses are shut down when the task completes or TUI exits

### Transport

Currently only **stdio** transport is supported (servers run as local subprocesses).
```

- [ ] **Step 3: Run full test suite**

Run: `uv run pytest -q`

Expected: All tests PASS

- [ ] **Step 4: Commit**

```bash
git add src/nekoclaw/mcp/__init__.py README.md
git commit -m "docs: add MCP Client documentation and exports"
```

---

## Implementation Notes (Post-Implementation)

> This section documents deviations from the original plan discovered during implementation.

### Task 4 Deviation: StructuredTool Schema Handling

The plan's lambda approach (`lambda arguments, _call=_call: _call(arguments)`) created a Pydantic wrapper field `arguments` via `StructuredTool.from_function`'s schema inference. Fixed by using `args_schema=tool_def.input_schema` with `infer_schema=False`.

### Task 6 Deviation: File Location

`create_runtime()` lives in `core/agent.py`, not `cli/app.py`. The plan's file reference was approximate.

### MCP SDK v2.0.0 Compatibility

MCP SDK v2.0.0 Pydantic models use `input_schema` (snake_case), not `inputSchema` (camelCase). The plan referenced the camelCase form.

### Additional Features Added During Implementation

1. **`find_mcp_config_path()`** — Workspace-first config resolution matching the Skill system pattern
2. **`build_mcp_catalog()`** — Shared function for MCP tool prompt injection (used by both planner and codeAgent)
3. **Tool caching** — `MCPManager._cached_tools` avoids rebuilding StructuredTool objects on every call
4. **`atexit` handler** — Safety net for orphan MCP server process cleanup
5. **`skip_mcp` parameter** — Allows tests to skip MCP server startup for performance
6. **Tool name conflict detection** — `logger.warning()` when `tools_dict` encounters duplicate names
7. **Planner MCP awareness** — Planner prompt includes MCP tool catalog for planning decisions

### Final Task Count

9 tasks (original plan had 10, Tasks 7+8 were merged into a single Task 7 during implementation).
