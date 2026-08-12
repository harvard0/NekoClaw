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

        # Only mark as running if at least one server connected
        if self._servers:
            self._running = True
        else:
            logger.warning("no MCP servers started successfully")
            self.shutdown()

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
                input_schema=t.input_schema if isinstance(t.input_schema, dict) else {},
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
            # Session must be closed before context (transport) to allow
            # graceful disconnect notification before subprocess is killed.
            try:
                if handle.session is not None:
                    await handle.session.__aexit__(None, None, None)
            except Exception:
                logger.debug("error closing mcp server session %r", name)
            try:
                if handle._context is not None:
                    await handle._context.__aexit__(None, None, None)
            except Exception:
                logger.debug("error closing mcp server context %r", name)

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
