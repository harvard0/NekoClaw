# Code Review Report — Skill 模块实现与修复

> 日期：2026-07-30
> 范围：Skill（技能）模块新增 + Code Review 发现的 10 项问题修复
> 测试：169/169 passed（0 failure）

---

## 一、变更概览

本次会话完成了两项主要工作：

1. **新增 Skill 模块**：实现从 `.agents/skills/` 目录动态加载扩展 Skill 的完整链路（loader → registry → injector → SkillLoadTool → planner/codeAgent 注入）
2. **Code Review 修复**：对代码审查发现的 10 项问题按优先级逐一修复

---

## 二、新增文件

### `src/nekoclaw/skills/loader.py`（新建）

**职责**：从 SKILL.md 文件发现和解析 Skill 定义。

| 组件 | 说明 |
|------|------|
| `SkillDef` | 数据类：name / description / content / source_path / metadata |
| `load_skill_from_file(path)` | 解析单个 SKILL.md，提取 YAML frontmatter + markdown 正文 |
| `discover_skills(skills_dir)` | 扫描目录下所有子目录的 SKILL.md |
| `_parse_frontmatter(text)` | 手动解析 `---` 包裹的 YAML frontmatter（无 pyyaml 依赖） |
| `_parse_yaml_lines(text)` | 解析 key: value 行和 `- item` 列表项 |
| `_unquote(value)` | 去除引号 |

### `src/nekoclaw/skills/registry.py`（新建）

**职责**：运行时管理已加载的 Skill 集合。

| 组件 | 说明 |
|------|------|
| `SkillRegistry.load(skills_dir, workspace)` | 从目录加载 Skill，优先从 workspace 查找 |
| `SkillRegistry.get(name)` | 按名称获取 Skill |
| `SkillRegistry.all()` | 返回所有 Skill 列表 |
| `_find_default_skills_dir(workspace)` | 优先 workspace → cwd → 向上查找 |

### `src/nekoclaw/skills/injector.py`（新建）

**职责**：Skill 信息格式化与 prompt 注入。

| 组件 | 说明 |
|------|------|
| `format_skill_catalog_for_prompt(skills)` | 精简目录格式（仅 name + description） |
| `inject_skill_catalog_into_prompt(prompt, skills)` | 将目录注入系统提示词 |
| `build_skill_load_tool(state)` | 构建 SkillLoadTool StructuredTool（LLM 按名称加载 Skill） |
| `inject_skills_into_state_prompt(state, prompt)` | 从 state 获取 registry 并注入目录 |
| `format_skills_for_prompt(skills)` | 完整指令格式（name + description + content） |
| `inject_skills_into_prompt(prompt, skills)` | 将完整指令注入系统提示词 |

### `src/nekoclaw/skills/__init__.py`（新建）

**职责**：公共接口导出。

### `tests/test_skills.py`（新建）

**职责**：Skill 模块测试，31 个用例覆盖 loader / registry / injector / 边界情况。

---

## 三、修改文件

### `src/nekoclaw/core/state.py`

| 变更 | 原因 |
|------|------|
| 新增 `skill_registry: SkillRegistry \| None = None` 字段 | 让 RuntimeState 持有 SkillRegistry 实例，供 planner/codeAgent 访问 |
| 移除 `Optional` 和 `Any` 未使用导入 | 类型标注统一使用 `X \| None` 语法 |

### `src/nekoclaw/core/agent.py`

| 变更 | 原因 |
|------|------|
| `create_runtime()` 中初始化 `SkillRegistry` 并调用 `load(workspace=selected)` | 启动时加载 Skill，传入 workspace 确保工作区内 Skill 可见 |

### `src/nekoclaw/graph/state.py`

| 变更 | 原因 |
|------|------|
| `NekoGraphState` 新增 `result_summary: str` 字段 | `final_node` 返回该字段但未在 TypedDict 中声明，未来 LangGraph 版本可能严格校验报错 |

### `src/nekoclaw/graph/nodes.py`

| 变更 | 原因 |
|------|------|
| `_build_planner_tools()` 新增 `build_skill_load_tool(state)` | planner 需要 SkillLoadTool 加载 Skill 完整指令 |
| `planner_node` 中预构建 `planner_tools_dict` 并传入执行函数 | 避免 `_execute_planner_tool` 每次调用重建工具列表 |
| `verifier_node` 中预构建 `read_only_tools_dict` 并传入执行函数 | 同上 |
| `_execute_planner_tool` 新增 `tools_dict` 参数 | 接收预构建的工具 dict，`None` 时回退到动态构建 |
| `_execute_read_only_tool` 新增 `tools_dict` 参数 | 同上 |
| 移除本地 `_build_skill_load_tool` 和 `_inject_skills` 函数 | 提取到 `skills/injector.py` 消除跨文件重复 |
| 改用 `inject_skills_into_state_prompt()` 和 `build_skill_load_tool()` | 从 injector.py 导入共享实现 |

### `src/nekoclaw/agents/code_agent.py`

| 变更 | 原因 |
|------|------|
| 工具绑定新增 `build_skill_load_tool(state)` | codeAgent 需要 SkillLoadTool |
| `_execute_code_agent_tool` 新增 `state` 参数 | 需要 state 来构建 SkillLoadTool |
| 工具查找时动态加入 `SkillLoadTool` | **修复 #1 Critical**：原来 SkillLoadTool 绑定到模型但执行时找不到，永远返回 `unknown tool` |
| 移除本地 `_build_skill_load_tool` 和 `_inject_skills` 函数 | 提取到 injector.py 消除重复 |
| 改用 `inject_skills_into_state_prompt()` 和 `build_skill_load_tool()` | 从 injector.py 导入共享实现 |

### `src/nekoclaw/cli/tui/app.py`

| 变更 | 原因 |
|------|------|
| `start_task()` 中新增 `self._last_final_answer = ""` | **修复 #2**：重置状态，防止上一个任务结果残留 |
| `start_new_session()` 中新增 `self._last_final_answer = ""` | 同上 |

### `src/nekoclaw/skills/loader.py`

| 变更 | 原因 |
|------|------|
| `_parse_frontmatter` 使用偏移量从原始 text 提取 body | **修复 #8**：`lstrip()` 后从 `stripped` 提取 body 会丢失前导空白 |
| `_parse_yaml_lines` 支持 `- item` 列表项 | **修复 #6**：YAML 列表项（如 `tags:\n- python`）原来被静默丢弃 |
| 新增 `_unquote()` 辅助函数 | 统一引号去除逻辑 |

### `src/nekoclaw/skills/registry.py`

| 变更 | 原因 |
|------|------|
| `load()` 新增 `workspace` 参数 | **修复 #4**：支持从 workspace 路径查找 Skill 目录 |
| `_find_default_skills_dir(workspace)` 新增 workspace 参数 | 优先从 workspace 查找，其次从 cwd 向上查找 |

### `src/nekoclaw/prompts/stage3.py`

| 变更 | 原因 |
|------|------|
| `PLANNER_PROMPT` 新增 `SkillLoadTool` 工具描述 | 教 planner 有此工具可用 |
| 新增 Skill 路由规则 | 教 planner 根据 Skill 指令内容决定委派方向（shell 命令 → codeAgent，信息收集 → searchAgent） |

---

## 四、Code Review 问题修复明细

| # | 严重度 | 文件 | 问题 | 修复方式 |
|---|--------|------|------|----------|
| 1 | 🔴 Critical | `agents/code_agent.py` | SkillLoadTool 绑定到模型但 `_execute_code_agent_tool` 从 `build_tools(runtime)` 查找——SkillLoadTool 不在其中，LLM 调用永远返回 `unknown tool`。TodoUpdateTool 有特殊分支但 SkillLoadTool 没有 | `_execute_code_agent_tool` 新增 `state` 参数，工具查找时动态加入 `SkillLoadTool` |
| 2 | 🟡 Bug | `cli/tui/app.py` | `_last_final_answer` 在 `start_task()` 和 `start_new_session()` 中未重置，导致前任务结果残留 | 两处方法中加入 `self._last_final_answer = ""` |
| 3 | 🟡 Bug | `graph/state.py` | `final_node` 返回 `result_summary` 但 `NekoGraphState` 未声明该字段 | 新增 `result_summary: str` 字段 |
| 4 | 🟡 Design | `skills/registry.py` | `_find_default_skills_dir()` 基于 `Path.cwd()` 查找，`--workspace` 指定不同路径时 workspace 内 Skill 不可见 | 新增 workspace 参数，优先从 workspace 查找 |
| 5 | 🟡 Duplication | `nodes.py` / `code_agent.py` | `_build_skill_load_tool` 和 `_inject_skills` 跨文件完全重复 | 提取到 `skills/injector.py` 作为共享函数 |
| 6 | 🟡 Limitation | `skills/loader.py` | `_parse_yaml_lines` 丢弃 `- item` 列表项 | 新增列表项追踪逻辑和 `_unquote()` |
| 7 | ⚪ Dead Code | `skills/injector.py` | `inject_skills_into_prompt` / `format_skills_for_prompt` 已导出但未被调用 | 保留——提供全量内容注入 API，已有测试覆盖 |
| 8 | ⚪ Minor | `skills/loader.py` | `text.lstrip()` 后从 `stripped` 提取 body，丢失前导空白 | 计算偏移量，从原始 `text` 提取 body |
| 9 | ⚪ Performance | `graph/nodes.py` | `_execute_planner_tool` / `_execute_read_only_tool` 每次调用重建工具 dict | 节点中预构建 dict 并传入执行函数 |
| 10 | ⚪ Style | `core/state.py` | `skill_registry: Optional[SkillRegistry]` 与其他 `X \| None` 风格不一致 | 改为 `SkillRegistry \| None`，移除 `Optional` 导入 |

---

## 五、Skill 系统架构

```
.agents/skills/
├── find-skills/SKILL.md
└── frontend-design/SKILL.md
        │
        ▼
create_runtime() → SkillRegistry.load(workspace=selected)
        │
        ▼
planner_node / run_code_agent
  ├─ inject_skills_into_state_prompt() → 系统提示词注入 Skill 目录
  │    "## Available Skills
  │     - **frontend-design**: Guidance for visual design..."
  │
  └─ LLM 语义判断 → SkillLoadTool(name="frontend-design")
       │
       ▼
     build_skill_load_tool(state) → 返回完整 Skill 内容
       │
       ▼
     LLM 遵循指令执行
       ├─ shell 命令 → CallCodeAgentTool (BashTool)
       ├─ 信息收集 → CallSearchAgentTool
       └─ 文件操作 → CallCodeAgentTool
```

---

## 六、测试结果

```
$ uv run pytest tests/ -v
169 passed in 4.16s
```

| 测试文件 | 用例数 | 状态 |
|----------|--------|------|
| `test_skills.py` | 31 | ✅ 全部通过 |
| `test_graph.py` | 22 | ✅ 全部通过 |
| `test_tools.py` | 33 | ✅ 全部通过 |
| `test_checkpoint.py` | 9 | ✅ 全部通过 |
| `test_runtime.py` | 14 | ✅ 全部通过 |
| `test_session.py` | 2 | ✅ 全部通过 |
| `test_formatter.py` | 15 | ✅ 全部通过 |
| `test_cli_smoke.py` | 6 | ✅ 全部通过 |
| `test_tui.py` | 12 | ✅ 全部通过 |
| `test_trace.py` | 5 | ✅ 全部通过 |
