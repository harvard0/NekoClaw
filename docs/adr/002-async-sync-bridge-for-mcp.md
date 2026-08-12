# ADR-002: Background Thread for MCP Async/Sync Bridge

## Status

Accepted

## Context

The MCP Python SDK is fully async (`asyncio`). NekoClaw's tool execution is synchronous — `tool.invoke(args)` is called from LangGraph's sync execution path. We needed a bridge between these two worlds.

Options considered:

1. **`asyncio.run()` per call**: Create a new event loop for each `call_tool` invocation. Simple but cannot maintain session state across calls (session is tied to the event loop).

2. **LangChain async tools**: Use `StructuredTool`'s `coroutine` parameter. Requires all callers (LangGraph nodes) to be async, which is a larger refactor.

3. **Background thread with persistent event loop**: Run a dedicated `asyncio` event loop in a daemon thread. Submit async operations via `run_coroutine_threadsafe()`. Keep MCP sessions alive on this loop.

## Decision

We chose **background thread with persistent event loop** (option 3).

## Rationale

- **Session lifecycle**: MCP servers are long-lived subprocesses. The session must persist across multiple `call_tool` invocations within a single task. `asyncio.run()` would create/destroy sessions on every call.

- **Minimal invasiveness**: NekoClaw's LangGraph nodes are sync. Switching to async tools would require refactoring all node functions. The background thread approach is self-contained in `MCPManager`.

- **Standard MCP pattern**: MCP SDK's `stdio_client` and `ClientSession` are async context managers. The background thread keeps these context managers alive for the duration of the task, using the standard `async with` pattern internally.

- **Clean shutdown**: The thread is daemon (dies with main process), `atexit` provides cleanup, and `_stream_complex_workflow`'s `finally` block ensures shutdown on normal/exceptional exit.

## Consequences

- `MCPManager` has a `start()` → `use` → `shutdown()` lifecycle with a background thread.
- Thread safety: public API is not locked (documented as single-threaded usage only).
- `asyncio.run_coroutine_threadsafe()` is used for all async operations from sync code.
- The background thread's event loop runs forever until `shutdown()` calls `loop.stop()`.
- Each `create_runtime()` call creates a new MCPManager (and new thread). Tests can use `skip_mcp=True` to avoid this overhead.
