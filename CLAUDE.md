# CLAUDE.md

## Project Overview

NekoClaw is a Python CodeAgent system built on LangGraph. It uses a multi-agent architecture with intent routing, planner, searchAgent, codeAgent, context management, and verifier nodes.

## Quick Reference

- **Package manager**: `uv` (not pip)
- **Python**: ≥ 3.13
- **Run tests**: `uv run pytest tests/ -q`
- **Run single test**: `uv run pytest tests/test_tools.py::test_name -v`
- **Install deps**: `uv sync`
- **CLI mode**: `uv run nekoclaw "task description"`
- **TUI mode**: `uv run nekoclaw tui [task]`
- **Resume**: `uv run nekoclaw --resume <workspace-path>`

## Project Structure

```
src/nekoclaw/
├── core/           # Runtime, state, session, checkpoint, approval, trace, paths
├── graph/          # LangGraph workflow: nodes, state (NekoGraphState), memory, workflow builder
├── agents/         # Specialist agents: search_agent, code_agent
├── prompts/        # LLM prompts by stage (stage3=active, stage4=compression/final)
├── providers/      # LLM provider (openai_provider.py)
├── tools/          # StructuredTool wrappers: file, bash, grep, web_search, todo, notepad
├── skills/         # Skill system: loader, registry, injector
├── mcp/            # MCP system: config, client, tools
└── cli/            # CLI (Typer) + TUI (Textual)
```

### Key Entry Points

- `create_runtime()` lives in `src/nekoclaw/core/agent.py`, NOT `cli/app.py`
- `stream_agent_events()` — CLI mode (no session management)
- `stream_session_events()` — TUI mode (full multi-turn session lifecycle)
- `cli/app.py` is the Typer CLI entry point; `cli/tui/app.py` is the Textual TUI

## Graph Architecture

Two workflows:

1. **Entry workflow** (`build_entry_workflow`): intent_router → chat_responder | END
   - LLM classifies input as "chat" or "workflow" (confidence threshold 0.55)
   - Chat goes to chat_responder; workflow exits to caller

2. **Complex workflow** (`build_complex_workflow`): full agent loop
   ```
   START → planner → context_monitor → (context_compressor | verifier | planner | final)
                           ↑                    |
                           └── verifier ────────┘
   context_compressor → (verifier | planner | final)
   final → END
   ```

### Context Management

- `context_monitor_node` estimates token count; triggers compression when `>= CONTEXT_TOKEN_LIMIT` (default 400k)
- `context_compressor_node` uses LLM to summarize messages, replaces history with summary
- Compression is irreversible; events recorded in `compression_events`

### Layered Memory (`graph/memory.py`)

3-layer structure injected into all LLM prompts:
- **rules**: workspace operation constraints
- **working_memory**: task, plan, todos, verification state, agent handoffs
- **history_summary_store**: persisted notes (NOTEPAD.md), history (HISTORY_SUMMARY.md)

All text fields have character limits via `MAX_TEXT_CHARS` dict to prevent token overflow.

## Core Systems

### Approval System (`core/approval.py`)

3 modes: `inline` (interactive prompt), `auto` (auto-approve), `deny` (reject all).
`classify_command_risk()` uses regex patterns to detect risky commands (pip install, curl, npm install, etc.).

### Checkpoint System (`core/checkpoint.py`)

3 modes: `light` (RECOVERY.md only), `strict` (full state.json + events.jsonl), `off`.
- `CheckpointManager` saves snapshots with internal git repo for workspace versioning
- Resume: `load_resume_inputs()` reconstructs state from checkpoint
- Generates `RECOVERY.md` human-readable recovery doc

### Trace System (`core/trace.py`)

`TraceRecorder` outputs to `.nekoclaw/traces/<trace_id>/`:
- `events.jsonl` — per-event log
- `summary.json` — aggregate stats
- `timeline.md` — human-readable timeline

### Session Management (`core/session.py`)

Multi-turn sessions persisted to `.nekoclaw/session/session.json`:
- Auto-compaction after `MAX_RECENT_TURNS=18` (older turns merged into summary)
- Generates `SESSION_SUMMARY.md` for human readability
- `build_session_context()` injects session history into agent prompts

## Tools

All tools are `StructuredTool` from `langchain_core.tools`. Two sets:
- **Full tools** (`build_tools`): FileRead, FileWrite, FileEdit, Grep, Bash, NotepadRead, NotepadAppend
- **Read-only tools** (`build_read_only_tools`): FileRead, Grep, Bash, NotepadRead, WebSearch

### Tool Details

- **BashTool**: platform-aware (Windows cmd vs POSIX), dangerous command blocking, approval flow, auto-shims for python/pip
- **FileTools**: workspace path safety via `assert_workspace_path()`, mtime-based read-before-write checks, unified diff output
- **TodoTool**: manages `TODO.md`, 4 statuses (pending/in_progress/completed/blocked)
- **NotepadTool**: `NOTEPAD.md` for durable notes that survive context compression
- **WebSearchTool**: Tavily API, requires `TAVILY_API_KEY` env var

## Agents

- **searchAgent** (`agents/search_agent.py`): web research via WebSearchTool, up to 4 search loops
- **codeAgent** (`agents/code_agent.py`): file/shell operations, todo management, up to 10 tool loops

Both use layered memory, skill injection, and MCP tool catalog in their prompts.

## Skill System

Config: `.agents/skills/*/SKILL.md` (YAML frontmatter + markdown content)
- `skills/loader.py`: discovers and parses SKILL.md files
- `skills/registry.py`: `SkillRegistry` with lazy loading, workspace→cwd→parent resolution
- `skills/injector.py`: injects skill catalog into prompts; `SkillLoadTool` for on-demand loading

LLM matches skills semantically from the catalog; no programmatic matching.

## MCP Integration

Config: `.agents/mcp.json` (same resolution pattern as Skills: workspace → cwd → walk up parents)
- `mcp/config.py`: parses `mcpServers` JSON into `MCPServerConfig` list
- `mcp/client.py`: `MCPManager` manages server subprocess lifecycles via stdio, background event loop thread
- `mcp/tools.py`: converts MCP tools to LangChain StructuredTools

Key details:
- MCP SDK v2.0.0 uses `input_schema` (snake_case), NOT `inputSchema` (camelCase)
- `create_runtime(skip_mcp=True)` skips MCP server startup for test performance
- MCP tools use `{server}__{tool}` naming (double underscore)
- `build_mcp_tools()` caches results on `MCPManager._cached_tools`
- Async/Sync bridge: background thread + `asyncio.run_coroutine_threadsafe()`

## Code Patterns

- Tools are `StructuredTool` from `langchain_core.tools`
- StructuredTool with dict schema: use `args_schema=dict, infer_schema=False` (not lambda wrapping)
- Event streaming: `get_stream_writer()` from `langgraph.config` emits `custom_event` for TUI/CLI
- `build_skill_load_tool(state)` and `inject_skills_into_state_prompt()` are shared between planner and codeAgent — live in `skills/injector.py`, not duplicated
- `_execute_planner_tool` / `_execute_read_only_tool` accept optional `tools_dict` — nodes pre-build once and pass in

## Workspace Artifacts

Runtime-generated files in the workspace:
- `TODO.md` — task plan (managed by TodoTool)
- `NOTEPAD.md` — durable notes (managed by NotepadTool)
- `HISTORY_SUMMARY.md` — compressed history (managed by memory system)
- `SESSION_SUMMARY.md` — session summary (managed by session system)
- `RECOVERY.md` — checkpoint recovery doc (managed by checkpoint system)
- `.nekoclaw/session/session.json` — session data
- `.nekoclaw/checkpoints/` — checkpoint data (light/strict)
- `.nekoclaw/traces/` — trace logs

## Environment Variables

- `API_KEY`, `MODEL`, `BASE_URL` — LLM provider config (required)
- `TAVILY_API_KEY` — web search (required for WebSearchTool)
- `CONTEXT_TOKEN_LIMIT` — context compression threshold (default: 400000)
- `BASH_DEFAULT_TIMEOUT_SECONDS` — default bash timeout (default: 120)
- `BASH_MAX_TIMEOUT_SECONDS` — max bash timeout (default: 600)
- `BASH_MAX_OUTPUT_CHARS` — max bash output chars (default: 6000)
- `CHECKPOINT_MODE` — light/strict/off (default: light)
- `TRACE_MODE` — on/off (default: on)
- `BASH_ENV_FILE` — custom env file path for bash commands

## Dependencies (pyproject.toml)

- langchain, langchain-openai, langgraph — agent framework
- mcp — MCP client SDK
- tavily-python — web search
- textual — TUI framework
- typer — CLI framework
- pillow — image processing
- python-dotenv — .env loading

## Testing

- Tests use `tmp_path` fixture for workspace isolation
- `monkeypatch` for env vars and function patching
- MCP tests mock `MCPManager` with `_make_manager()` helper
- Integration tests (real MCP server) skip when no `.agents/mcp.json` exists
- Patch locally-imported functions at their definition site, not the consumer: `patch("nekoclaw.providers.openai_provider.create_model")` not `patch("nekoclaw.skills.registry.create_model")`

## Docs

- Design specs: `docs/specs/`
- Implementation plans: `docs/plans/`
- ADRs: `docs/adr/` (bilingual English/Chinese)
- Code reviews: `docs/code-review/`
