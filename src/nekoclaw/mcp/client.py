"""MCP client manager.

Manages MCP server subprocess lifecycles and async sessions.
Provides sync wrappers for tool listing and calling.

Standard lifecycle:
    1. MCPManager.from_config(configs) — create
    2. manager.start() — start background event loop, connect all servers
    3. manager.list_all_tools() / manager.call_tool() — use (sync)
    4. manager.shutdown() — disconnect all servers, stop event loop

Each server connection uses the standard MCP async context manager pattern:
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            ...

The context managers are kept alive for the duration of the manager's
lifetime, and closed in reverse order during shutdown.
"""
from __future__ import annotations

import asyncio
import atexit
import logging
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator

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
class _ServerConnection:
    """An active connection to a single MCP server.

    Holds the async generator that manages the stdio_client + ClientSession
    lifecycle. Call .aclose() to disconnect.
    """
    config: MCPServerConfig
    session: ClientSession
    tools: list[MCPToolDef]
    _generator: AsyncGenerator  # the asynccontextmanager generator


class MCPManager:
    """Manages multiple MCP server connections.

    Not thread-safe: call start/shutdown/list_all_tools/call_tool from
    the same thread. The internal async operations run on a dedicated
    background event loop thread, but the public API is not locked.

    Usage:
        manager = MCPManager.from_config(configs)
        manager.start()
        tools = manager.list_all_tools()
        result = manager.call_tool("server", "tool", {"arg": "value"})
        manager.shutdown()
    """

    def __init__(self, configs: list[MCPServerConfig]) -> None:
        self._configs = configs
        self._connections: dict[str, _ServerConnection] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._cached_tools: list | None = None  # cached StructuredTool list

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
        if self._running or not self._configs:
            return

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()

        future = asyncio.run_coroutine_threadsafe(self._connect_all(), self._loop)
        try:
            future.result(timeout=30)
        except Exception:
            logger.exception("failed to start MCP servers")
            self.shutdown()
            return

        if self._connections:
            self._running = True
            atexit.register(self.shutdown)
        else:
            logger.warning("no MCP servers started successfully")
            self.shutdown()

    def shutdown(self) -> None:
        """Disconnect all servers and stop the event loop."""
        if self._loop is not None and self._loop.is_running():
            future = asyncio.run_coroutine_threadsafe(self._disconnect_all(), self._loop)
            try:
                future.result(timeout=10)
            except Exception:
                logger.exception("error during MCP shutdown")
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except RuntimeError:
                pass  # loop already stopped
            if self._thread is not None:
                self._thread.join(timeout=5)
        self._running = False
        self._connections.clear()
        self._loop = None
        self._thread = None

    def list_all_tools(self) -> list[MCPToolDef]:
        """Return all discovered tools from all connected servers."""
        if not self._running:
            return []
        tools: list[MCPToolDef] = []
        for conn in self._connections.values():
            tools.extend(conn.tools)
        return tools

    def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Call a tool on a specific server. Returns the result content."""
        if not self._running or self._loop is None:
            return {"ok": False, "error": "MCPManager is not running"}
        conn = self._connections.get(server_name)
        if conn is None:
            return {"ok": False, "error": f"server {server_name!r} not connected"}
        future = asyncio.run_coroutine_threadsafe(
            self._call_tool(conn, tool_name, arguments),
            self._loop,
        )
        try:
            return future.result(timeout=60)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # --- internal async methods ---

    async def _connect_all(self) -> None:
        """Connect to all configured MCP servers."""
        for config in self._configs:
            try:
                await self._connect_server(config)
            except Exception:
                logger.exception("failed to connect mcp server %r", config.name)

    async def _connect_server(self, config: MCPServerConfig) -> None:
        """Connect to a single MCP server using the standard async context manager pattern."""
        params = StdioServerParameters(
            command=config.command,
            args=config.args,
            env=config.env or None,
        )

        # Enter the stdio_client context manager (starts subprocess)
        gen = self._server_lifecycle(params, config).__aiter__()
        session, tools = await gen.__anext__()  # enters context, yields value

        self._connections[config.name] = _ServerConnection(
            config=config,
            session=session,
            tools=tools,
            _generator=gen,
        )
        logger.info("mcp server %r connected with %d tools", config.name, len(tools))

    @staticmethod
    async def _server_lifecycle(
        params: StdioServerParameters,
        config: MCPServerConfig,
    ) -> AsyncGenerator[tuple[ClientSession, list[MCPToolDef]], None]:
        """Standard MCP server lifecycle: connect, discover tools, yield, cleanup."""
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_result = await session.list_tools()
                tools = [
                    MCPToolDef(
                        server_name=config.name,
                        name=t.name,
                        description=t.description or "",
                        input_schema=t.input_schema if isinstance(t.input_schema, dict) else {},
                    )
                    for t in tools_result.tools
                ]
                yield session, tools

    async def _disconnect_all(self) -> None:
        """Disconnect all servers in reverse order."""
        for name, conn in reversed(list(self._connections.items())):
            try:
                await conn._generator.aclose()
            except Exception:
                logger.debug("error disconnecting mcp server %r", name)

    @staticmethod
    async def _call_tool(conn: _ServerConnection, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Call a tool on a connected server."""
        result = await conn.session.call_tool(tool_name, arguments=arguments)
        contents = []
        for item in result.content:
            if hasattr(item, "text"):
                contents.append(item.text)
            else:
                contents.append(str(item))
        return {"ok": True, "content": "\n".join(contents)}
