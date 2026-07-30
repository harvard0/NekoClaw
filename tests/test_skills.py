"""NekoClaw Skill 模块测试。

测试覆盖：
- loader: YAML frontmatter 解析、单文件加载、目录扫描
- registry: Skill 注册表加载、查询
- injector: 目录格式化、完整指令格式化、Prompt 注入
- 边界情况：空目录、缺失字段、损坏文件
"""
from __future__ import annotations

from pathlib import Path

from nekoclaw.skills.injector import (
    format_skill_catalog_for_prompt,
    format_skills_for_prompt,
    inject_skill_catalog_into_prompt,
    inject_skills_into_prompt,
)
from nekoclaw.skills.loader import SkillDef, _parse_frontmatter, discover_skills, load_skill_from_file
from nekoclaw.skills.registry import SkillRegistry


# ── loader 测试 ──────────────────────────────────────────────


def test_parse_frontmatter_basic() -> None:
    """解析标准 YAML frontmatter。"""
    text = "---\nname: test-skill\ndescription: A test skill\n---\n\nBody content here."
    metadata, body = _parse_frontmatter(text)
    assert metadata["name"] == "test-skill"
    assert metadata["description"] == "A test skill"
    assert "Body content here." in body


def test_parse_frontmatter_with_quotes() -> None:
    """解析带引号的 frontmatter 值。"""
    text = '---\nname: "quoted-name"\ndescription: \'quoted desc\'\n---\n\nBody.'
    metadata, body = _parse_frontmatter(text)
    assert metadata["name"] == "quoted-name"
    assert metadata["description"] == "quoted desc"


def test_parse_frontmatter_no_frontmatter() -> None:
    """无 frontmatter 时返回空字典和原文。"""
    text = "Just plain markdown without frontmatter."
    metadata, body = _parse_frontmatter(text)
    assert metadata == {}
    assert body == text


def test_parse_frontmatter_extra_fields() -> None:
    """解析包含额外字段的 frontmatter。"""
    text = "---\nname: test\ndescription: desc\nlicense: MIT\nauthor: mizuki\n---\n\nContent."
    metadata, body = _parse_frontmatter(text)
    assert metadata["name"] == "test"
    assert metadata["license"] == "MIT"
    assert metadata["author"] == "mizuki"


def test_parse_frontmatter_comments() -> None:
    """frontmatter 中的注释行被忽略。"""
    text = "---\n# This is a comment\nname: test\ndescription: desc\n---\n\nBody."
    metadata, body = _parse_frontmatter(text)
    assert metadata["name"] == "test"
    assert "# This is a comment" not in metadata


def test_load_skill_from_file_valid(tmp_path: Path) -> None:
    """从有效 SKILL.md 文件加载 Skill。"""
    skill_dir = tmp_path / "my-skill"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        "---\nname: my-skill\ndescription: Does something useful\n---\n\n# Instructions\n\nDo the thing.",
        encoding="utf-8",
    )

    skill = load_skill_from_file(skill_file)
    assert skill is not None
    assert skill.name == "my-skill"
    assert skill.description == "Does something useful"
    assert "Do the thing." in skill.content
    assert skill.source_path == skill_file.resolve()


def test_load_skill_from_file_missing_fields(tmp_path: Path) -> None:
    """缺少必要字段时返回 None。"""
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("---\nname: incomplete\n---\n\nBody.", encoding="utf-8")

    skill = load_skill_from_file(skill_file)
    assert skill is None


def test_load_skill_from_file_no_frontmatter(tmp_path: Path) -> None:
    """无 frontmatter 时返回 None。"""
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# Just a heading\n\nNo frontmatter here.", encoding="utf-8")

    skill = load_skill_from_file(skill_file)
    assert skill is None


def test_load_skill_from_file_nonexistent(tmp_path: Path) -> None:
    """文件不存在时返回 None。"""
    skill = load_skill_from_file(tmp_path / "nonexistent" / "SKILL.md")
    assert skill is None


def test_discover_skills_multiple(tmp_path: Path) -> None:
    """扫描目录发现多个 Skill。"""
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()

    for name, desc in [("alpha", "Alpha skill"), ("beta", "Beta skill"), ("gamma", "Gamma skill")]:
        skill_dir = skills_dir / name
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {desc}\n---\n\nContent for {name}.",
            encoding="utf-8",
        )

    skills = discover_skills(skills_dir)
    assert len(skills) == 3
    names = [s.name for s in skills]
    assert "alpha" in names
    assert "beta" in names
    assert "gamma" in names


def test_discover_skills_empty_dir(tmp_path: Path) -> None:
    """空目录返回空列表。"""
    skills_dir = tmp_path / "empty_skills"
    skills_dir.mkdir()
    skills = discover_skills(skills_dir)
    assert skills == []


def test_discover_skills_nonexistent_dir(tmp_path: Path) -> None:
    """目录不存在时返回空列表。"""
    skills = discover_skills(tmp_path / "nonexistent")
    assert skills == []


def test_discover_skills_skips_invalid(tmp_path: Path) -> None:
    """无效 Skill 被跳过，不影响其他 Skill 加载。"""
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()

    # 有效 Skill
    valid_dir = skills_dir / "valid"
    valid_dir.mkdir()
    (valid_dir / "SKILL.md").write_text(
        "---\nname: valid\ndescription: Valid skill\n---\n\nContent.",
        encoding="utf-8",
    )

    # 无效 Skill（缺少 description）
    invalid_dir = skills_dir / "invalid"
    invalid_dir.mkdir()
    (invalid_dir / "SKILL.md").write_text(
        "---\nname: invalid\n---\n\nNo description.",
        encoding="utf-8",
    )

    # 普通文件（不是目录）
    (skills_dir / "readme.txt").write_text("Not a skill dir.", encoding="utf-8")

    skills = discover_skills(skills_dir)
    assert len(skills) == 1
    assert skills[0].name == "valid"


# ── registry 测试 ──────────────────────────────────────────────


def test_skill_registry_load(tmp_path: Path) -> None:
    """注册表加载 Skill。"""
    skills_dir = tmp_path / "skills"
    skill_dir = skills_dir / "test-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: test-skill\ndescription: Test\n---\n\nContent.",
        encoding="utf-8",
    )

    registry = SkillRegistry()
    count = registry.load(skills_dir)
    assert count == 1
    assert registry.get("test-skill") is not None


def test_skill_registry_get_existing(tmp_path: Path) -> None:
    """获取已注册的 Skill。"""
    skills_dir = tmp_path / "skills"
    skill_dir = skills_dir / "my-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: My skill\n---\n\nBody.",
        encoding="utf-8",
    )

    registry = SkillRegistry()
    registry.load(skills_dir)
    skill = registry.get("my-skill")
    assert skill is not None
    assert skill.name == "my-skill"


def test_skill_registry_get_nonexistent() -> None:
    """获取不存在的 Skill 返回 None。"""
    registry = SkillRegistry()
    assert registry.get("nonexistent") is None


def test_skill_registry_all(tmp_path: Path) -> None:
    """返回所有已注册的 Skill。"""
    skills_dir = tmp_path / "skills"
    for name in ["a", "b", "c"]:
        skill_dir = skills_dir / name
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Skill {name}\n---\n\nContent.",
            encoding="utf-8",
        )

    registry = SkillRegistry()
    registry.load(skills_dir)
    all_skills = registry.all()
    assert len(all_skills) == 3


def test_skill_registry_load_empty_dir(tmp_path: Path) -> None:
    """加载空目录返回 0。"""
    skills_dir = tmp_path / "empty"
    skills_dir.mkdir()
    registry = SkillRegistry()
    count = registry.load(skills_dir)
    assert count == 0


def test_skill_registry_load_nonexistent_dir(tmp_path: Path) -> None:
    """加载不存在的目录返回 0。"""
    registry = SkillRegistry()
    count = registry.load(tmp_path / "nonexistent")
    assert count == 0


# ── injector 测试 ──────────────────────────────────────────────


def test_format_skill_catalog_for_prompt_empty() -> None:
    """空列表返回空字符串。"""
    assert format_skill_catalog_for_prompt([]) == ""


def test_format_skill_catalog_for_prompt_single() -> None:
    """格式化单个 Skill 目录条目。"""
    skills = [SkillDef(
        name="frontend-design",
        description="UI design guidance",
        content="Full instructions here.",
        source_path=Path("/test"),
    )]
    result = format_skill_catalog_for_prompt(skills)
    assert "## Available Skills" in result
    assert "**frontend-design**" in result
    assert "UI design guidance" in result
    assert "Full instructions here." not in result  # 目录不包含完整内容


def test_format_skill_catalog_for_prompt_multiple() -> None:
    """格式化多个 Skill 目录条目。"""
    skills = [
        SkillDef(name="alpha", description="Alpha skill", content="Alpha content.", source_path=Path("/a")),
        SkillDef(name="beta", description="Beta skill", content="Beta content.", source_path=Path("/b")),
    ]
    result = format_skill_catalog_for_prompt(skills)
    assert "**alpha**" in result
    assert "**beta**" in result
    assert "Alpha skill" in result
    assert "Beta skill" in result


def test_format_skills_for_prompt_empty() -> None:
    """空列表返回空字符串。"""
    assert format_skills_for_prompt([]) == ""


def test_format_skills_for_prompt_single() -> None:
    """格式化单个 Skill 完整指令。"""
    skills = [SkillDef(
        name="test-skill",
        description="A test skill",
        content="Do the thing.",
        source_path=Path("/test"),
    )]
    result = format_skills_for_prompt(skills)
    assert "## Active Skills" in result
    assert "### test-skill" in result
    assert "A test skill" in result
    assert "Do the thing." in result


def test_format_skills_for_prompt_multiple() -> None:
    """格式化多个 Skill 完整指令。"""
    skills = [
        SkillDef(name="alpha", description="Alpha", content="Alpha content.", source_path=Path("/a")),
        SkillDef(name="beta", description="Beta", content="Beta content.", source_path=Path("/b")),
    ]
    result = format_skills_for_prompt(skills)
    assert "### alpha" in result
    assert "### beta" in result


def test_inject_skill_catalog_into_prompt_empty() -> None:
    """无 Skill 时返回原始提示词。"""
    base = "You are a helpful assistant."
    assert inject_skill_catalog_into_prompt(base, []) == base


def test_inject_skill_catalog_into_prompt_with_skills() -> None:
    """注入 Skill 目录到提示词。"""
    base = "You are a helpful assistant."
    skills = [SkillDef(name="test", description="Test skill", content="Full content.", source_path=Path("/t"))]
    result = inject_skill_catalog_into_prompt(base, skills)
    assert result.startswith(base)
    assert "## Available Skills" in result
    assert "**test**" in result
    assert "Full content." not in result  # 目录不注入完整内容


def test_inject_skills_into_prompt_empty() -> None:
    """无 Skill 时返回原始提示词。"""
    base = "You are a helpful assistant."
    assert inject_skills_into_prompt(base, []) == base


def test_inject_skills_into_prompt_with_skills() -> None:
    """注入完整 Skill 指令到提示词。"""
    base = "You are a helpful assistant."
    skills = [SkillDef(name="test", description="Test skill", content="Follow these rules.", source_path=Path("/t"))]
    result = inject_skills_into_prompt(base, skills)
    assert result.startswith(base)
    assert "## Active Skills" in result
    assert "### test" in result
    assert "Follow these rules." in result


def test_inject_preserves_original() -> None:
    """注入不修改原始提示词内容。"""
    base = "Original prompt content."
    skills = [SkillDef(name="s", description="d", content="c", source_path=Path("/s"))]
    catalog_result = inject_skill_catalog_into_prompt(base, skills)
    full_result = inject_skills_into_prompt(base, skills)
    assert "Original prompt content." in catalog_result
    assert "Original prompt content." in full_result


# ── integration 测试 ──────────────────────────────────────────────


def test_skill_registry_load_from_real_skills_dir() -> None:
    """从项目的 .agents/skills/ 目录加载真实 Skill。"""
    project_root = Path(__file__).parent.parent
    skills_dir = project_root / ".agents" / "skills"
    if not skills_dir.is_dir():
        return

    registry = SkillRegistry()
    count = registry.load(skills_dir)
    assert count >= 2
    assert registry.get("find-skills") is not None
    assert registry.get("frontend-design") is not None
