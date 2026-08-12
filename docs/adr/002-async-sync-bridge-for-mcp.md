# ADR-002: Background Thread for MCP Async/Sync Bridge

## Status

Accepted

## Context

The MCP Python SDK is fully async (`asyncio`). NekoClaw's tool execution is synchronous — `tool.invoke(args)` is called from LangGraph's sync execution path. We needed a bridge between these two worlds.

Options considered:

1. **`asyncio.run()` per call**: Create a new event loop for each `call_tool` invocation. Simple but cannot maintain session state across calls.

2. **LangChain async tools**: Use `StructuredTool`'s `coroutine` parameter. Requires all callers (LangGraph nodes) to be async, which is a larger refactor.

3. **Background thread with persistent event loop**: Run a dedicated `asyncio` event loop in a daemon thread. Submit async operations via `run_coroutine_threadsafe()`. Keep MCP sessions alive on this loop.

## Decision

We chose **background thread with persistent event loop** (option 3).

## Rationale

- **Session lifecycle**: MCP servers are long-lived subprocesses. The session must persist across multiple `call_tool` invocations. `asyncio.run()` would create/destroy sessions on every call.

- **Minimal invasiveness**: NekoClaw's LangGraph nodes are sync. Switching to async tools would require refactoring all node functions. The background thread approach is self-contained in `MCPManager`.

- **Standard MCP pattern**: MCP SDK's `stdio_client` and `ClientSession` are async context managers. The background thread keeps these context managers alive internally.

- **Clean shutdown**: Daemon thread (dies with main process) + `atexit` handler + `finally` block in `_stream_complex_workflow`.

## Consequences

- `MCPManager` has a `start()` → `use` → `shutdown()` lifecycle with a background thread.
- Thread safety: public API is not locked (documented as single-threaded usage only).
- Each `create_runtime()` call creates a new MCPManager (and new thread). Tests use `skip_mcp=True` to avoid overhead.

---

# ADR-002：后台线程实现 MCP 异步/同步桥接

## 状态

已采纳

## 背景

MCP Python SDK 完全是异步的（`asyncio`）。NekoClaw 的工具执行是同步的——`tool.invoke(args)` 从 LangGraph 的同步执行路径调用。需要在两者之间建立桥接。

考虑了三种方案：

1. **每次调用创建事件循环**：每次 `call_tool` 创建新的 `asyncio.run()`。简单但无法跨调用维护会话状态。

2. **LangChain 异步工具**：使用 `StructuredTool` 的 `coroutine` 参数。需要所有调用方（LangGraph 节点）改为异步，改动范围大。

3. **后台线程 + 持久事件循环**：在守护线程中运行专用 `asyncio` 事件循环。通过 `run_coroutine_threadsafe()` 提交异步操作。在循环上保持 MCP 会话存活。

## 决策

选择**后台线程 + 持久事件循环**方案（方案 3）。

## 理由

- **会话生命周期**：MCP 服务器是长期运行的子进程，会话需要在多次 `call_tool` 调用间保持。`asyncio.run()` 每次调用都会创建/销毁会话。

- **最小侵入性**：NekoClaw 的 LangGraph 节点是同步的，改为异步工具需要重构所有节点函数。后台线程方案完全封装在 `MCPManager` 内部。

- **标准 MCP 模式**：MCP SDK 的 `stdio_client` 和 `ClientSession` 是异步上下文管理器，后台线程在内部保持它们的生命周期。

- **清理关闭**：守护线程（随主进程退出）+ `atexit` 处理器 + `_stream_complex_workflow` 的 `finally` 块，三重保障。

## 影响

- `MCPManager` 有 `start()` → `use` → `shutdown()` 生命周期，内部运行后台线程。
- 线程安全：公共 API 未加锁（文档说明仅单线程使用）。
- 每次 `create_runtime()` 创建新的 MCPManager（和新线程）。测试使用 `skip_mcp=True` 避免开销。
