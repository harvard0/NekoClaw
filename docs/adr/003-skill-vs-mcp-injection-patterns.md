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

- **Planner awareness**: The planner sees MCP tool catalogs (not callable tools) so it can plan tasks that delegate to codeAgent with MCP tool instructions. Skills are loaded by the planner directly via `SkillLoadTool`.

## Consequences

- Two separate config systems (`.agents/skills/` directory vs `.agents/mcp.json` file)
- Two separate injection code paths (`inject_skills_into_state_prompt` vs `build_mcp_catalog`)
- Planner gets skill content via `SkillLoadTool` but only sees MCP tool names/descriptions
- Future unification is possible (e.g., MCP servers exposing prompts that become skills) but not needed now
