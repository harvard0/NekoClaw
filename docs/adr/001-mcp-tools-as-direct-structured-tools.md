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

- **Better prompt integration**: Each tool's description includes its parameters, making the tool catalog self-documenting.

- **No intermediate routing**: Direct tools go through the standard `tools_dict[name] → tool.invoke(args)` path.

## Consequences

- Tool names use `{server}__{tool}` format (double underscore) to avoid collisions with built-in tools.
- `tools_dict` construction needs conflict detection.
- `build_mcp_tools()` caches results on MCPManager to avoid repeated construction.
- The LLM sees MCP tools alongside built-in tools, which may increase tool count for large MCP configurations.

---

# ADR-001：MCP 工具作为独立 StructuredTool

## 状态

已采纳

## 背景

MCP（Model Context Protocol）服务器暴露的工具需要被 NekoClaw 的 codeAgent 调用。需要决定如何将 MCP 工具集成到现有的 LangChain 工具系统中。

考虑了两种方案：

1. **包装工具**：一个统一的 `CallMCPTool` StructuredTool，接收 `server_name`、`tool_name`、`arguments` 参数。LLM 通过这一个工具调用所有 MCP 工具。

2. **直接工具**：每个 MCP 工具独立成为 StructuredTool（如 `weather__get_forecast`、`filesystem__read_file`）。LLM 像调用内置工具一样直接调用。

## 决策

选择**直接工具**方案——每个 MCP 工具独立成为一个 StructuredTool。

## 理由

- **LLM 工具选择基于语义**：LLM 根据名称和描述选择工具。包装工具迫使 LLM 先决定调用 `CallMCPTool`，再确定具体工具和参数。直接工具让 LLM 一步到位选择正确的工具。

- **与内置工具一致**：FileReadTool、BashTool 等都是独立的。MCP 工具对 LLM 来说应该没有区别。

- **更好的提示词集成**：每个工具的描述包含参数信息，工具目录本身就是自文档化的。

- **无需中间路由**：直接工具走标准的 `tools_dict[name] → tool.invoke(args)` 路径。

## 影响

- 工具名使用 `{server}__{tool}` 格式（双下划线）避免与内置工具冲突。
- `tools_dict` 构建需要冲突检测。
- `build_mcp_tools()` 在 MCPManager 上缓存结果避免重复构建。
- LLM 会看到 MCP 工具和内置工具并列，大型 MCP 配置可能增加工具数量。
