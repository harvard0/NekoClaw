# MCP Client Design Spec

## Goal

Add MCP (Model Context Protocol) Client support to NekoClaw, allowing codeAgent to call tools exposed by external MCP Servers configured via `.agents/mcp.json`.

## Requirements

| Decision | Choice |
|---|---|
| Mode | MCP Client (NekoClaw connects to external MCP Servers) |
| Tool injection | codeAgent (callable tools) + planner (catalog awareness) |
| Config location | `.agents/mcp.json` — workspace → cwd → parent dirs (same as Skill system) |
| Transport | stdio only (first version) |
| Approval | Default trust, no approval for MCP tool calls |
| Scope | Tools only (no resources or prompts) |

## Config Format

`.agents/mcp.json` resolved via workspace-first lookup (same pattern as `.agents/skills/`):

1. `workspace/.agents/mcp.json`
2. `cwd/.agents/mcp.json`
3. Walk up cwd parents looking for `.agents/mcp.json`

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

Each server entry:
- `command` (required): executable to spawn
- `args` (optional, default `[]`): command-line arguments
- `env` (optional, default `{}`): additional environment variables for the subprocess

Missing file = no MCP tools, no error.

## Architecture

### New Module: `src/nekoclaw/mcp/`

| File | Responsibility |
|---|---|
| `__init__.py` | Public API exports |
| `config.py` | Parse/validate `.agents/mcp.json` + `find_mcp_config_path()` |
| `client.py` | `MCPManager` — manages MCP server subprocess lifecycles and sessions |
| `tools.py` | Convert MCP tools to LangChain `StructuredTool` + `build_mcp_catalog()` |

### Integration Points

1. **`core/state.py`**: Add `mcp_manager: MCPManager | None` field to `RuntimeState`
2. **`core/agent.py`**: Initialize `MCPManager` in `create_runtime()` with `skip_mcp` parameter; shutdown in `_stream_complex_workflow` finally block
3. **`agents/code_agent.py`**: Merge MCP tools into codeAgent's tool list + inject catalog into prompt
4. **`graph/nodes.py`**: Inject MCP tool catalog into planner's prompt for planning awareness

### Lifecycle

```
create_runtime()
  → find_mcp_config_path(workspace) — workspace → cwd → parents
  → load_mcp_config(path)
  → MCPManager.from_config(configs)
  → manager.start() — starts background event loop, connects all servers
  → atexit.register(manager.shutdown)
  → stored on RuntimeState.mcp_manager

planner runs
  → build_mcp_tools(manager) — cached on manager._cached_tools
  → build_mcp_catalog(tools) — injected into planner prompt as awareness

codeAgent runs
  → build_mcp_tools(manager) — returns cached list
  → merged into codeAgent's tool list
  → build_mcp_catalog(tools) — injected into codeAgent prompt
  → tools_dict built with conflict detection

task / TUI session ends
  → manager.shutdown() — disconnects sessions, stops event loop
  → atexit also calls shutdown as safety net
```

### Async/Sync Bridge

MCP SDK is async (`asyncio`). NekoClaw's tool execution is sync (`tool.invoke()`).

Solution: `MCPManager` runs a dedicated background thread with its own event loop. Each MCP server connection uses the standard `async with stdio_client → async with ClientSession` pattern, kept alive via an async generator. Async operations (call_tool) are submitted to the loop via `asyncio.run_coroutine_threadsafe()`.

### Tool Conversion

Each MCP tool becomes a `StructuredTool` with:
- `name`: `{server_name}__{tool_name}` (double underscore separator)
- `description`: MCP tool's description + parameter summary from `input_schema`
- `args_schema`: MCP tool's `input_schema` (JSON Schema dict, with `infer_schema=False`)
- `func`: sync wrapper that calls `manager.call_tool(server_name, tool_name, arguments)`

Note: MCP SDK v2.0.0 uses `input_schema` (snake_case), not `inputSchema`.

### Tool Caching

`build_mcp_tools()` caches results on `MCPManager._cached_tools`. Repeated calls (planner + codeAgent in the same workflow) return the cached list without rebuilding StructuredTool objects.

### Error Handling

- Config file missing → skip MCP, log info
- Config file invalid JSON → log warning, skip MCP
- Server fails to start → log error, skip that server, continue with others
- No servers start successfully → log warning, set `mcp_manager = None`
- Tool call fails → return `{"ok": False, "error": "..."}` to codeAgent
- Tool name conflict → `logger.warning()`, last-write-wins in `tools_dict`

### Test Performance

`create_runtime()` accepts `skip_mcp=True` to skip MCP server subprocess startup. Used by tests that don't need MCP, avoiding ~1s per test overhead.

## Testing Strategy

| Test | Type | What it verifies |
|---|---|---|
| Config parsing | Unit | Valid/invalid/missing config files, path resolution |
| MCPManager | Unit | Start/shutdown lifecycle, double-shutdown idempotency |
| Tool conversion | Unit (mock) | MCP tool → StructuredTool mapping, caching |
| Catalog | Unit | `build_mcp_catalog()` output format |
| Integration | Integration | Real MCP server end-to-end (skipped without config) |
