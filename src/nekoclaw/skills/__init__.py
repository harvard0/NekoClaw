"""NekoClaw Skill 模块。

提供从外部配置文件动态加载扩展 Skill 的能力，使 Agent 能够
遵循领域特定的指令完成复杂任务。

主要组件：
- SkillDef: Skill 定义数据类
- SkillRegistry: Skill 注册表，管理已加载的 Skill（load / get / all）
- format_skill_catalog_for_prompt: 生成精简的 Skill 目录（name + description）
- inject_skill_catalog_into_prompt: 将目录注入系统提示词（让 LLM 自主选择）
- build_skill_load_tool: 构建 SkillLoadTool（让 LLM 按名称加载 Skill）
- inject_skills_into_state_prompt: 从 state 获取 registry 并注入目录
- format_skills_for_prompt: 将完整 Skill 指令格式化为 prompt 文本
- inject_skills_into_prompt: 将完整 Skill 指令注入系统提示词
"""
from nekoclaw.skills.injector import (
    build_skill_load_tool,
    format_skill_catalog_for_prompt,
    format_skills_for_prompt,
    inject_skill_catalog_into_prompt,
    inject_skills_into_prompt,
    inject_skills_into_state_prompt,
)
from nekoclaw.skills.loader import SkillDef, discover_skills, load_skill_from_file
from nekoclaw.skills.registry import SkillRegistry

__all__ = [
    "SkillDef",
    "SkillRegistry",
    "build_skill_load_tool",
    "discover_skills",
    "format_skill_catalog_for_prompt",
    "format_skills_for_prompt",
    "inject_skill_catalog_into_prompt",
    "inject_skills_into_prompt",
    "inject_skills_into_state_prompt",
    "load_skill_from_file",
]
