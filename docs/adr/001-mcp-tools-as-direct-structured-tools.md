# ADR-001: MCP Tools as Direct StructuredTools

## Status

Accepted

## Context

MCP (Model Context Protocol) servers expose tools that NekoClaw's codeAgent needs to call. We needed to decide how to integrate MCP tools into the existing LangChain tool system.

Two approaches were considered:

1. **Wrapper tool**: A single `CallMCPTool` StructuredTool that takes `server_name`, `tool_name`, `arguments` as parameters. The LLM calls this one tool to invoke any MCP tool.

2. **Direct tools**: Each MCP tool becomes its own StructuredTool (e.g., `weather__get_forecast`, `filesystem__read_file`). The LLM calls them directly like built-in tools.

## Decision

We chose **direct tools** — each MCP tool becomes a standalone StructuredTool.

## Rationale

- **LLM tool selection is semantic**: LLMs select tools based on name and description. A single wrapper tool forces the LLM to first decide to call `CallMCPTool`, then figure out which MCP tool and arguments. Direct tools let the LLM select the right tool in one step.

- **Consistency with built-in tools**: FileReadTool, BashTool, etc. are all standalone. MCP tools should feel the same to the LLM.

- **Better prompt integration**: Each tool's description includes its parameters, making the tool catalog self-documenting. A wrapper tool would need a separate catalog section listing all available MCP tools.

- **No intermediate routing**: Direct tools go through the standard `tools_dict[name] → tool.invoke(args)` path. No extra routing layer needed.

## Consequences

- Tool names use `{server}__{tool}` format (double underscore) to avoid collisions with built-in tools.
- `tools_dict` construction needs conflict detection (added `logger.warning()` for duplicates).
- `build_mcp_tools()` is called to convert MCP tools, with caching on MCPManager to avoid repeated construction.
- The LLM sees MCP tools alongside built-in tools in its tool list, which may increase tool count for large MCP configurations.
