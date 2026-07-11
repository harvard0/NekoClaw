"""分层记忆系统模块。

本模块实现了 NekoClaw 的分层记忆管理机制，负责组织和维护工作流的上下文信息。
分层记忆结构包括：
1. 规则层（rules）：定义工作区操作规则和约束
2. 工作记忆层（working_memory）：存储当前任务的活跃状态
3. 历史摘要层（history_summary_store）：持久化历史上下文和笔记

该模块为图节点提供统一的记忆访问接口，支持：
- 构建分层记忆快照
- 格式化记忆用于提示词注入
- 生成记忆事件用于流式输出
- 持久化和读取历史摘要

设计原则：
- 文本长度限制：防止 token 超限，所有文本字段均有字符上限
- 增量更新：通过 _short_text 和 _trim_handoffs 实现渐进式压缩
- 外部存储：历史摘要和笔记存储在文件系统，支持跨会话持久化
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from nekoclaw.core.state import RuntimeState
from nekoclaw.tools.file_tools import read_text_lossy
from nekoclaw.tools.notepad_tool import NOTEPAD_FILE, read_notepad

# 历史摘要文件名，存储在工作区根目录
HISTORY_SUMMARY_FILE = "HISTORY_SUMMARY.md"

# 规则层定义：约束智能体的工作行为
RULES_LAYER = {
    "scope": "workspace",      # 作用域：工作区级别
    "storage": "internal",     # 存储类型：内部存储
    "rules": [
        "Work inside the current workspace only.",
        "Use paths relative to the workspace; do not prefix paths with workspace/.",
        "Keep durable task context outside the raw messages transcript when possible.",
        "Treat TODO.md as working plan state, NOTEPAD.md as durable notes, and HISTORY_SUMMARY.md as compressed history.",
        "Do not expose memory write tools to agents; layered memory is assembled by the runtime.",
    ],
}

# 文本字段字符限制配置
# 用于防止 token 超限，每个字段根据其重要性和使用场景设置不同的限制
MAX_TEXT_CHARS = {
    "research_notes": 1600,              # 研究笔记
    "agent_handoff_instruction": 500,    # 智能体交接指令
    "agent_handoff_result": 700,         # 智能体交接结果
    "code_agent_summary": 1000,          # 代码智能体摘要
    "verifier_summary": 1000,            # 验证器摘要
    "last_error": 1400,                  # 最后错误信息
    "context_summary": 1600,             # 上下文摘要
    "session_context": 1800,             # 会话上下文
    "notepad": 1800,                     # 笔记内容
    "history_summary": 2200,             # 历史摘要
}


def build_layered_memory(state: dict[str, Any], *, node: str = "graph") -> dict[str, Any]:
    """构建分层记忆快照。

    将当前工作流状态聚合为三层结构的记忆快照，用于：
    1. 注入到 LLM 提示词中，提供完整的任务上下文
    2. 生成记忆事件，记录记忆状态变化
    3. 支持上下文压缩时的状态保存

    Args:
        state: 当前工作流状态字典，包含任务、计划、验证等所有信息。
        node: 当前执行节点名称，用于标识记忆快照的来源。

    Returns:
        分层记忆字典，包含以下层级：
        - rules: 规则层，定义工作区操作约束
        - working_memory: 工作记忆层，包含任务、计划、验证等活跃状态
        - history_summary_store: 历史摘要层，包含持久化的历史和笔记

    Note:
        所有文本字段都会根据 MAX_TEXT_CHARS 配置进行截断，
        以防止注入到 LLM 提示词时超出 token 限制。
    """
    # 获取运行时状态，用于访问文件系统
    runtime = state["runtime"]

    # 读取外部存储的笔记和历史摘要
    notepad = read_notepad(runtime)
    history = read_history_summary(runtime)

    # 规范化来源列表，只保留标题和 URL
    sources = [
        {
            "title": source.get("title", ""),
            "url": source.get("url", ""),
        }
        for source in state.get("sources", [])
    ]

    # 构建工作记忆层：包含当前任务的所有活跃状态
    working_memory = {
        "node": node,                    # 当前节点标识
        "task": state.get("task", ""),   # 任务描述
        "session_id": state.get("session_id", ""),           # 会话 ID
        "session_turn": state.get("session_turn", 0),        # 会话轮次
        "session_context": _short_text(state.get("session_context", ""), MAX_TEXT_CHARS["session_context"]),  # 会话上下文（截断）
        "plan_summary": state.get("plan_summary", ""),       # 计划摘要
        "todos": state.get("todos", []),                     # 待办事项列表
        "acceptance_criteria": state.get("acceptance_criteria", []),         # 验收标准
        "verification_commands": state.get("verification_commands", []),     # 验证命令
        "research_notes": _short_text(state.get("research_notes", ""), MAX_TEXT_CHARS["research_notes"]),    # 研究笔记（截断）
        "sources": sources,                                  # 来源列表
        "agent_handoffs": _trim_handoffs(state.get("agent_handoffs", [])),   # 智能体交接记录（裁剪）
        "code_agent_summary": _short_text(state.get("code_agent_summary", ""), MAX_TEXT_CHARS["code_agent_summary"]),  # 代码智能体摘要（截断）
        "verifier_summary": _short_text(state.get("verifier_summary", ""), MAX_TEXT_CHARS["verifier_summary"]),        # 验证器摘要（截断）
        "verification_checks": state.get("verification_checks", []),        # 验证检查结果
        "last_error": _short_text(state.get("last_error", ""), MAX_TEXT_CHARS["last_error"]),                          # 最后错误（截断）
        "attempts": state.get("attempts", 0),                # 已尝试次数
        "max_attempts": state.get("max_attempts", 3),        # 最大尝试次数
        "context_next_node": state.get("context_next_node", ""),  # 下一个节点
    }

    # 构建历史摘要层：包含持久化的上下文和笔记
    # 优先使用状态中的 history_summary，否则从文件读取
    history_summary = state.get("history_summary") or history.get("content", "")
    history_summary_store = {
        "history_path": HISTORY_SUMMARY_FILE,                # 历史摘要文件路径
        "history_exists": history.get("exists", False),      # 历史摘要是否存在
        "history_summary": _short_text(history_summary, MAX_TEXT_CHARS["history_summary"]),  # 历史摘要内容（截断）
        "notepad_path": NOTEPAD_FILE,                        # 笔记文件路径
        "notepad_exists": notepad.get("exists", False),      # 笔记是否存在
        "notepad": _short_text(notepad.get("content", ""), MAX_TEXT_CHARS["notepad"]),       # 笔记内容（截断）
        "context_summary": _short_text(state.get("context_summary", ""), MAX_TEXT_CHARS["context_summary"]),  # 上下文摘要（截断）
        "compression_events": state.get("compression_events", [])[-3:],  # 最近 3 次压缩事件
    }

    # 返回完整的分层记忆结构
    return {
        "rules": dict(RULES_LAYER),                        # 规则层（深拷贝）
        "working_memory": working_memory,                  # 工作记忆层
        "history_summary_store": history_summary_store,    # 历史摘要层
    }


def format_layered_memory_for_prompt(memory: dict[str, Any]) -> str:
    """将分层记忆格式化为 JSON 字符串，用于注入到 LLM 提示词。

    Args:
        memory: 分层记忆字典，由 build_layered_memory 生成。

    Returns:
        格式化的 JSON 字符串，使用 2 空格缩进，保留非 ASCII 字符。
    """
    return json.dumps(memory, ensure_ascii=False, indent=2, default=str)


def memory_event(memory: dict[str, Any], *, node: str) -> dict[str, Any]:
    """生成记忆快照事件，用于流式输出和日志记录。

    将分层记忆转换为轻量级事件对象，包含各层的统计信息，
    便于监控和调试记忆状态变化。

    Args:
        memory: 分层记忆字典，由 build_layered_memory 生成。
        node: 当前执行节点名称。

    Returns:
        记忆快照事件字典，包含：
        - type: 事件类型，固定为 "memory_snapshot"
        - node: 节点名称
        - rules_count: 规则数量
        - todo_count: 待办事项数量
        - source_count: 来源数量
        - handoff_count: 交接记录数量
        - notepad_exists: 笔记是否存在
        - history_exists: 历史摘要是否存在
        - history_path: 历史摘要文件路径
        - layers: 各层的摘要信息
    """
    working = memory.get("working_memory", {})
    history = memory.get("history_summary_store", {})
    return {
        "type": "memory_snapshot",
        "node": node,
        "rules_count": len(memory.get("rules", {}).get("rules", [])),
        "todo_count": len(working.get("todos", [])),
        "source_count": len(working.get("sources", [])),
        "handoff_count": len(working.get("agent_handoffs", [])),
        "notepad_exists": bool(history.get("notepad_exists")),
        "history_exists": bool(history.get("history_exists")),
        "history_path": history.get("history_path", HISTORY_SUMMARY_FILE),
        "layers": {
            "rules": _event_layer_summary(memory.get("rules", {})),
            "working_memory": _event_layer_summary(working),
            "history_summary_store": _event_layer_summary(history),
        },
    }


def read_history_summary(state: RuntimeState) -> dict[str, Any]:
    """从工作区读取历史摘要文件。

    Args:
        state: 运行时状态，用于访问工作区路径和记录读取操作。

    Returns:
        包含以下字段的字典：
        - ok: 操作是否成功
        - path: 文件路径（相对路径）
        - content: 文件内容，不存在时为空字符串
        - exists: 文件是否存在

    Note:
        读取操作会被记录到运行时状态中，用于跟踪文件访问。
    """
    path = state.assert_workspace_path(state.workspace / HISTORY_SUMMARY_FILE)
    if not path.exists():
        return {"ok": True, "path": HISTORY_SUMMARY_FILE, "content": "", "exists": False}
    content = read_text_lossy(path)
    state.record_read(path, complete=True)
    return {"ok": True, "path": HISTORY_SUMMARY_FILE, "content": content, "exists": True}


def persist_history_summary(state: RuntimeState, summary: str) -> dict[str, Any]:
    """将历史摘要持久化到工作区文件。

    Args:
        state: 运行时状态，用于访问工作区路径和记录写入操作。
        summary: 要写入的历史摘要内容。

    Returns:
        包含以下字段的字典：
        - ok: 操作是否成功
        - path: 文件路径（相对路径）
        - lines: 写入内容的行数

    Note:
        文件会自动创建目录结构（如果不存在）。
        内容会添加 Markdown 标题和时间戳。
    """
    path = state.assert_workspace_path(state.workspace / HISTORY_SUMMARY_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    content = f"# NekoClaw History Summary\n\n_Updated: {timestamp}_\n\n{summary.strip()}\n"
    path.write_text(content, encoding="utf-8")
    state.record_read(path, complete=True)
    return {"ok": True, "path": HISTORY_SUMMARY_FILE, "lines": len(content.splitlines())}


def _event_layer_summary(layer: dict[str, Any]) -> str:
    """生成单层记忆的摘要文本，用于事件记录。

    Args:
        layer: 记忆层字典。

    Returns:
        截断到 420 字符的 JSON 字符串，空层返回 "(empty)"。
    """
    if not layer:
        return "(empty)"
    text = json.dumps(layer, ensure_ascii=False, default=str)
    return _short_text(text, 420)


def _trim_handoffs(handoffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """裁剪智能体交接记录，保留最近 6 条并截断文本。

    Args:
        handoffs: 交接记录列表。

    Returns:
        裁剪后的交接记录列表，每条记录只保留：
        - from_agent: 来源智能体
        - to_agent: 目标智能体
        - instruction: 指令（截断到 500 字符）
        - result: 结果（截断到 700 字符）

    Note:
        只保留最近 6 条记录，防止交接历史过长。
    """
    trimmed = []
    for handoff in handoffs[-6:]:
        trimmed.append(
            {
                "from_agent": handoff.get("from_agent", ""),
                "to_agent": handoff.get("to_agent", ""),
                "instruction": _short_text(
                    str(handoff.get("instruction", "")),
                    MAX_TEXT_CHARS["agent_handoff_instruction"],
                ),
                "result": _short_text(str(handoff.get("result", "")), MAX_TEXT_CHARS["agent_handoff_result"]),
            }
        )
    return trimmed


def _short_text(text: str, limit: int) -> str:
    """截断文本到指定长度，超出部分用省略号替代。

    Args:
        text: 原始文本。
        limit: 最大字符数。

    Returns:
        截断后的文本，如果原始文本长度 <= limit 则原样返回。
    """
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
