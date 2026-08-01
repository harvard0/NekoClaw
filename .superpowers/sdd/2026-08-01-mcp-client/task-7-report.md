# Task 7: Inject MCP tools into codeAgent

## Status: DONE

## Commit
- `766eb15` feat(agents): inject MCP tools into codeAgent tool list

## Test Summary
73/73 tests passed (test_tools.py + test_graph.py) — no regressions.

## Changes
`src/nekoclaw/agents/code_agent.py`:
- Added import: `from nekoclaw.mcp.tools import build_mcp_tools`
- Build MCP tools early: `mcp_tools = build_mcp_tools(runtime.mcp_manager) if runtime.mcp_manager else []`
- Merged MCP tools into model binding: `build_tools(runtime) + mcp_tools + [todo_tool, skill_tool]`
- Updated `tools_dict` to include MCP tools
- Appended MCP tool catalog section to system prompt when MCP tools are available

## Concerns
None. When `mcp_manager` is None (the common case today), `mcp_tools` is `[]` and no catalog is appended, so behavior is identical to before.
