# ADR-003: Different Injection Patterns for Skills and MCP Tools

## Status

Accepted

## Context

NekoClaw has two extension mechanisms:

- **Skills**: Markdown files (`.agents/skills/*/SKILL.md`) containing domain knowledge and behavioral instructions.
- **MCP Tools**: External tools exposed by MCP servers configured in `.agents/mcp.json`.

Both inject into the LLM's context, but via different patterns. We needed to decide whether to unify them.

## Decision

Skills and MCP tools use **different injection patterns**:

| Aspect | Skills | MCP Tools |
|---|---|---|
| What is injected | Name + description catalog; full content loaded on demand via `SkillLoadTool` | Tools as callable `StructuredTool` objects; catalog in prompt |
| When loaded | Lazily — LLM calls `SkillLoadTool(name)` to get full instructions | Eagerly — all tools available at workflow start |
| Who uses them | Planner + codeAgent | codeAgent (callable), planner (catalog awareness) |
| How LLM decides | Semantic matching of task to skill description | Direct tool selection by name/description |
| Config location | `.agents/skills/*/SKILL.md` | `.agents/mcp.json` |

## Rationale

- **Skills are knowledge, MCP tools are capabilities**: Skills provide instructions and guidelines (what to do). MCP tools provide executable functions (how to do it). These are fundamentally different types of injection.

- **Lazy vs eager loading**: Skill content can be large (full markdown guides). Loading all skills eagerly would waste context tokens. MCP tools are small (name + description + schema) and must be bound to the model upfront for tool calling.

- **SkillLoadTool pattern**: Skills use a "load on demand" pattern because the LLM needs to read the full instructions before acting. MCP tools don't need this — the tool's description and schema are sufficient for the LLM to make a call.

- **Planner awareness**: The planner sees MCP tool catalogs (not callable tools) so it can plan tasks that delegate to codeAgent with MCP tool instructions.

## Consequences

- Two separate config systems (`.agents/skills/` directory vs `.agents/mcp.json` file)
- Two separate injection code paths (`inject_skills_into_state_prompt` vs `build_mcp_catalog`)
- Planner gets skill content via `SkillLoadTool` but only sees MCP tool names/descriptions
- Future unification is possible (e.g., MCP servers exposing prompts that become skills) but not needed now

---

# ADR-003：Skill 与 MCP 工具的不同注入模式

## 状态

已采纳

## 背景

NekoClaw 有两种扩展机制：

- **Skill**：Markdown 文件（`.agents/skills/*/SKILL.md`），包含领域知识和行为指令。
- **MCP 工具**：MCP 服务器（`.agents/mcp.json` 配置）暴露的外部工具。

两者都注入到 LLM 的上下文中，但使用不同的模式。需要决定是否统一它们。

## 决策

Skill 和 MCP 工具使用**不同的注入模式**：

| 维度 | Skill | MCP 工具 |
|---|---|---|
| 注入内容 | 名称+描述目录；完整内容按需加载（`SkillLoadTool`） | 可调用的 `StructuredTool` 对象；目录注入提示词 |
| 加载时机 | 懒加载——LLM 调用 `SkillLoadTool(name)` 获取完整指令 | 预加载——工作流开始时所有工具就绪 |
| 使用者 | Planner + codeAgent | codeAgent（可调用），planner（目录感知） |
| LLM 决策方式 | 语义匹配任务与 Skill 描述 | 直接按名称/描述选择工具 |
| 配置位置 | `.agents/skills/*/SKILL.md` | `.agents/mcp.json` |

## 理由

- **Skill 是知识，MCP 工具是能力**：Skill 提供指令和指南（做什么），MCP 工具提供可执行函数（怎么做）。两者是本质不同的注入类型。

- **懒加载 vs 预加载**：Skill 内容可能很大（完整的 markdown 指南），预加载会浪费上下文 token。MCP 工具很小（名称+描述+schema），必须预先绑定到模型才能进行工具调用。

- **SkillLoadTool 模式**：Skill 使用"按需加载"模式，因为 LLM 需要先阅读完整指令再行动。MCP 工具不需要——工具的描述和 schema 足以让 LLM 发起调用。

- **Planner 感知**：Planner 看到 MCP 工具目录（非可调用工具），以便规划委派给 codeAgent 使用 MCP 工具的任务。

## 影响

- 两套独立的配置系统（`.agents/skills/` 目录 vs `.agents/mcp.json` 文件）
- 两条独立的注入代码路径（`inject_skills_into_state_prompt` vs `build_mcp_catalog`）
- Planner 通过 `SkillLoadTool` 获取 Skill 内容，但只能看到 MCP 工具名称/描述
- 未来可以统一（如 MCP 服务器暴露 prompt 变成 Skill），但当前不需要
