<p align="center">
  <img src="./assets/neko.jpg" alt="NekoClaw Logo" width="460" />
</p>

<h1 align="center">NekoClaw</h1>

<p align="center">
  从 ToolCall 到 Claw，一步步构建能做事的 Agent 系统。
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-≥3.13-blue?logo=python&logoColor=white" alt="Python ≥3.13" />
  <img src="https://img.shields.io/badge/LangGraph-powered-0066ff?logo=langchain&logoColor=white" alt="LangGraph" />
  <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License" />
</p>

---

## NekoClaw 是什么

NekoClaw 是一个 **CodeAgent 系统**，基于 LangGraph 构建，通过结构化的多 Agent 协作完成编程任务。它集成了任务规划、资料检索、代码生成、自动验证和上下文压缩等能力，支持从外部配置文件动态加载 Skill（技能）扩展 Agent 能力，支持通过 MCP（Model Context Protocol）连接外部工具服务，支持持久化的多轮会话、断点恢复和链路观测，旨在构建能自主执行复杂编码任务的 Agent 系统。

## 快速开始

### 环境要求

- Python ≥ 3.13
- [uv](https://docs.astral.sh/uv/) 包管理器

### 安装

```bash
git clone https://github.com/your-username/NekoClaw.git
cd NekoClaw
uv sync
```

### 配置

复制 `.env.example` 为 `.env` 并填入：

```bash
cp .env.example .env
```

```text
API_KEY=your-api-key
MODEL=your-model-name
BASE_URL=your-api-base-url
TAVILY_API_KEY=your-tavily-key
```

### 运行

```bash
# 一次性任务（Rich CLI 输出）
uv run nekoclaw "帮我查阅鸣潮爱弥斯，并编写一个 HTML 介绍人物"

# 交互式 TUI
uv run nekoclaw tui

# TUI + 立即执行任务
uv run nekoclaw tui "帮我创建一个简易的贪吃蛇游戏代码，并执行检查"
```

## 架构概览

### 运行链路

一次完整任务的链路：

```text
CLI 创建 workspace + 加载 Skill（.agents/skills/）+ 初始化 MCP（.agents/mcp.json）
  → LangGraph 节点推进任务
  → planner 制定 TODO、加载 Skill 指令、注入 MCP 工具目录、分派子 Agent
  → searchAgent 查资料
  → codeAgent 写文件和跑命令（可调用 MCP tools）
  → context_monitor 监控 token
  → context_compressor 压缩上下文
  → verifier 验收
  → final 输出总结
  → 关闭 MCP 服务器子进程
  → checkpoint 在旁边持续记录可恢复状态
```

>[!NOTE] TIPS
> 实际上每次节点更新都会经过**context_monitor/context_compressor**。

### 架构图

```mermaid
flowchart TD
    User["用户输入任务"] --> CLI["Typer CLI / TUI"]
    CLI --> Runtime["RuntimeState<br/>workspace / approval / checkpoint / bash 配置"]
    Runtime --> Graph["LangGraph Workflow"]

    Graph --> Router["intent_router"]
    Router -->|寒暄/问答| Chat["chat_responder"]
    Router -->|任务| Planner["planner"]

    subgraph plan [" "]
        direction TB
        Planner --> Todo["TODO.md<br/>计划 / todo / 验收标准 / 验证命令"]
        Planner --> Skill["SkillLoadTool<br/>.agents/skills/"]
        Planner --> Search["searchAgent<br/>WebSearchTool"]
        Planner --> Code["codeAgent<br/>文件工具 + BashTool + Notepad + Skill + MCP"]
    end

    Search --> Sources["research_notes / sources"]
    Code --> Files["workspace 文件"]

    subgraph bash ["BashTool 执行环境"]
        direction TB
        Bash["BashTool"] --> Shims[".nekoclaw/shims<br/>稳定 python / pip"]
        Bash --> Outputs[".nekoclaw/bash-outputs<br/>长输出落盘"]
        Bash --> Background[".nekoclaw/background<br/>后台服务输出"]
    end

    Code --> Bash

    subgraph mcp ["MCP 外部工具"]
        direction TB
        MCPManager["MCPManager"] --> MCPConfig[".agents/mcp.json"]
        MCPManager --> MCPServers["MCP Server 子进程<br/>stdio 传输"]
        MCPManager --> MCPTools["MCP Tools<br/>{server}__{tool}"]
    end

    Code -.toolcall.-> MCPTools

    Planner --> Monitor["context_monitor"]
    Monitor -->|token ≥ 阈值| Compressor["context_compressor"]
    Compressor --> History["HISTORY_SUMMARY.md"]
    Monitor --> Verifier["verifier<br/>读文件 / grep / bash 检查"]
    Compressor --> Verifier
    Verifier -->|通过| Final["final<br/>终端总结"]
    Verifier -->|失败| Planner

    subgraph ckpt ["Checkpoint 持久化"]
        direction TB
        Checkpoint["CheckpointManager"] --> Recovery["RECOVERY.md"]
        Checkpoint --> CheckpointJson["checkpoint.json"]
        Checkpoint --> Git["checkpoints/git<br/>内部文件快照"]
        Checkpoint --> Strict["strict 模式:<br/>state.json / events.jsonl"]
    end

    Graph -.每个事件和节点更新.-> Checkpoint

    subgraph tr ["Trace 观测"]
        direction TB
        Trace["TraceRecorder"] --> TraceEvents["traces/trace-*/events.jsonl"]
        Trace --> TraceSummary["summary.json + timeline.md"]
    end

    Graph -.旁路观测.-> Trace
```

### 一次 LangGraph Workflow 的时间线

```mermaid
sequenceDiagram
    participant U as User
    participant C as CLI
    participant R as Runtime
    participant G as LangGraph
    participant IR as intent_router
    participant P as planner
    participant S as searchAgent
    participant A as codeAgent
    participant B as BashTool
    participant CM as context_monitor/compressor
    participant V as verifier
    participant K as Checkpoint
    participant T as Trace

    U->>C: uv run nekoclaw "帮我查阅鸣潮爱弥斯，并编写一个 HTML 介绍人物"
    C->>R: create_runtime()
    R->>R: 创建或复用 workspace
    C->>G: stream_agent_events()


    G->>IR: intent_router
    IR->>G: 识别为任务，进入 planner
    G->>K: 保存 started checkpoint
    G->>T: 记录 run_start

    G->>P: planner_node
    P->>P: 生成 plan / todos / criteria / commands
    P->>P: TodoWriteTool 写入 TODO.md
    P->>K: 保存 running checkpoint
    P->>T: 记录 graph update / tool event

    P->>S: CallSearchAgentTool
    S->>S: WebSearchTool 搜索资料
    S-->>P: research_notes + sources

    P->>A: CallCodeAgentTool
    A->>A: TodoUpdateTool 标记进度
    A->>A: FileWriteTool 写 aemeath_profile.html
    A->>B: BashTool 执行验证命令
    B->>B: 准备 shims / PATH / bash-outputs
    B-->>A: 命令结果
    A-->>P: code_agent_summary

    G->>CM: context_monitor
    CM->>CM: 估算 token，未达阈值

    G->>V: verifier_node
    V->>V: FileReadTool / GrepTool 检查产物
    V-->>G: passed = true

    G->>K: 保存 finished checkpoint
    G->>T: 写 summary.json / timeline.md
    G->>C: final_answer
    C-->>U: Rich 面板展示最终总结和 Trace Summary
```

### 核心节点

| 节点 / Agent | 使用工具 | 职责 |
|---|---|---|
| `intent_router` | 无 | 区分寒暄和任务，决定走轻量回复还是完整工作流 |
| `planner` | `TodoWriteTool` / `CallSearchAgentTool` / `CallCodeAgentTool` / `SkillLoadTool` / MCP 工具目录注入 | 制定计划，加载 Skill 指令，注入 MCP 工具目录到提示词，通过 toolcall 分派专家 Agent |
| `searchAgent` | `WebSearchTool` | Tavily 搜索资料，返回研究摘要和 sources |
| `codeAgent` | `FileReadTool` / `FileWriteTool` / `FileEditTool` / `GrepTool` / `BashTool` / `TodoUpdateTool` / `NotepadAppendTool` / `SkillLoadTool` / MCP tools | 写文件、运行检查、更新 todo、写长期笔记、加载 Skill 指令、调用 MCP 外部工具 |
| `context_monitor` | 无 | 估算当前上下文 token，决定是否触发压缩 |
| `context_compressor` | 模型压缩 prompt / 分层记忆 | 删除旧 messages，生成可恢复的压缩上下文 |
| `verifier` | `FileReadTool` / `GrepTool` / `BashTool` / `WebSearchTool` | 模型验收节点，只读检查，不修改文件 |
| `final` | LLM 总结 | 通过 LLM 生成自然语言结果总结，包含完成状态、产出物和关键细节；失败时回退到结构化报告 |

### 工具列表

| Tool | 职责 | 设计重点 |
|---|---|---|
| `TodoWriteTool` | 写入 todo、验收标准、验证命令 | 让 planner 的计划外显；兼容列表、JSON 列表和字典 |
| `TodoUpdateTool` | 更新 todo 状态 | 同步更新 state 和 workspace 内的 `TODO.md` |
| `CallSearchAgentTool` | 调用 searchAgent | 把子 Agent 包装成 planner 的 toolcall |
| `CallCodeAgentTool` | 调用 codeAgent | 把实现专家包装成 planner 的 toolcall |
| `NotepadReadTool` | 读取长期笔记 | 从 workspace 的 `NOTEPAD.md` 恢复上下文 |
| `NotepadAppendTool` | 追加长期笔记 | 记录发现、决策、重要文件、风险和下一步 |
| `WebSearchTool` | Tavily 网络搜索 | 返回 answer 和结构化 sources |
| `FileReadTool` | 读取 workspace 内文本文件 | 支持 `offset` / `limit`，记录"已读状态" |
| `FileWriteTool` | 创建文件或整文件写入 | 覆盖已有文件前要求先读 |
| `FileEditTool` | 对已有文件做局部替换 | 基于 `old_text` / `new_text`，要求唯一匹配 |
| `GrepTool` | 搜索 workspace 内文本内容 | 用结构化方式定位内容 |
| `BashTool` | 执行开发命令 | fresh shell、超时、长输出落盘、后台任务、安全拦截 |
| `SkillLoadTool` | 加载 Skill 完整指令 | planner / codeAgent 按名称从 SkillRegistry 获取 Skill 内容 |
| MCP tools | 外部 MCP 服务器暴露的工具 | 通过 `.agents/mcp.json` 配置动态加载，命名格式 `{server}__{tool}` |

## Skill 系统

NekoClaw 支持从外部 markdown 文件动态加载 Skill（技能）。Skill 是**领域知识和行为指令**，通过 prompt 注入的方式让 Agent 遵循特定领域的工作流程。

### Skill 文件格式

每个 Skill 是 `.agents/skills/<skill-name>/SKILL.md` 文件，使用 YAML frontmatter + markdown 正文：

```markdown
---
name: frontend-design
description: Guidance for distinctive, intentional visual design when building UI.
---

# Frontend Design

Approach this as the design lead at a small studio...
```

### 配置文件查找规则

`SkillRegistry.load()` 查找 `.agents/skills/` 目录时，按以下三层顺序查找，返回第一个存在的目录：

```text
优先级 1: workspace / .agents/skills/
           ↓ 不存在
优先级 2: cwd / .agents/skills/
           ↓ 不存在
优先级 3: 沿 cwd 向上逐级查找 parent / .agents/skills/
           ↓ 不存在
返回 None（不加载任何 Skill）
```

| 层级 | 路径 | 说明 |
|---|---|---|
| 1 | `{workspace}/.agents/skills/` | 当前任务 workspace 内的 Skill 目录 |
| 2 | `{cwd}/.agents/skills/` | 当前工作目录下的 Skill 目录 |
| 3 | `{cwd 的各级父目录}/.agents/skills/` | 沿工作目录向上查找，找到的第一个匹配 |

> [!NOTE]
> workspace 是会话级概念，路径形如 `<project_root>/.nekoclaw/workspaces/workspace-YYYYMMDD-HHMMSS-xxxxxx`。当 workspace 为 None 时（未指定），直接跳到第 2 层。

### 注入机制

Skill 采用**两阶段注入**：先注入目录，再按需加载内容。

```text
阶段 1 — 目录注入（启动时）:
  create_runtime()
    → SkillRegistry.load() 扫描 .agents/skills/ 下所有 SKILL.md
    → 解析每个 Skill 的 name + description
    → inject_skill_catalog_into_prompt() 将目录注入 planner 和 codeAgent 的系统提示词

  注入到提示词的内容:
    "## Available Skills
     - **frontend-design**: Guidance for visual design when building UI
     - **find-skills**: Helps users discover and install agent skills"

阶段 2 — 按需加载（运行时）:
  LLM 分析任务 → 语义判断哪些 Skill 相关
    → 调用 SkillLoadTool(name="frontend-design")
      → SkillRegistry.get(name) 返回完整 SKILL.md 内容
      → 内容注入当前上下文
    → LLM 遵循 Skill 指令执行任务
```

注入对象：

| 节点 | 注入内容 | 注入位置 |
|---|---|---|
| `planner` | Skill 目录（name + description） | 系统提示词 |
| `codeAgent` | Skill 目录（name + description） | 系统提示词 |

### 核心组件

| 组件 | 文件 | 职责 |
|---|---|---|
| `SkillDef` | `skills/loader.py` | Skill 定义数据类（name / description / content / metadata） |
| `SkillRegistry` | `skills/registry.py` | 加载、查询已注册的 Skill（load / get / all） |
| `SkillLoadTool` | `skills/injector.py` | planner 和 codeAgent 可调用的工具，按名称加载 Skill 完整指令 |
| `inject_skill_catalog_into_prompt` | `skills/injector.py` | 将 Skill 目录注入系统提示词 |

### Skill 路由规则

planner 加载 Skill 后，根据指令内容决定委派方向：

- Skill 指令包含 shell 命令（如 `npx skills find`、`npm install`）→ 委派 `CallCodeAgentTool`（BashTool 执行）
- Skill 指令为信息收集 → 委派 `CallSearchAgentTool`
- Skill 指令为文件创建/编辑 → 委派 `CallCodeAgentTool`

## MCP Client

NekoClaw 支持连接外部 MCP（Model Context Protocol）服务器，让 codeAgent 获得额外的工具能力，如数据库查询、文件系统访问、API 集成等。

### 配置文件格式

在 `.agents/mcp.json` 中定义 MCP Server：

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/dir"],
      "env": {}
    },
    "sqlite": {
      "command": "uvx",
      "args": ["mcp-server-sqlite", "--db-path", "./data.db"]
    }
  }
}
```

每个 Server 配置项：

| 字段 | 必填 | 说明 |
|---|---|---|
| `command` | 是 | 启动 Server 的命令（如 `npx`、`uvx`、`python`） |
| `args` | 否 | 命令参数列表 |
| `env` | 否 | 传递给 Server 进程的环境变量 |

### 配置文件查找规则

`find_mcp_config_path()` 查找 `.agents/mcp.json` 时，按以下三层顺序查找，返回第一个存在的文件：

```text
优先级 1: workspace / .agents/mcp.json
           ↓ 不存在
优先级 2: cwd / .agents/mcp.json
           ↓ 不存在
优先级 3: 沿 cwd 向上逐级查找 parent / .agents/mcp.json
           ↓ 不存在
返回 None（不初始化 MCP）
```

| 层级 | 路径 | 说明 |
|---|---|---|
| 1 | `{workspace}/.agents/mcp.json` | 当前任务 workspace 内的 MCP 配置 |
| 2 | `{cwd}/.agents/mcp.json` | 当前工作目录下的 MCP 配置 |
| 3 | `{cwd 的各级父目录}/.agents/mcp.json` | 沿工作目录向上查找，找到的第一个匹配 |

> [!NOTE]
> 查找规则与 Skill 系统完全一致：workspace → cwd → 向上查找。区别在于 Skill 查找的是 `.agents/skills/` 目录，MCP 查找的是 `.agents/mcp.json` 文件。

### 注入机制

MCP 采用**两层注入**：目录注入提示词 + 工具注入 codeAgent。

```text
阶段 1 — 连接与发现（启动时）:
  create_runtime()
    → find_mcp_config_path() 按三层规则查找 .agents/mcp.json
    → MCPManager.from_config(config_path) 解析配置
    → MCPManager.start() 逐个启动 MCP Server 子进程（stdio 传输）
    → list_all_tools() 遍历所有 Server 暴露的 tools
    → build_mcp_tools() 将 MCP tool 转换为 LangChain StructuredTool
      命名格式: {server}__{tool}（如 filesystem__read_file）

阶段 2 — 注入（workflow 开始时）:
  注入到 planner 的系统提示词（工具目录）:
    "## Available MCP Tools
     - **filesystem__read_file**: Read a file from the filesystem
     - **sqlite__query**: Execute a SQL query"

  注入到 codeAgent 的可用工具列表（可调用的 StructuredTool）:
    codeAgent 的 tools 列表 += MCP tools
    → codeAgent 可像调用 FileReadTool、BashTool 一样调用 MCP tools

阶段 3 — 调用（运行时）:
  LLM 决定调用 MCP tool
    → toolcall({ name: "filesystem__read_file", args: { path: "/data.txt" } })
    → MCPManager.call_tool("filesystem", "read_file", args)
    → MCP Server 执行 → 返回结果给 codeAgent

阶段 4 — 清理（结束时）:
  workflow 结束 / TUI 退出
    → MCPManager.shutdown() 关闭所有 Server 子进程
```

注入对象：

| 节点 | 注入内容 | 注入位置 |
|---|---|---|
| `planner` | MCP 工具目录（name + description） | 系统提示词（让 planner 知道有哪些 MCP 工具可用） |
| `codeAgent` | MCP 工具目录 + StructuredTool 对象 | 系统提示词 + 工具列表（codeAgent 可直接 toolcall 调用） |

### 核心组件

| 组件 | 文件 | 职责 |
|---|---|---|
| `MCPManager` | `mcp/client.py` | 管理 MCP Server 子进程生命周期和异步会话 |
| `find_mcp_config_path` | `mcp/config.py` | 按三层规则查找 `.agents/mcp.json` |
| `load_mcp_config` | `mcp/config.py` | 解析配置文件，返回 `dict[str, MCPServerConfig]` |
| `MCPServerConfig` | `mcp/config.py` | 单个 MCP Server 配置数据类（command / args / env） |
| `build_mcp_tools` | `mcp/tools.py` | 将 MCP Server 暴露的 tools 转换为 LangChain StructuredTool |

### MCP 与 Skill 注入机制对比

| 维度 | Skill | MCP |
|---|---|---|
| 配置来源 | `.agents/skills/<name>/SKILL.md` | `.agents/mcp.json` |
| 查找规则 | workspace → cwd → 向上查找目录 | workspace → cwd → 向上查找文件 |
| 加载时机 | 启动时扫描目录，按需加载内容 | 启动时连接所有 Server，一次性发现 tools |
| 注入方式（planner） | 目录注入提示词（name + description） | 目录注入提示词（name + description） |
| 注入方式（codeAgent） | 目录注入提示词 + SkillLoadTool 工具 | 目录注入提示词 + MCP StructuredTool 列表 |
| 执行方式 | LLM 调用 `SkillLoadTool(name)` 获取完整指令，遵循指令执行 | LLM 直接 toolcall 调用 MCP 工具，Server 执行并返回结果 |
| 作用对象 | planner / codeAgent 的行为指令扩展 | codeAgent 的工具能力扩展 |
| 生命周期 | 跟随 RuntimeState（内存中的 SkillDef） | 独立子进程，workflow 结束后关闭 |

### 传输协议

当前仅支持 **stdio** 传输（Server 作为本地子进程运行）。

## Context Engineering

### 自动压缩

`context_compressor` 使用 LangGraph 的 `RemoveMessage(REMOVE_ALL_MESSAGES)` 清空旧 messages，再写入压缩后的上下文摘要。后续节点看到的是更小的窗口，而不是越来越长的 transcript。

压缩会保留：

- 用户任务、当前计划、todo、验收标准、验证命令
- searchAgent 的研究结论和来源链接
- codeAgent 的产物、重要文件和执行摘要
- verifier 的失败原因、下一步建议和风险
- workspace 内 `TODO.md` 和 `NOTEPAD.md` 中的持久上下文

默认压缩阈值是 `400000` token，可通过环境变量调整。临时演示压缩效果：

```bash
CONTEXT_TOKEN_LIMIT=2000 uv run nekoclaw "帮我查阅鸣潮爱弥斯，并编写一个 HTML 介绍人物"
```

### 分层记忆

分层记忆把散落在 messages、state、`TODO.md` 和 `NOTEPAD.md` 中的信息收束成一个 `Memory Snapshot`。节点 prompt 统一读取三层记忆：

| 层 | 来源 | 用途 |
|---|---|---|
| `rules` | 系统自动生成 | 稳定规则、workspace 边界、文件职责，不暴露给 Agent 改写 |
| `working_memory` | graph state / `TODO.md` | 当前任务、计划、todo、验收标准、验证命令、来源、handoff、最近错误 |
| `history_summary_store` | `NOTEPAD.md` / `HISTORY_SUMMARY.md` / `context_summary` | 长期笔记、压缩后的历史摘要、最近压缩事件 |

运行时终端会展示 `Memory Snapshot` 面板，显示三层摘要、todo 数、source 数、handoff 数，以及 `NOTEPAD.md` 和 `HISTORY_SUMMARY.md` 是否存在。

## Harness Engineering

### 命令审批

BashTool 内置危险命令拦截。当 Agent 尝试运行 `uv add`、`pip install`、`npm install`、`curl`、`uvicorn` 等命令时，CLI 会展示命令和风险原因，并询问 `Approve? [y/N]`。输入 `y` 或 `yes` 才会执行，其余输入会拒绝该命令并把结构化失败结果返回给 Agent。


```bash
# inline: 高风险命令在 CLI 中询问审批（默认）
uv run nekoclaw --approval-mode inline "搭建一个 FastAPI 后端"

# deny: 高风险命令一律拒绝，适合测试和非交互运行
uv run nekoclaw --approval-mode deny "运行测试"

# auto: 高风险命令自动批准，适合受控演示
uv run nekoclaw --approval-mode auto "演示任务"
```

### BashTool 执行环境

- 每次调用启动 **fresh shell**，`export FOO=bar` 不会跨调用保留
- 生成 `.nekoclaw/shims` 放到 `PATH` 前面，把 `python`、`python3`、`pip`、`pip3` 稳定指向当前运行 NekoClaw 的 Python
- 优先加入 workspace 的 `.venv/bin`、`venv/bin` 和 `node_modules/.bin`
- 跨命令复用的环境变量可写入 `.nekoclaw.env` 或用 `BASH_ENV_FILE` 指定
- 普通命令默认超时 120 秒，最大 600 秒
- 长输出截断展示，完整 stdout/stderr 写到 `.nekoclaw/bash-outputs/`
- 长时服务通过 `run_in_background=true` 启动，输出落到 `.nekoclaw/background/`

### Checkpoint / Resume

任务中断后可恢复：

```bash
# 中断后 CLI 会打印恢复命令
uv run nekoclaw --resume .nekoclaw/workspaces/workspace-YYYYMMDD-HHMMSS-xxxxxx
```

| 模式 | 行为 |
|---|---|
| `light` | 保存 workspace 文件快照、`TODO.md`、`NOTEPAD.md`、`HISTORY_SUMMARY.md`、恢复摘要和内部 git 文件版本。恢复时让模型基于这些上下文继续任务（默认） |
| `strict` | 在 light 基础上保存可序列化 graph state 和事件日志。恢复时执行 state-backed restart，若 state 不可读则自动降级 light resume |
| `off` | 不保存 checkpoint |

#### light resume 流程

```mermaid
flowchart LR
    Resume["uv run nekoclaw --resume &lt;workspace&gt;"]
    Read["读取 RECOVERY.md / TODO.md / NOTEPAD.md / HISTORY_SUMMARY.md"]
    Task["构造 Continue task + context_summary"]
    Planner["从 planner 重新进入 workflow"]
    Finish["继续完成任务"]

    Resume --> Read --> Task --> Planner --> Finish
```

不是"回到某个 tool call 的下一行继续跑"，而是"让模型带着恢复上下文重新进入 workflow"。对中断很稳，不依赖外部数据库，人类也能直接读懂恢复材料。

#### strict resume 流程

```mermaid
flowchart LR
    Resume["--resume + --checkpoint-mode strict"]
    State["读取 state.json"]
    Runtime["重建 RuntimeState"]
    Workflow["携带恢复 state 重新进入 workflow"]
    Fallback["state 不可用则降级 light resume"]

    Resume --> State --> Runtime --> Workflow
    State -.失败.-> Fallback
```

当前 strict 的定位是 state-backed restart，也就是尽量把已有 plan、todos、messages、sources、attempts 等 state 放回 workflow，然后从 workflow 入口重新推进。比 light 带的信息更多，但仍然保持安全降级，不会因为 state 反序列化失败而让任务无法继续。

### Trace 链路观测

Trace 只做观测，不改变 Agent 行为，也不替代 checkpoint/resume。

```bash
uv run nekoclaw --trace-mode on "搭建一个 FastAPI 后端"
# 关闭 trace
uv run nekoclaw --trace-mode off "..."
```

Trace 文件位于 workspace 的 `.nekoclaw/traces/trace-*/`：

| 文件 | 作用 |
|---|---|
| `events.jsonl` | 顺序记录 run、graph update、tool call/result、handoff、checkpoint 等结构化摘要事件 |
| `summary.json` | 记录节点访问次数、工具调用数、失败工具数、审批数、checkpoint 数和最终状态 |
| `timeline.md` | 给人类阅读的简短运行时间线 |

**Trace 和 Checkpoint 的区别：** checkpoint 是为了恢复任务，回答"中断后怎么继续"；trace 是为了观测任务，回答"这次运行发生了什么"。

## 交互层：Textual TUI

除了 Rich CLI 输出，NekoClaw 提供 Textual 终端界面：

```bash
uv run nekoclaw tui
uv run nekoclaw tui "帮我创建一个简易的贪吃蛇游戏代码，并执行检查"
```

TUI 使用 `stream_session_events()` 维护持续 coding session：一次 TUI 会话默认绑定同一个 workspace，后续输入带着 session history、TODO、分层 memory、checkpoint 和 trace 继续推进。

- 顶部展示 NekoClaw 状态和像素 logo
- 中间展示事件流：执行期间显示实时进度卡片，完成后事件按阶段分组展示为可折叠的嵌套卡片（Neko Working... → Planner/SearchAgent/CodeAgent → 具体事件）；verifier 验收结果和 final 结果独立展示
- 右侧展示当前 session、workspace、phase（执行阶段和事件计数）、todo、工具调用数、审批数、checkpoint 和 trace 路径
- 底部输入消息，按 Enter 发送；一个 turn 完成后可继续输入下一轮
- 默认多轮复用同一个 workspace；输入 `/new` 切换到全新 session workspace
- 高风险 BashTool 命令在 TUI 内弹出审批对话框

TUI 子命令支持和普通 CLI 相同的运行选项：

```bash
uv run nekoclaw tui --approval-mode inline --checkpoint-mode light --trace-mode on
uv run nekoclaw tui --workspace .nekoclaw/workspaces/my-session
uv run nekoclaw tui --resume .nekoclaw/workspaces/workspace-YYYYMMDD-HHMMSS-xxxxxx
```

## 示例执行链路

以一次真实任务为例：

```bash
uv run nekoclaw "帮我查阅鸣潮爱弥斯，并编写一个 HTML 介绍人物"
```

指定 workspace：

```bash
uv run nekoclaw --workspace .nekoclaw/workspaces/demo "帮我查阅鸣潮爱弥斯，并编写一个 HTML 介绍人物"
```

典型链路：

1. CLI 创建 workspace 和 `RuntimeState`，加载 `.agents/skills/` 下的 Skill 定义，初始化 MCP 客户端（`.agents/mcp.json`）
2. `planner` 生成计划：搜索资料、创建 HTML、加入来源链接、运行检查；如有相关 Skill，通过 `SkillLoadTool` 加载指令；MCP 工具目录注入提示词
3. `planner` 通过 `CallSearchAgentTool` 把研究任务交给 `searchAgent`
4. `searchAgent` 调用 `WebSearchTool`，从 Tavily 返回摘要和来源链接
5. `planner` 收到 research notes 和 sources 后，通过 `CallCodeAgentTool` 把实现任务交给 `codeAgent`
6. `codeAgent` 调用 `TodoUpdateTool` 标记进度，调用 `FileWriteTool` 写出 HTML，并用 `BashTool` 做检查；如有 MCP 配置，可调用 MCP tools 访问外部服务
7. `codeAgent` 可调用 `NotepadAppendTool` 把重要发现写入 `NOTEPAD.md`
8. 各节点生成 `Memory Snapshot`，分层注入 prompt 并在终端展示
9. `context_monitor` 估算 token；达到阈值时进入 `context_compressor` 压缩消息窗口
10. 压缩摘要进入 state 的 `history_summary`，并持久化到 `HISTORY_SUMMARY.md`
11. `verifier` 读取分层记忆，调用工具检查结果
12. 如果 verifier 失败，失败原因回到 `planner`，planner 再次分派子 Agent 修复
13. 运行期间 checkpoint 持续刷新；中断后可用 `--resume <workspace>` 恢复
14. Trace 旁路记录完整链路，结束时 CLI 展示 `Trace Summary`
15. verifier 通过后进入 `final`，通过 LLM 生成自然语言结果总结，输出完成状态、产出物和关键细节
16. workflow 结束后关闭 MCP 服务器子进程

## Workspace 生命周期

### 目录结构

每次运行自动创建隔离的 workspace：

```text
.nekoclaw/workspaces/workspace-YYYYMMDD-HHMMSS-xxxxxx/
├─ TODO.md                  # 当前任务计划、todo、验收标准和验证命令
├─ NOTEPAD.md               # 长期工作笔记，压缩后仍可恢复关键信息
├─ HISTORY_SUMMARY.md       # 压缩后的历史摘要 store
├─ SESSION_SUMMARY.md       # TUI 多轮 session 的可读摘要
├─ .nekoclaw/
│  ├─ session/
│  │  └─ session.json       # TUI session 的结构化 turn/history 状态
│  ├─ bash-outputs/          # BashTool 长输出落盘
│  ├─ background/            # 后台任务输出
│  ├─ shims/
│  │  ├─ python              # 指向当前 NekoClaw 的 Python
│  │  ├─ python3
│  │  ├─ pip                 # 指向 python -m pip
│  │  └─ pip3
│  ├─ traces/
│  │  └─ trace-*/            # 结构化链路观测日志
│  └─ checkpoints/
│     ├─ checkpoint.json     # checkpoint 元数据和工作摘要
│     ├─ RECOVERY.md         # light resume 使用的恢复摘要
│     ├─ state.json          # strict 模式的可序列化 graph state
│     ├─ events.jsonl        # strict 模式事件日志
│     └─ git/                # 内部 workspace 文件快照仓库
└─ ... Agent 生成的代码、页面、测试和运行产物
```

默认每次新任务创建新的 `workspace-*` 目录，避免任务间污染。需要复用时可传入 `--workspace`。

### 各目录何时创建

| 目录 / 文件 | 创建时机 | 用途 |
|---|---|---|
| workspace 根目录 | CLI 调用 `create_runtime()` 时 | 所有任务产物的容器 |
| `TODO.md` | `planner` 第一次生成计划或 `TodoWriteTool` 更新时 | 当前任务的工作记忆 |
| `NOTEPAD.md` | `codeAgent` 调用 `NotepadAppendTool` 时 | 长期笔记，压缩后仍可恢复 |
| `HISTORY_SUMMARY.md` | `context_compressor` 真正压缩时 | 压缩后的结构化历史摘要 |
| `.nekoclaw/checkpoints/` | `CheckpointManager` 第一次保存时 | 可恢复的工作快照 |
| `.nekoclaw/shims/` | 第一次执行 BashTool 时 | 稳定 python/pip 工具链 |
| `.nekoclaw/bash-outputs/` | 第一次前台 BashTool 命令结束时 | 长输出落盘 |
| `.nekoclaw/background/` | BashTool 使用 `run_in_background=true` 时 | 后台服务输出 |
| `.nekoclaw/traces/` | `TraceRecorder` 第一次写入时 | 结构化链路日志 |

### workspace 根目录

创建时机：CLI 调用 `create_runtime()` 时。

默认情况下，NekoClaw 会创建一个新的目录：

```text
.nekoclaw/workspaces/workspace-YYYYMMDD-HHMMSS-xxxxxx/
```

如果用户传入 `--workspace` 或 `--resume`，则复用指定目录。

### TODO.md

创建时机：`planner` 第一次生成计划，或调用 `TodoWriteTool` 更新计划时。

用途：

- 保存当前 plan。
- 保存 todos。
- 保存 acceptance criteria。
- 保存 verification commands。

它属于分层记忆里的 working memory，也就是“当前任务正在做什么”。

### NOTEPAD.md

创建时机：`codeAgent` 调用 `NotepadAppendTool` 时。

用途：

- 保存更自由的长期笔记。
- 记录重要发现、风险、文件、下一步。
- 压缩上下文后仍能被 history summary-store 读取。

如果没有生成 `NOTEPAD.md`，说明 Agent 没有主动写长期笔记。

### HISTORY_SUMMARY.md

创建时机：`context_compressor` 真正发生上下文压缩时。

用途：

- 保存压缩后的结构化历史摘要。
- 下次节点构造 layered memory 时，会把它放进 history summary-store。

如果 checkpoint 显示 `Context compression: (none)`，所以没有生成 `HISTORY_SUMMARY.md`。

### .nekoclaw/checkpoints/

创建时机：`stream_agent_events()` 开始后，`CheckpointManager.save(status="started")` 第一次执行时。

默认 checkpoint mode 是 `light`，因此会写：

```text
.nekoclaw/checkpoints/
├─ checkpoint.json
├─ RECOVERY.md
└─ git/
```

运行过程中，checkpoint 会在关键安全点刷新：开始运行、graph update、失败/审批类工具结果、中断和结束。普通 custom event 只进入 trace，不再每次都触发 workspace manifest 和 git snapshot。任务结束时会写入 `status: finished`；用户按 `Ctrl+C` 会写入 `status: interrupted`。

### checkpoint.json

创建时机：checkpoint 安全点保存时刷新。

用途：

- 给程序读取。
- 保存 mode、status、workspace、latest_node、attempts、summary、workspace_manifest、resume_command。
- light resume 和 strict resume 都会优先参考它。

它比 `RECOVERY.md` 更结构化，但不适合直接讲给人看。

### RECOVERY.md

创建时机：checkpoint 安全点保存时刷新。

用途：

- 给人类读。
- 给 light resume 构造恢复上下文。
- 在中断后快速回答“做到哪一步了，下一步该干什么”。

### checkpoints/git/

创建时机：每次 checkpoint 保存时尝试初始化或更新。

用途：

- 这是 workspace 内部的 git 元数据目录。
- 它只给 checkpoint 文件快照使用，不会污染项目主仓库。
- 它会排除 `.nekoclaw/checkpoints/` 自身、`.venv/`、`node_modules/` 等目录。

### strict 模式的 state.json 和 events.jsonl

创建时机：使用 `--checkpoint-mode strict` 时。

light 模式不保存这两个文件。strict 模式会额外写：

```text
state.json
events.jsonl
```

用途：

- `state.json` 保存可序列化的 graph state，不包含不可序列化的 runtime handler。
- `events.jsonl` 保存运行时 custom event 和 graph update。
- strict resume 会优先尝试用 `state.json` 做 state-backed restart。如果文件不可读，会安全降级到 light resume。

### .nekoclaw/shims/

创建时机：第一次真正执行 `BashTool` 命令时。

更准确地说，`BashTool` 通过危险命令检查和审批检查后，会构造执行环境。构造环境时会调用 `_ensure_toolchain_shims()`，创建：

```text
.nekoclaw/shims/
├─ python
├─ python3
├─ pip
└─ pip3
```

用途：

- 把 `python` 和 `python3` 固定指向当前运行 NekoClaw 的 Python。
- 把 `pip` 和 `pip3` 固定为 `python -m pip`，必要时自动 `ensurepip`。
- 把 shims 目录放到 `PATH` 前面，减少系统 Python、conda Python、workspace venv 混用造成的漂移。

如果 `shims` 存在，说明至少执行过一次 BashTool 验证命令。

### .nekoclaw/bash-outputs/

创建时机：第一次前台 `BashTool` 命令结束并格式化输出时。

用途：

- BashTool 会把 stdout/stderr 截断到 `BASH_MAX_OUTPUT_CHARS`。
- 如果输出超过限制，完整 stdout/stderr 会写到这里。
- Tool result 中会返回 `stdout_path` 或 `stderr_path`，方便 Agent 和人类继续查看。

如果目录存在但为空，说明跑过 BashTool，但命令输出都比较短，没有触发长输出落盘。

### .nekoclaw/background/

创建时机：`BashTool` 使用 `run_in_background=true` 启动长时服务时。

用途：

- 保存后台任务 stdout/stderr。
- 返回 pid、stdout_path、stderr_path。
- 适合 `uvicorn`、`python -m http.server`、前端 dev server 这类不会自己退出的命令。

如果没有该目录，说明没有启动后台服务。

### .nekoclaw/traces/

创建时机：`stream_agent_events()` 创建 `TraceRecorder` 后，第一次 `run_start` 写入时。

默认 trace mode 是 `on`，每次运行会创建独立目录：

```text
.nekoclaw/traces/
└─ trace-YYYYMMDD-HHMMSS-xxxxxx/
   ├─ events.jsonl
   ├─ summary.json
   └─ timeline.md
```

用途：

- `events.jsonl` 按顺序记录 run start/end、custom event、graph update、tool call/result、handoff、checkpoint 等结构化摘要。
- `summary.json` 汇总节点访问次数、工具调用数、失败工具数、审批数、checkpoint 数、最终状态和 trace errors。
- `timeline.md` 给人类快速扫一遍链路，不需要直接读 JSONL；长任务会保留开头和结尾，中间省略的事件数会明确标出。

Trace 默认裁剪长 payload，避免把大段 tool output 或 graph state 全量写入日志。

## 项目结构

```text
NekoClaw/
├─ .agents/
│  └─ skills/
│     ├─ find-skills/SKILL.md      # 发现和安装 Skill 的指南
│     └─ frontend-design/SKILL.md  # 前端视觉设计指南
├─ src/nekoclaw/
│  ├─ agents/
│  │  ├─ search_agent.py     # searchAgent：Tavily 研究专家
│  │  └─ code_agent.py       # codeAgent：文件和命令执行专家
│  ├─ cli/
│  │  ├─ app.py              # Typer CLI 入口与 tui 子命令
│  │  ├─ formatter.py        # Rich 事件时间线展示
│  │  ├─ event_summary.py    # Rich CLI / Textual TUI 共用事件摘要
│  │  └─ tui/                # Textual 本地交互层
│  ├─ core/
│  │  ├─ agent.py            # LangGraph workflow 运行入口
│  │  ├─ approval.py         # 命令审批逻辑
│  │  ├─ checkpoint.py       # light / strict checkpoint 与 resume
│  │  ├─ paths.py            # 项目根目录与 workspace 路径
│  │  ├─ session.py          # TUI session 管理
│  │  ├─ state.py            # RuntimeState 与文件快照
│  │  └─ trace.py            # Trace 链路观测
│  ├─ graph/
│  │  ├─ memory.py           # rules / working memory / history summary-store
│  │  ├─ nodes.py            # planner / context monitor / compressor / verifier / final
│  │  ├─ state.py            # Graph state
│  │  └─ workflow.py         # StateGraph 组装与路由
│  ├─ providers/
│  │  └─ openai_provider.py  # 从 .env 创建 ChatOpenAI
│  ├─ prompts/
│  │  ├─ stage2.py           # 第 2 阶段 prompt
│  │  ├─ stage3.py           # 第 3 阶段节点与子 Agent prompt
│  │  └─ stage4.py           # Context compression prompt
│  ├─ skills/
│  │  ├─ __init__.py         # 公共接口导出
│  │  ├─ injector.py         # Prompt 注入 + SkillLoadTool 构建 + state 注入辅助
│  │  ├─ loader.py           # Skill 发现与 SKILL.md 解析
│  │  └─ registry.py         # SkillRegistry（load / get / all）
│  ├─ mcp/
│  │  ├─ __init__.py         # 公共接口导出
│  │  ├─ client.py           # MCPManager：服务器连接管理与生命周期
│  │  ├─ config.py           # .agents/mcp.json 配置解析
│  │  └─ tools.py            # MCP 工具到 LangChain StructuredTool 转换
│  └─ tools/
│     ├─ bash_tool.py        # 命令执行
│     ├─ file_tools.py       # Read / Write / Edit
│     ├─ grep_tool.py        # 内容搜索
│     ├─ notepad_tool.py     # NOTEPAD.md 长期工作笔记
│     ├─ registry.py         # 工具注册
│     ├─ todo_tool.py        # TodoWrite / TodoUpdate / TODO.md 持久化
│     └─ web_search_tool.py  # Tavily WebSearchTool
├─ assets/
├─ tests/
├─ .env.example
├─ pyproject.toml
├─ README.md
└─ uv.lock
```

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `API_KEY` | — | API 密钥 |
| `MODEL` | — | 模型名称 |
| `BASE_URL` | — | API 基础 URL |
| `TAVILY_API_KEY` | — | Tavily 搜索 API 密钥 |
| `CONTEXT_TOKEN_LIMIT` | `400000` | 上下文压缩阈值（token） |
| `BASH_DEFAULT_TIMEOUT_SECONDS` | `120` | BashTool 默认超时 |
| `BASH_MAX_TIMEOUT_SECONDS` | `600` | BashTool 最大超时 |
| `BASH_MAX_OUTPUT_CHARS` | `6000` | BashTool 输出截断字符数 |
| `BASH_ENV_FILE` | — | 额外 env 文件路径 |
| `CHECKPOINT_MODE` | `light` | checkpoint 模式（light / strict / off） |
| `TRACE_MODE` | `on` | trace 模式（on / off） |

## 测试

```bash
uv run pytest -q
```

测试覆盖工具（tools）、图节点（graph）、Skill 模块（skills）、MCP 模块（mcp）、CLI/TUI、checkpoint、session 和 trace。Skill 模块测试覆盖 frontmatter 解析、文件加载、目录扫描、注册表查询、prompt 注入和边界情况。MCP 模块测试覆盖配置解析、工具转换、Manager 生命周期和集成测试。
