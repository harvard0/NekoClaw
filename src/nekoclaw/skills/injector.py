"""NekoClaw Skill 注入器模块。

本模块负责将 Skill 信息格式化为 prompt 片段，并注入到 Agent 的系统提示词中。

注入策略（与 Claude Code 一致）：
- 阶段 1（目录注入）：将所有 Skill 的 name + description 精简列表注入系统提示词
  LLM 通过阅读目录语义判断哪些 Skill 与当前任务相关
- 阶段 2（内容注入）：当 LLM 选择使用某个 Skill 时，注入该 Skill 的完整指令

设计特点：
- 非侵入式注入：Skill 信息追加在系统提示词末尾，不修改原有内容
- 结构化格式：使用 markdown 标题分隔，便于 LLM 识别和引用
- 空安全：无 Skill 时返回原始提示词，不产生额外开销
"""
from __future__ import annotations

from typing import Any

from nekoclaw.skills.loader import SkillDef


def format_skill_catalog_for_prompt(skills: list[SkillDef]) -> str:
    """生成精简的 Skill 目录文本，用于注入系统提示词。

    这是 Claude Code 风格的 skill listing——仅包含名称和描述，
    不包含完整指令内容。LLM 通过阅读此列表语义判断哪些 Skill 相关。

    Args:
        skills: 所有已加载的 SkillDef 列表。

    Returns:
        格式化的目录文本。空列表时返回空字符串。

    Example:
        >>> skills = [
        ...     SkillDef(name="frontend-design", description="UI design guidance", content="...", source_path=Path(".")),
        ...     SkillDef(name="find-skills", description="Discover skills", content="...", source_path=Path(".")),
        ... ]
        >>> print(format_skill_catalog_for_prompt(skills))
        ## Available Skills
        <BLANKLINE>
        - **frontend-design**: UI design guidance
        - **find-skills**: Discover skills
        <BLANKLINE>
        Use the Skill tool with a skill name to load its full instructions when relevant to the task.
    """
    if not skills:
        return ""

    parts = ["## Available Skills\n"]
    for skill in skills:
        parts.append(f"- **{skill.name}**: {skill.description}")
    parts.append("\nUse the Skill tool with a skill name to load its full instructions when relevant to the task.")
    return "\n".join(parts)


def format_skills_for_prompt(skills: list[SkillDef]) -> str:
    """将 Skill 列表格式化为完整指令文本块。

    将多个 Skill 的名称、描述和指令内容组合为结构化的 markdown 文本。
    用于当 LLM 选择使用某个 Skill 时，注入完整指令。

    Args:
        skills: 要格式化的 SkillDef 列表。

    Returns:
        格式化后的文本块，包含所有 Skill 的指令。
        空列表时返回空字符串。
    """
    if not skills:
        return ""

    parts = ["## Active Skills"]
    for skill in skills:
        parts.append(f"\n### {skill.name}")
        parts.append(skill.description)
        if skill.content:
            parts.append(f"\n{skill.content}")

    return "\n".join(parts)


def inject_skill_catalog_into_prompt(system_prompt: str, skills: list[SkillDef]) -> str:
    """将 Skill 目录注入到系统提示词末尾。

    注入精简的 Skill 目录（仅 name + description），让 LLM 知道有哪些
    Skill 可用，并自行判断哪些与当前任务相关。

    Args:
        system_prompt: 原始系统提示词。
        skills: 所有已加载的 SkillDef 列表。

    Returns:
        注入目录后的系统提示词。无 Skill 时返回原始提示词。
    """
    if not skills:
        return system_prompt

    catalog_text = format_skill_catalog_for_prompt(skills)
    return f"{system_prompt}\n\n{catalog_text}"


def inject_skills_into_prompt(system_prompt: str, skills: list[SkillDef]) -> str:
    """将完整 Skill 指令注入到系统提示词末尾。

    将格式化后的 Skill 完整指令追加到系统提示词的末尾。
    用于当 LLM 已选择使用特定 Skill 时，加载完整指令内容。

    Args:
        system_prompt: 原始系统提示词。
        skills: 要注入的 SkillDef 列表。

    Returns:
        注入 Skill 指令后的系统提示词。无 Skill 时返回原始提示词。
    """
    if not skills:
        return system_prompt

    skills_text = format_skills_for_prompt(skills)
    return f"{system_prompt}\n\n{skills_text}"


def build_skill_load_tool(state: Any) -> Any:
    """构建 Skill 加载工具。

    创建一个 StructuredTool，让 LLM 能够按名称加载指定 Skill 的完整指令内容。
    当 LLM 在 Skill 目录中发现与任务相关的 Skill 时，调用此工具获取完整内容。

    Args:
        state: NekoGraphState 字典，包含 runtime（含 skill_registry）。

    Returns:
        SkillLoadTool StructuredTool 实例。
    """
    from langchain_core.tools import StructuredTool

    def _load_skill(name: str) -> dict[str, Any]:
        runtime = state.get("runtime")
        if runtime is None:
            return {"ok": False, "error": "no runtime available"}
        registry = getattr(runtime, "skill_registry", None)
        if registry is None:
            return {"ok": False, "error": "no skill registry available"}
        skill = registry.get(name)
        if skill is None:
            available = [s.name for s in registry.all()]
            return {"ok": False, "error": f"skill '{name}' not found", "available": available}
        return {
            "ok": True,
            "name": skill.name,
            "description": skill.description,
            "content": skill.content,
        }

    return StructuredTool.from_function(
        name="SkillLoadTool",
        func=_load_skill,
        description=(
            "Load the full instructions for a named skill. "
            "Args: name (the skill name from the Available Skills list). "
            "Returns the skill's complete instruction content."
        ),
    )


def inject_skills_into_state_prompt(state: Any, base_prompt: str) -> str:
    """将 Skill 目录注入到系统提示词中。

    从 state 中获取 SkillRegistry，将所有已加载 Skill 的名称和描述列表
    注入到基础提示词末尾，让 LLM 通过语义理解自行判断哪些 Skill 相关。

    Args:
        state: NekoGraphState 字典，包含 runtime（含 skill_registry）。
        base_prompt: 基础系统提示词。

    Returns:
        注入 Skill 目录后的提示词。无 Skill 时返回原始提示词。
    """
    runtime = state.get("runtime")
    if runtime is None:
        return base_prompt
    registry = getattr(runtime, "skill_registry", None)
    if registry is None:
        return base_prompt
    all_skills = registry.all()
    if not all_skills:
        return base_prompt
    return inject_skill_catalog_into_prompt(base_prompt, all_skills)
