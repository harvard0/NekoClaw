# Task 3: MCP Manager — `src/nekoclaw/mcp/client.py`

**Files:**
- Create: `src/nekoclaw/mcp/client.py`
- Create: `tests/test_mcp_client.py`

**Interfaces:**
- Consumes: `MCPServerConfig` from Task 2 (already implemented in `src/nekoclaw/mcp/config.py`)
- Produces: `MCPManager` class with `start()`, `shutdown()`, `list_all_tools()`, `call_tool()`, `is_running` property

## Steps

### Step 1: Write failing tests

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

### Step 2: Run tests to verify they fail

Run: `uv run pytest tests/test_mcp_client.py -v`
Expected: FAIL (module not found)

### Step 3: Implement MCPManager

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

### Step 4: Run tests to verify they pass

Run: `uv run pytest tests/test_mcp_client.py -v`
Expected: 4 PASS

### Step 5: Commit

```bash
git add src/nekoclaw/mcp/client.py tests/test_mcp_client.py
git commit -m "feat(mcp): add MCPManager with async session management"
```
