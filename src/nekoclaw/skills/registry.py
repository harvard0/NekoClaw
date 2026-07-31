"""NekoClaw Skill 注册表模块。

本模块实现了 Skill 的运行时管理功能，负责维护已加载的 Skill 集合，
并提供按名称查询的能力。

Skill 的匹配由 LLM 自主完成：系统提示词中注入所有 Skill 的 name + description
目录，LLM 通过语义理解判断哪些 Skill 与当前任务相关，然后通过 SkillLoadTool
加载完整指令。本模块不参与匹配逻辑。

设计特点：
- 延迟加载：首次访问时自动从默认目录加载 Skill
- 容错设计：加载失败不影响已有 Skill 的可用性
"""
from __future__ import annotations

import logging
from pathlib import Path

from nekoclaw.skills.loader import SkillDef, discover_skills

logger = logging.getLogger(__name__)

# 默认 Skill 目录相对于项目根目录的路径
_DEFAULT_SKILLS_DIR = Path(".agents/skills")


class SkillRegistry:
    """Skill 注册表，管理已加载的 Skill 集合。

    提供 Skill 的加载和查询功能。匹配逻辑不在本模块——
    LLM 通过阅读 Skill 目录自行判断相关性。

    Example:
        >>> registry = SkillRegistry()
        >>> count = registry.load()
        >>> skill = registry.get("frontend-design")
        >>> all_skills = registry.all()
    """

    def __init__(self) -> None:
        """初始化空注册表。"""
        self._skills: dict[str, SkillDef] = {}

    def load(self, skills_dir: Path | None = None, workspace: Path | None = None) -> int:
        """从目录加载所有 Skill 定义。

        扫描指定目录下的 SKILL.md 文件，解析并注册到内部字典中。
        已存在的同名 Skill 会被覆盖。

        Args:
            skills_dir: Skill 根目录路径。为 None 时使用默认目录
                        （项目根目录下的 .agents/skills/）。
            workspace: 当前工作区路径，用于在工作区内查找 Skill 目录。

        Returns:
            成功加载的 Skill 数量。
        """
        if skills_dir is None:
            skills_dir = _find_default_skills_dir(workspace)
        if skills_dir is None or not skills_dir.is_dir():
            return 0

        skills = discover_skills(skills_dir)
        for skill in skills:
            self._skills[skill.name] = skill

        if skills:
            logger.info("loaded %d skill(s) from %s", len(skills), skills_dir)
        return len(skills)

    def get(self, name: str) -> SkillDef | None:
        """按名称获取已注册的 Skill。

        Args:
            name: Skill 名称（即目录名或 frontmatter 中的 name 字段）。

        Returns:
            匹配的 SkillDef 对象，未找到时返回 None。
        """
        return self._skills.get(name)

    def all(self) -> list[SkillDef]:
        """返回所有已注册的 Skill 列表。

        Returns:
            SkillDef 列表，按注册顺序排列。
        """
        return list(self._skills.values())


def _find_default_skills_dir(workspace: Path | None = None) -> Path | None:
    """查找默认的 Skill 目录。

    优先从 workspace 路径查找，其次从当前工作目录向上查找。

    Args:
        workspace: 当前工作区路径，优先在此路径下查找。

    Returns:
        找到时返回 .agents/skills 目录路径，未找到时返回 None。
    """
    # 优先从 workspace 查找
    if workspace is not None:
        candidate = workspace / _DEFAULT_SKILLS_DIR
        if candidate.is_dir():
            return candidate

    # 其次从 cwd 向上查找
    cwd = Path.cwd()
    candidate = cwd / _DEFAULT_SKILLS_DIR
    if candidate.is_dir():
        return candidate

    for parent in cwd.parents:
        candidate = parent / _DEFAULT_SKILLS_DIR
        if candidate.is_dir():
            return candidate
    return None
