"""NekoClaw Skill 模块。

提供从外部配置文件动态加载扩展 Skill 的能力，使 Agent 能够
遵循领域特定的指令完成复杂任务。

主要组件：
- SkillDef: Skill 定义数据类
- SkillRegistry: Skill 注册表，管理已加载的 Skill（load / get / all）
- format_skill_catalog_for_prompt: 生成精简的 Skill 目录（name + description）
- inject_skill_catalog_into_prompt: 将目录注入系统提示词（让 LLM 自主选择）
- format_skills_for_prompt: 将完整 Skill 指令格式化为 prompt 文本
- inject_skills_into_prompt: 将完整 Skill 指令注入系统提示词

匹配流程（LLM 驱动，非关键词匹配）：
    1. registry.all() → 获取所有 Skill
    2. inject_skill_catalog_into_prompt() → 将目录注入系统提示词
    3. LLM 语义判断哪些 Skill 相关 → 调用 SkillLoadTool(name) 获取完整内容
"""
from nekoclaw.skills.injector import (
    format_skill_catalog_for_prompt,
    format_skills_for_prompt,
    inject_skill_catalog_into_prompt,
    inject_skills_into_prompt,
)
from nekoclaw.skills.loader import SkillDef, discover_skills, load_skill_from_file
from nekoclaw.skills.registry import SkillRegistry

__all__ = [
    "SkillDef",
    "SkillRegistry",
    "discover_skills",
    "format_skill_catalog_for_prompt",
    "format_skills_for_prompt",
    "inject_skill_catalog_into_prompt",
    "inject_skills_into_prompt",
    "load_skill_from_file",
]
