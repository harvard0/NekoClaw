# Architecture Decision Records (ADR)

This directory contains Architecture Decision Records for NekoClaw. ADRs document significant architectural, technical, and design decisions made during the project's development.

## Index

| ADR | Title | Status | Date |
|-----|-------|--------|------|
| [001](001-mcp-tools-as-direct-structured-tools.md) | MCP Tools as Direct StructuredTools | Accepted | 2026-08-12 |
| [002](002-async-sync-bridge-for-mcp.md) | Background Thread for MCP Async/Sync Bridge | Accepted | 2026-08-12 |
| [003](003-skill-vs-mcp-injection-patterns.md) | Different Injection Patterns for Skills and MCP Tools | Accepted | 2026-08-12 |

## Format

Each ADR is bilingual: English section first, Chinese section below a `---` divider.

Each section follows this structure:

- **Status**: Proposed, Accepted, Deprecated, Superseded
- **Context**: What is the issue that we're seeing that is motivating this decision?
- **Decision**: What is the change that we're proposing and/or doing?
- **Rationale**: Why this decision was made over alternatives
- **Consequences**: What becomes easier or harder because of this change?

---

# 架构决策记录（ADR）

本目录包含 NekoClaw 的架构决策记录。ADR 记录项目开发过程中做出的重要架构、技术和设计决策。

## 索引

| ADR | 标题 | 状态 | 日期 |
|-----|------|------|------|
| [001](001-mcp-tools-as-direct-structured-tools.md) | MCP 工具作为独立 StructuredTool | 已采纳 | 2026-08-12 |
| [002](002-async-sync-bridge-for-mcp.md) | 后台线程实现 MCP 异步/同步桥接 | 已采纳 | 2026-08-12 |
| [003](003-skill-vs-mcp-injection-patterns.md) | Skill 与 MCP 工具的不同注入模式 | 已采纳 | 2026-08-12 |

## 格式

每份 ADR 为中英双语：英文在上，中文在 `---` 分隔线下方。

每个部分包含：

- **状态**：Proposed（提议中）、Accepted（已采纳）、Deprecated（已废弃）、Superseded（已被取代）
- **背景**：是什么问题促使了这个决策？
- **决策**：我们提出和/或执行的变更是什么？
- **理由**：为什么做出这个决策而非其他方案
- **影响**：这个变更使得什么变容易或变困难了？
