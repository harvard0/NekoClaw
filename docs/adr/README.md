# Architecture Decision Records (ADR)

This directory contains Architecture Decision Records for NekoClaw. ADRs document significant architectural, technical, and design decisions made during the project's development.

本目录包含 NekoClaw 的架构决策记录。ADR 记录项目开发过程中做出的重要架构、技术和设计决策。

## Index / 索引

| ADR | Title / 标题 | Status / 状态 | Date / 日期 |
|-----|-------|--------|------|
| [001](001-mcp-tools-as-direct-structured-tools.md) | MCP Tools as Direct StructuredTools / MCP 工具作为独立 StructuredTool | Accepted / 已采纳 | 2026-08-12 |
| [002](002-async-sync-bridge-for-mcp.md) | Background Thread for MCP Async/Sync Bridge / 后台线程实现 MCP 异步/同步桥接 | Accepted / 已采纳 | 2026-08-12 |
| [003](003-skill-vs-mcp-injection-patterns.md) | Different Injection Patterns for Skills and MCP Tools / Skill 与 MCP 工具的不同注入模式 | Accepted / 已采纳 | 2026-08-12 |

## Format / 格式

Each ADR is bilingual: English section first, Chinese section below a `---` divider.

每份 ADR 为中英双语：英文在上，中文在 `---` 分隔线下方。

Each section follows this structure / 每个部分包含：

- **Status / 状态**: Proposed, Accepted, Deprecated, Superseded
- **Context / 背景**: What is the issue that we're seeing that is motivating this decision? 是什么问题促使了这个决策？
- **Decision / 决策**: What is the change that we're proposing and/or doing? 我们提出和/或执行的变更是什么？
- **Rationale / 理由**: Why this decision was made over alternatives 为什么做出这个决策而非其他方案
- **Consequences / 影响**: What becomes easier or harder because of this change? 这个变更使得什么变容易或变困难了？
