"""NekoClaw Skill 加载器模块。

本模块负责从文件系统发现和解析 Skill 定义文件（SKILL.md），将 markdown
格式的 Skill 描述转换为结构化的 SkillDef 对象。

Skill 文件格式要求：
- 位于 `.agents/skills/<skill-name>/SKILL.md` 路径下
- 使用 YAML frontmatter 定义元数据（name, description 等）
- frontmatter 之后的 markdown 正文为 Skill 的指令内容

设计特点：
- 手动解析 YAML frontmatter，避免引入 pyyaml 依赖
- 容错处理：解析失败的 Skill 被跳过并记录警告，不影响其他 Skill 加载
- 支持递归扫描子目录，每个子目录代表一个独立 Skill
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Skill 文件名常量
SKILL_FILENAME = "SKILL.md"


@dataclass
class SkillDef:
    """Skill 定义数据类，存储从 SKILL.md 文件解析出的结构化信息。

    Attributes:
        name: Skill 唯一标识，通常取自 frontmatter 的 name 字段或目录名。
        description: 一句话描述 Skill 的用途，来自 frontmatter 的 description 字段。
        content: markdown 正文，即 Skill 的具体指令和指南内容。
        source_path: 源 SKILL.md 文件的绝对路径，用于调试和日志。
        metadata: frontmatter 中除 name/description 外的其他字段。
    """

    name: str
    description: str
    content: str
    source_path: Path
    metadata: dict[str, Any] = field(default_factory=dict)


def load_skill_from_file(path: Path) -> SkillDef | None:
    """从单个 SKILL.md 文件加载并解析 Skill 定义。

    读取文件内容，解析 YAML frontmatter 和 markdown 正文，
    返回结构化的 SkillDef 对象。如果文件不存在、格式无效或缺少
    必要字段，返回 None。

    Args:
        path: SKILL.md 文件的路径。

    Returns:
        解析成功时返回 SkillDef 对象，失败时返回 None。

    Note:
        - 文件必须包含有效的 YAML frontmatter（--- 包裹）
        - frontmatter 必须包含 name 和 description 字段
        - 解析失败不会抛出异常，而是返回 None 并记录警告
    """
    if not path.exists() or not path.is_file():
        return None

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("failed to read skill file %s: %s", path, exc)
        return None

    frontmatter, content = _parse_frontmatter(text)
    if not frontmatter:
        logger.warning("skill file %s has no valid frontmatter", path)
        return None

    name = str(frontmatter.get("name") or "").strip()
    raw_desc = frontmatter.get("description") or ""
    # YAML 列表语法（description: 后跟 - item 行）会解析为 list
    description = " ".join(raw_desc) if isinstance(raw_desc, list) else str(raw_desc)
    description = description.strip()
    if not name or not description:
        logger.warning("skill file %s missing name or description in frontmatter", path)
        return None

    # 将 frontmatter 中的 name/description 之外的字段存入 metadata
    metadata = {k: v for k, v in frontmatter.items() if k not in {"name", "description"}}

    return SkillDef(
        name=name,
        description=description,
        content=content.strip(),
        source_path=path.resolve(),
        metadata=metadata,
    )


def discover_skills(skills_dir: Path) -> list[SkillDef]:
    """扫描指定目录，发现并加载所有 Skill 定义。

    遍历 skills_dir 下的每个子目录，查找 SKILL.md 文件并尝试解析。
    解析失败的子目录会被跳过，不影响其他 Skill 的加载。

    Args:
        skills_dir: Skill 根目录路径（通常是 .agents/skills/）。

    Returns:
        成功加载的 SkillDef 列表，按目录名排序。

    Note:
        - 仅扫描直接子目录（不递归）
        - 每个子目录中查找名为 SKILL.md 的文件
        - 目录不存在时返回空列表
    """
    if not skills_dir.is_dir():
        return []

    skills: list[SkillDef] = []
    for child in sorted(skills_dir.iterdir()):
        if not child.is_dir():
            continue
        skill_file = child / SKILL_FILENAME
        skill = load_skill_from_file(skill_file)
        if skill is not None:
            skills.append(skill)

    return skills


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """解析 YAML frontmatter 和 markdown 正文。

    手动解析 --- 包裹的 YAML frontmatter，无需 pyyaml 依赖。
    支持简单的 key: value 格式和 key: + 列表项格式。

    Args:
        text: 完整的 markdown 文件内容。

    Returns:
        (frontmatter_dict, body_text) 元组。
        如果 frontmatter 不存在或解析失败，返回空字典和原文。

    Note:
        - frontmatter 必须以 --- 开头和结尾
        - 支持的格式：key: value、key: "quoted value"、key: 'quoted value'
        - 支持列表格式：key: 后跟 - item 行
        - body 使用原始 text 的对应位置，保留前导空白
    """
    stripped = text.lstrip()
    if not stripped.startswith("---"):
        return {}, text

    # 计算 lstrip 偏移量，用于在原始 text 中定位 body
    offset = len(text) - len(stripped)

    # 查找第二个 --- 作为 frontmatter 结束标记
    end_match = re.search(r"\n---\s*\n", stripped[3:])
    if end_match is None:
        # 也检查文件末尾的情况（frontmatter 占满整个文件）
        end_match = re.search(r"\n---\s*$", stripped[3:])
        if end_match is None:
            return {}, text

    frontmatter_text = stripped[3 : 3 + end_match.start()]
    # 从原始 text 中提取 body，保留前导空白
    body_start = offset + 3 + end_match.end()
    body = text[body_start:]

    metadata = _parse_yaml_lines(frontmatter_text)
    return metadata, body


def _parse_yaml_lines(text: str) -> dict[str, Any]:
    """解析简单的 YAML key: value 行和列表项。

    支持单行标量值的 key: value 格式和 key: + 列表项格式。
    不支持嵌套结构或多行值。

    Args:
        text: YAML 文本（不含 --- 分隔符）。

    Returns:
        解析后的字典。解析失败的行被跳过。
    """
    result: dict[str, Any] = {}
    current_key: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # 列表项：- value
        if stripped.startswith("- ") and current_key is not None:
            item = stripped[2:].strip()
            item = _unquote(item)
            if not isinstance(result[current_key], list):
                result[current_key] = []
            result[current_key].append(item)
            continue
        # key: value 行
        if ":" not in stripped:
            current_key = None
            continue
        key, _, value = stripped.partition(":")
        key = key.strip()
        if not key:
            current_key = None
            continue
        value = value.strip()
        current_key = key
        if value:
            result[key] = _unquote(value)
        else:
            # value 为空，可能是列表的前缀行（key: 后跟 - item 行）
            result[key] = ""
    return result


def _unquote(value: str) -> str:
    """去除字符串两端的引号。"""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value
