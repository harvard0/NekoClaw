"""NekoClaw Skill 模块测试。

测试覆盖：
- loader: YAML frontmatter 解析、YAML 列表项、_unquote、body 偏移量、单文件加载、目录扫描
- registry: Skill 注册表加载、workspace 参数、查询
- injector: 目录格式化、完整指令格式化、Prompt 注入、SkillLoadTool 构建、state 注入
- state: RuntimeState.skill_registry 字段
- 边界情况：空目录、缺失字段、损坏文件
"""
from __future__ import annotations

from pathlib import Path

from nekoclaw.core.state import RuntimeState
from nekoclaw.skills.injector import (
    build_skill_load_tool,
    format_skill_catalog_for_prompt,
    format_skills_for_prompt,
    inject_skill_catalog_into_prompt,
    inject_skills_into_prompt,
    inject_skills_into_state_prompt,
)
from nekoclaw.skills.loader import SkillDef, _parse_frontmatter, _unquote, discover_skills, load_skill_from_file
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


def test_parse_frontmatter_yaml_list() -> None:
    """解析 YAML 列表项（- item 格式）。"""
    text = "---\nname: test\ndescription: desc\ntags:\n- coding\n- automation\n---\n\nBody."
    metadata, body = _parse_frontmatter(text)
    assert metadata["name"] == "test"
    assert metadata["tags"] == ["coding", "automation"]


def test_parse_frontmatter_yaml_list_with_quotes() -> None:
    """解析带引号的 YAML 列表项。"""
    text = '---\nname: test\ndescription: desc\ntags:\n- "hello world"\n- \'foo bar\'\n---\n\nBody.'
    metadata, body = _parse_frontmatter(text)
    assert metadata["tags"] == ["hello world", "foo bar"]


def test_parse_frontmatter_body_offset_preserves_whitespace() -> None:
    """body 从原始 text 提取，保留前导空白。"""
    text = "  \n---\nname: x\ndescription: y\n---\n\nBody content."
    metadata, body = _parse_frontmatter(text)
    assert metadata["name"] == "x"
    assert body == "Body content."


def test_unquote_double_quotes() -> None:
    """去除双引号。"""
    assert _unquote('"hello"') == "hello"


def test_unquote_single_quotes() -> None:
    """去除单引号。"""
    assert _unquote("'hello'") == "hello"


def test_unquote_no_quotes() -> None:
    """无引号时返回原值。"""
    assert _unquote("hello") == "hello"


def test_unquote_empty_string() -> None:
    """空字符串返回空字符串。"""
    assert _unquote("") == ""


def test_unquote_single_char() -> None:
    """单字符不被视为引号。"""
    assert _unquote("x") == "x"


def test_unquote_mismatched_quotes() -> None:
    """不匹配的引号不被去除。"""
    assert _unquote('"hello\'') == '"hello\''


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


def test_skill_registry_load_with_workspace(tmp_path: Path) -> None:
    """通过 workspace 参数加载 Skill。"""
    skills_dir = tmp_path / ".agents" / "skills" / "my-skill"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: From workspace\n---\n\nContent.",
        encoding="utf-8",
    )

    registry = SkillRegistry()
    count = registry.load(workspace=tmp_path)
    assert count == 1
    assert registry.get("my-skill") is not None


def test_skill_registry_load_skills_dir_overrides_workspace(tmp_path: Path) -> None:
    """显式 skills_dir 优先于 workspace。"""
    # workspace 内的 Skill
    ws_skills = tmp_path / "ws" / ".agents" / "skills" / "ws-skill"
    ws_skills.mkdir(parents=True)
    (ws_skills / "SKILL.md").write_text(
        "---\nname: ws-skill\ndescription: Workspace skill\n---\n\nContent.",
        encoding="utf-8",
    )
    # 显式指定的 Skill 目录
    explicit_skills = tmp_path / "explicit" / "my-skill"
    explicit_skills.mkdir(parents=True)
    (explicit_skills / "SKILL.md").write_text(
        "---\nname: explicit-skill\ndescription: Explicit skill\n---\n\nContent.",
        encoding="utf-8",
    )

    registry = SkillRegistry()
    count = registry.load(skills_dir=tmp_path / "explicit", workspace=tmp_path / "ws")
    assert count == 1
    assert registry.get("explicit-skill") is not None
    assert registry.get("ws-skill") is None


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


# ── build_skill_load_tool 测试 ──────────────────────────────────────


def _make_state_with_skill(tmp_path: Path, skill_name: str = "test-skill") -> dict:
    """构建包含 SkillRegistry 的 state 字典。"""
    skills_dir = tmp_path / ".agents" / "skills" / skill_name
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text(
        f"---\nname: {skill_name}\ndescription: Test skill\n---\n\nSkill instructions.",
        encoding="utf-8",
    )
    registry = SkillRegistry()
    registry.load(workspace=tmp_path)
    runtime = RuntimeState(workspace=tmp_path, skill_registry=registry)
    return {"runtime": runtime, "task": "test task"}


def test_build_skill_load_tool_returns_functional_tool(tmp_path: Path) -> None:
    """SkillLoadTool 能正确加载已注册的 Skill。"""
    state = _make_state_with_skill(tmp_path)
    tool = build_skill_load_tool(state)
    assert tool.name == "SkillLoadTool"

    result = tool.invoke({"name": "test-skill"})
    assert result["ok"] is True
    assert result["name"] == "test-skill"
    assert "Skill instructions." in result["content"]


def test_build_skill_load_tool_missing_skill(tmp_path: Path) -> None:
    """请求不存在的 Skill 时返回错误。"""
    state = _make_state_with_skill(tmp_path)
    tool = build_skill_load_tool(state)

    result = tool.invoke({"name": "nonexistent"})
    assert result["ok"] is False
    assert "not found" in result["error"]
    assert "available" in result


def test_build_skill_load_tool_no_runtime() -> None:
    """state 无 runtime 时返回错误。"""
    tool = build_skill_load_tool({})
    result = tool.invoke({"name": "any"})
    assert result["ok"] is False
    assert "no runtime" in result["error"]


def test_build_skill_load_tool_no_registry(tmp_path: Path) -> None:
    """runtime 无 skill_registry 时返回错误。"""
    runtime = RuntimeState(workspace=tmp_path)
    tool = build_skill_load_tool({"runtime": runtime})
    result = tool.invoke({"name": "any"})
    assert result["ok"] is False
    assert "no skill registry" in result["error"]


# ── inject_skills_into_state_prompt 测试 ──────────────────────────────


def test_inject_skills_into_state_prompt_with_skills(tmp_path: Path) -> None:
    """从 state 中获取 registry 并注入目录。"""
    state = _make_state_with_skill(tmp_path)
    result = inject_skills_into_state_prompt(state, "Base prompt.")
    assert "Base prompt." in result
    assert "## Available Skills" in result
    assert "test-skill" in result


def test_inject_skills_into_state_prompt_no_runtime() -> None:
    """state 无 runtime 时返回原始提示词。"""
    base = "Base prompt."
    result = inject_skills_into_state_prompt({}, base)
    assert result == base


def test_inject_skills_into_state_prompt_empty_registry(tmp_path: Path) -> None:
    """registry 为空时返回原始提示词。"""
    runtime = RuntimeState(workspace=tmp_path, skill_registry=SkillRegistry())
    base = "Base prompt."
    result = inject_skills_into_state_prompt({"runtime": runtime}, base)
    assert result == base


# ── RuntimeState.skill_registry 测试 ──────────────────────────────


def test_runtime_state_skill_registry_defaults_to_none(tmp_path: Path) -> None:
    """RuntimeState 的 skill_registry 默认为 None。"""
    runtime = RuntimeState(workspace=tmp_path)
    assert runtime.skill_registry is None


def test_runtime_state_accepts_skill_registry(tmp_path: Path) -> None:
    """RuntimeState 构造时可传入 SkillRegistry。"""
    registry = SkillRegistry()
    runtime = RuntimeState(workspace=tmp_path, skill_registry=registry)
    assert runtime.skill_registry is registry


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
