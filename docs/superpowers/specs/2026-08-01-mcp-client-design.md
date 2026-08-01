# MCP Client Design Spec

## Goal

Add MCP (Model Context Protocol) Client support to NekoClaw, allowing codeAgent to call tools exposed by external MCP Servers configured via `.agents/mcp.json`.

## Requirements

| Decision | Choice |
|---|---|
| Mode | MCP Client (NekoClaw connects to external MCP Servers) |
| Tool injection | codeAgent only |
| Config location | `.agents/mcp.json` |
| Transport | stdio only (first version) |
| Approval | Default trust, no approval for MCP tool calls |
| Scope | Tools only (no resources or prompts) |

## Config Format

`.agents/mcp.json` at project root (next to `.agents/skills/`):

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
| `config.py` | Parse and validate `.agents/mcp.json` |
| `client.py` | `MCPManager` — manages MCP server subprocess lifecycles and sessions |
| `tools.py` | Convert MCP tools to LangChain `StructuredTool` objects |

### Integration Points

1. **`core/state.py`**: Add `mcp_manager: MCPManager | None` field to `RuntimeState`
2. **`agents/code_agent.py`**: Merge MCP tools into codeAgent's tool list
3. **`cli/app.py`**: Initialize `MCPManager` in `create_runtime()`, shut down after task

### Lifecycle

```
create_runtime()
  → MCPManager.from_config(.agents/mcp.json)
  → manager.start() — starts all server subprocesses, initializes sessions
  → stored on RuntimeState.mcp_manager

codeAgent runs
  → build_mcp_tools(manager) converts MCP tools → StructuredTool
  → merged into codeAgent's tool list

task / TUI session ends
  → manager.shutdown() — closes sessions, terminates subprocesses
```

### Async/Sync Bridge

MCP SDK is async (`asyncio`). NekoClaw's tool execution is sync (`tool.invoke()`).

Solution: `MCPManager` runs a dedicated background thread with its own event loop. Async operations (initialize, list_tools, call_tool) are submitted to this loop via `asyncio.run_coroutine_threadsafe()`. Sync wrappers expose clean interfaces to the rest of NekoClaw.

### Tool Conversion

Each MCP tool becomes a `StructuredTool` with:
- `name`: `{server_name}__{tool_name}` (double underscore separator to avoid collisions with built-in tools)
- `description`: MCP tool's description
- `input_schema`: derived from MCP tool's `inputSchema` (JSON Schema → LangChain args schema)
- `func`: sync wrapper that calls `manager.call_tool(server_name, tool_name, arguments)`

### Error Handling

- Config file missing → skip MCP, log info
- Config file invalid JSON → log warning, skip MCP
- Server fails to start → log error, skip that server, continue with others
- Tool call fails → return `{"ok": False, "error": "..."}` to codeAgent

## Testing Strategy

| Test | Type | What it verifies |
|---|---|---|
| Config parsing | Unit | Valid/invalid/missing config files |
| MCPManager | Unit (mock) | Start/shutdown lifecycle, tool listing |
| Tool conversion | Unit (mock) | MCP tool → StructuredTool mapping |
| Integration | Integration | Real MCP server (e.g. `mcp-server-sqlite`) end-to-end |
