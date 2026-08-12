# Task 6 Report: Wire MCPManager into CLI Lifecycle

**Status:** DONE

**Commit:** `771049c feat(cli): initialize and shutdown MCPManager in create_runtime`

**Test summary:** 7/7 CLI smoke tests + 16/16 MCP tests pass.

**Changes:**
- Modified `src/nekoclaw/core/agent.py` (not `app.py`) because `create_runtime()` and `_stream_complex_workflow()` live there.
- Added `load_mcp_config` and `MCPManager` imports.
- In `create_runtime()`: loads config from `.agents/mcp.json`, creates `MCPManager.from_config()`, calls `start()` if configs exist, passes `mcp_manager` to `RuntimeState`.
- In `_stream_complex_workflow()`: wrapped the entire execution block in `try/finally` to call `state.mcp_manager.shutdown()` on any exit path (normal, KeyboardInterrupt, or exception). This covers both CLI (`main()`) and TUI (`stream_session_events()`) paths since both converge through `_stream_complex_workflow()`.

**Concerns:** None. The task specified `app.py` as the target, but the actual lifecycle ownership is in `agent.py` -- `app.py` never holds a `RuntimeState` reference. The `finally` block in `_stream_complex_workflow()` provides the same guarantee for all entry points.
