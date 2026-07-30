"""事件摘要模块。

本模块实现了 NekoClaw 系统的事件摘要生成功能，将复杂的事件数据转换为
简洁、结构化的摘要信息，便于在 CLI 和 TUI 中显示。

主要功能：
1. 将原始事件数据转换为 EventSummary 对象
2. 支持多种事件类型的摘要生成（工作流、工具调用、搜索结果等）
3. 提供文本截断和格式化工具函数
4. 支持图事件和自定义事件的分类处理

设计特点：
- 使用不可变数据类（frozen dataclass）存储摘要信息
- 基于事件类型进行分发处理，支持扩展新的事件类型
- 提供一致的样式和分类标记，便于 UI 渲染
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EventSummary:
    """事件摘要数据类，存储格式化后的事件信息。

    Attributes:
        title: 事件标题，用于显示在 UI 的标题栏
        body: 事件主体内容，包含详细的事件信息
        category: 事件分类，用于样式和行为控制（如 event, tool_call, plan 等）
        style: Rich 样式字符串，用于文本渲染（如 cyan, green, red 等）
    """
    title: str
    body: str
    category: str = "event"
    style: str = "white"


def shorten(value: Any, limit: int = 260) -> str:
    """将任意值转换为指定长度的字符串表示。

    对于非字符串值，先转换为 JSON 字符串再截断。
    超出限制时会在末尾添加省略号（...）。

    Args:
        value: 需要转换的值，可以是任意类型
        limit: 最大字符数限制，默认为 260

    Returns:
        str: 截断后的字符串表示

    Example:
        >>> shorten("这是一个很长的字符串" * 10, 20)
        '这是一个很长的字符串这是一个很长的字符串这是一...'
        >>> shorten({"key": "value"}, 50)
        '{"key": "value"}'
    """
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def summarize_event(event: dict[str, Any]) -> EventSummary:
    """将原始事件字典转换为结构化的事件摘要。

    根据事件的 type 字段进行分发处理，支持三种主要事件类型：
    - workspace: 工作空间创建事件
    - custom_event: 自定义事件（工具调用、搜索结果等）
    - graph_event: 图执行事件（节点状态更新等）

    Args:
        event: 原始事件字典，必须包含 type 字段

    Returns:
        EventSummary: 格式化后的事件摘要对象

    Note:
        - 对于未知事件类型，会生成通用的 EventSummary
        - 子事件会递归调用相应的摘要生成函数
    """
    event_type = event.get("type")
    if event_type == "workspace":
        return EventSummary("Workspace", str(event.get("path", "")), "workspace", "blue")
    if event_type == "custom_event":
        payload = event.get("event")
        if isinstance(payload, dict):
            return summarize_custom_event(payload)
        return EventSummary("Custom Event", shorten(payload), "event", "white")
    if event_type == "graph_event":
        payload = event.get("event")
        if isinstance(payload, dict):
            return summarize_graph_event(payload)
        return EventSummary("Graph Event", shorten(payload), "event", "white")
    return EventSummary("Event", shorten(event), "event", "white")


def summarize_custom_event(event: dict[str, Any]) -> EventSummary:
    """将自定义事件转换为结构化的事件摘要。

    处理各种自定义事件类型，包括意图决策、聊天响应、会话管理、
    工具调用、搜索结果、内存快照、检查点等。

    Args:
        event: 自定义事件字典，必须包含 type 字段

    Returns:
        EventSummary: 格式化后的事件摘要对象

    Note:
        - 不同事件类型会有不同的标题、样式和内容格式
        - 计划和待办事项事件会生成表格化的摘要
        - 工具调用和结果事件会显示执行状态
    """
    event_type = event.get("type", "event")
    # 意图决策事件：显示路由选择和置信度
    if event_type == "intent_decision":
        route = str(event.get("route", "workflow"))
        return EventSummary(
            "Intent Router",
            (
                f"route: {route}\n"
                f"confidence: {event.get('confidence', 0)}\n"
                f"reason: {shorten(event.get('reason', ''), 600)}"
            ),
            "intent",
            "cyan" if route == "chat" else "magenta",
        )
    # 聊天响应事件：显示 AI 的回复内容
    if event_type == "chat_response":
        return EventSummary(
            "NekoClaw",
            f"{shorten(event.get('response', ''), 2400)}\nmode: {event.get('mode', 'lightweight')} | reason: {event.get('reason', '')}",
            "chat",
            "cyan",
        )
    # 会话开始事件：显示会话 ID 和工作空间信息
    if event_type == "session_started":
        return EventSummary(
            "Session Started",
            (
                f"session: {event.get('session_id', '')}\n"
                f"workspace: {event.get('workspace', '')}\n"
                f"turns: {event.get('turn_index', 0)}\n"
                f"resumed: {event.get('resumed', False)}"
            ),
            "session",
            "cyan",
        )
    # 会话轮次开始事件：显示当前轮次和任务
    if event_type == "session_turn_started":
        return EventSummary(
            "Session Turn",
            f"turn: {event.get('turn', 0)}\n{shorten(event.get('task', ''), 900)}",
            "session",
            "magenta",
        )
    # 会话轮次保存事件：显示轮次和路由信息
    if event_type == "session_turn_saved":
        return EventSummary(
            "Session Saved",
            (
                f"turn: {event.get('turn', 0)}\n"
                f"route: {event.get('route', '')}\n"
                f"summary: {event.get('summary_file', '')}"
            ),
            "session",
            "green",
        )
    # 计划快照和待办更新事件
    if event_type in {"plan_snapshot", "todo_update"}:
        return _summarize_plan(event, "Plan Snapshot" if event_type == "plan_snapshot" else "Todo Updated")
    # 工具调用事件：显示工具名称和参数
    if event_type == "tool_call":
        name = event.get("name", "tool")
        node = event.get("node", "agent")
        return EventSummary(f"{node} · {name}", shorten(event.get("args", {}), 500), "tool_call", "magenta")
    # 工具执行结果事件：根据成功/失败显示不同样式
    if event_type == "tool_result":
        name = event.get("name", "tool")
        node = event.get("node", "agent")
        result = event.get("result")
        ok = result.get("ok") if isinstance(result, dict) else None
        style = "green" if ok is not False else "red"
        return EventSummary(f"{node} · {name} result", _format_tool_result(result), "tool_result", style)
    # 任务移交事件：显示源代理和目标代理
    if event_type == "handoff":
        return EventSummary(
            f"Handoff · {event.get('from', 'agent')} -> {event.get('to', 'agent')}",
            shorten(event.get("task", ""), 500),
            "handoff",
            "yellow",
        )
    # 任务移交结果事件：显示移交结果摘要
    if event_type == "handoff_result":
        return EventSummary(
            f"Handoff Result · {event.get('from', 'agent')}",
            shorten(event.get("summary", ""), 600),
            "handoff",
            "green",
        )
    # 搜索结果和摘要事件：显示搜索答案和来源数量
    if event_type in {"search_results", "search_summary"}:
        sources = event.get("sources") if isinstance(event.get("sources"), list) else []
        answer = event.get("answer") or event.get("summary") or ""
        return EventSummary(
            "Search Summary",
            f"{shorten(answer, 500)}\nsources: {len(sources)}",
            "search",
            "cyan",
        )
    # 内存快照事件：显示分层内存状态
    if event_type == "memory_snapshot":
        return EventSummary("Memory Snapshot", _format_memory_snapshot(event), "memory", "cyan")
    # 上下文监控事件：显示 token 使用情况
    if event_type == "context_monitor":
        return EventSummary(
            "Context Monitor",
            (
                f"tokens: {event.get('context_token_count', event.get('token_count', 0))} / "
                f"{event.get('context_token_limit', event.get('token_limit', 0))}\n"
                f"compress: {event.get('context_should_compress', event.get('should_compress', False))}\n"
                f"next: {event.get('context_next_node', event.get('next_node', ''))}"
            ),
            "context",
            "yellow" if event.get("context_should_compress", event.get("should_compress", False)) else "blue",
        )
    # 上下文压缩事件：显示压缩前后的 token 数量
    if event_type == "context_compression":
        compression = _latest_compression(event)
        return EventSummary(
            "Context Compression",
            (
                f"tokens: {compression.get('before_tokens')} -> {compression.get('after_tokens')}\n"
                f"removed messages: {compression.get('removed_messages')}\n"
                f"next: {compression.get('next_node')}\n"
                f"{shorten(compression.get('summary', ''), 500)}"
            ),
            "context",
            "yellow",
        )
    # 检查点保存事件：显示检查点路径和恢复命令
    if event_type == "checkpoint_saved":
        return EventSummary(
            "Checkpoint Saved",
            (
                f"mode: {event.get('mode', '')}\n"
                f"status: {event.get('status', '')}\n"
                f"path: {event.get('path', '')}\n"
                f"resume: {event.get('resume_command', '')}"
            ),
            "checkpoint",
            "yellow" if event.get("status") == "interrupted" else "blue",
        )
    # 检查点恢复事件：显示恢复来源和回退状态
    if event_type == "checkpoint_resumed":
        return EventSummary(
            "Checkpoint Resumed",
            (
                f"mode: {event.get('mode', '')}\n"
                f"workspace: {event.get('workspace', '')}\n"
                f"source: {event.get('source', '')}\n"
                f"fallback: {event.get('fallback', False)}"
            ),
            "checkpoint",
            "green",
        )
    # 跟踪摘要事件：显示执行统计信息
    if event_type == "trace_summary":
        nodes = event.get("node_visits") if isinstance(event.get("node_visits"), dict) else {}
        node_text = ", ".join(f"{node}:{count}" for node, count in nodes.items()) or "(none)"
        return EventSummary(
            "Trace Summary",
            (
                f"trace: {event.get('trace_id', '')}\n"
                f"status: {event.get('status', '')}\n"
                f"path: {event.get('trace_dir', '')}\n"
                f"nodes: {node_text}\n"
                f"tools: {event.get('tool_calls', 0)} total / {event.get('failed_tool_calls', 0)} failed"
            ),
            "trace",
            "green" if event.get("status") == "finished" else "yellow",
        )
    # 未知事件类型，生成通用摘要
    return EventSummary(str(event_type), shorten(event, 1000), "event", "white")


def summarize_graph_event(payload: dict[str, Any]) -> EventSummary:
    """将图执行事件转换为结构化的事件摘要。

    处理 LangGraph 执行过程中产生的节点更新事件，包括 planner、
    codeAgent、verifier、final 等节点的状态变化。

    Args:
        payload: 图事件字典，键为节点名称，值为节点更新数据

    Returns:
        EventSummary: 格式化后的事件摘要对象

    Note:
        - 如果 payload 为空，返回通用图事件摘要
        - 不同节点类型会调用不同的摘要生成逻辑
        - 某些节点事件（如 context_monitor）会委托给 summarize_custom_event 处理
    """
    if not payload:
        return EventSummary("Graph Event", "", "graph", "white")
    # 获取第一个节点名称作为主要节点
    node = str(next(iter(payload)))
    update = payload.get(node)
    if not isinstance(update, dict):
        return EventSummary(node, shorten(update), "graph", "white")
    # planner 节点：显示计划和待办事项
    if node == "planner":
        return _summarize_plan(update, "Planner")
    # codeAgent/actor 节点：显示代码执行摘要
    if node in {"actor", "codeAgent"}:
        summary = update.get("code_agent_summary") or update.get("last_actor_summary") or update
        return EventSummary("codeAgent Summary", shorten(summary, 800), "agent", "cyan")
    # verifier 节点：显示验证结果
    if node == "verifier":
        return EventSummary("Verifier", _format_verifier(update), "verifier", "green" if update.get("passed") else "red")
    # final 节点：显示最终结果（优先使用精简的 result_summary）
    if node == "final":
        result = update.get("result_summary", "")
        full = update.get("final_answer", update)
        body = result or shorten(full, 1200)
        return EventSummary("Final", body, "final", "green")
    # 上下文监控节点：委托给自定义事件处理
    if node == "context_monitor":
        return summarize_custom_event({"type": "context_monitor", **update})
    # 上下文压缩节点：委托给自定义事件处理
    if node == "context_compressor":
        return summarize_custom_event({"type": "context_compression", **update})
    # 内存快照节点：委托给自定义事件处理
    if node == "memory_snapshot":
        return summarize_custom_event({"type": "memory_snapshot", **update})
    # 其他节点：生成通用摘要
    return EventSummary(node, shorten(update, 800), "graph", "white")


def _summarize_plan(update: dict[str, Any], title: str) -> EventSummary:
    """生成计划或待办事项的摘要。

    将计划数据格式化为包含待办事项列表和验证命令的摘要。

    Args:
        update: 包含计划信息的字典，可能包含 plan_summary、todos、verification_commands
        title: 摘要标题

    Returns:
        EventSummary: 格式化后的计划摘要对象

    Note:
        - 待办事项最多显示 6 条，超出部分显示省略信息
        - 验证命令最多显示 3 条
    """
    todos = update.get("todos") if isinstance(update.get("todos"), list) else []
    counts = _todo_counts(todos)
    lines = []
    # 添加计划摘要
    if update.get("plan_summary"):
        lines.append(shorten(update.get("plan_summary"), 500))
    # 添加待办事项列表
    if todos:
        lines.append(f"todos: {counts}")
        for todo in todos[:6]:
            lines.append(f"- {todo.get('status', 'pending')}: {todo.get('content', todo.get('description', ''))}")
        if len(todos) > 6:
            lines.append(f"... {len(todos) - 6} more")
    # 添加验证命令
    commands = update.get("verification_commands") if isinstance(update.get("verification_commands"), list) else []
    if commands:
        lines.append("verify: " + "; ".join(str(command) for command in commands[:3]))
    return EventSummary(title, "\n".join(lines), "plan", "cyan")


def _format_tool_result(result: Any) -> str:
    """格式化工具执行结果为可读字符串。

    将工具执行结果字典转换为结构化的文本表示，包括执行状态、
    输出内容、错误信息等关键字段。

    Args:
        result: 工具执行结果，可以是字典或其他类型

    Returns:
        str: 格式化后的结果字符串

    Note:
        - 对于字典类型的结果，会提取关键字段并格式化显示
        - stdout 和 stderr 会截断到 500 字符
        - 对于非字典类型，直接转换为字符串
    """
    if not isinstance(result, dict):
        return shorten(result, 700)
    # 定义需要显示的关键字段
    keys = [
        "ok",
        "exit_code",
        "timed_out",
        "duration_ms",
        "background",
        "requires_approval",
        "approved",
        "approval_id",
        "risk_reason",
        "error",
        "path",
        "stdout_path",
        "stderr_path",
    ]
    # 提取存在的字段
    lines = [f"{key}: {result[key]}" for key in keys if key in result]
    # 添加标准输出
    if result.get("stdout"):
        lines.append("stdout:\n" + shorten(result["stdout"], 500))
    # 添加标准错误
    if result.get("stderr"):
        lines.append("stderr:\n" + shorten(result["stderr"], 500))
    # 添加待办事项统计
    if "todos" in result:
        lines.append(f"todos: {len(result['todos'])} item(s)")
    return "\n".join(lines) or shorten(result, 700)


def _format_memory_snapshot(event: dict[str, Any]) -> str:
    """格式化内存快照事件为可读字符串。

    将内存快照数据转换为包含各层内存状态和统计信息的文本。

    Args:
        event: 内存快照事件字典，包含 layers 和统计信息

    Returns:
        str: 格式化后的内存快照字符串

    Note:
        - 显示三个主要内存层的状态：rules、working_memory、history_summary_store
        - 包含待办事项、来源和移交操作的统计
    """
    layers = event.get("layers") if isinstance(event.get("layers"), dict) else {}
    return "\n".join(
        [
            f"rules: {shorten(layers.get('rules', ''), 180)}",
            f"working_memory: {shorten(layers.get('working_memory', ''), 220)}",
            f"history_summary_store: {shorten(layers.get('history_summary_store', ''), 220)}",
            (
                f"todos={event.get('todo_count', 0)} sources={event.get('source_count', 0)} "
                f"handoffs={event.get('handoff_count', 0)}"
            ),
        ]
    )


def _format_verifier(update: dict[str, Any]) -> str:
    """格式化验证器结果为可读字符串。

    将验证器执行结果转换为包含验证摘要、检查结果和统计信息的文本。

    Args:
        update: 验证器更新字典，包含验证结果和检查详情

    Returns:
        str: 格式化后的验证结果字符串

    Note:
        - 显示验证器摘要（如果存在）
        - 列出各项检查的通过/失败状态和详情
        - 检查项最多显示 6 条
    """
    lines = []
    # 添加验证器摘要
    if update.get("verifier_summary"):
        lines.append(shorten(update.get("verifier_summary"), 500))
    # 添加检查结果
    checks = update.get("verification_checks") if isinstance(update.get("verification_checks"), list) else []
    if checks:
        for check in checks[:6]:
            status = "PASS" if check.get("passed") else "FAIL"
            lines.append(f"{status}: {check.get('name', 'check')} - {shorten(check.get('detail', ''), 160)}")
    # 添加统计信息
    lines.append(f"passed={update.get('passed')} | attempts={update.get('attempts')}")
    return "\n".join(lines)


def _latest_compression(event: dict[str, Any]) -> dict[str, Any]:
    """获取最新的压缩事件数据。

    从压缩事件列表中提取最新的压缩记录，如果不存在则返回原始事件。

    Args:
        event: 包含 compression_events 列表的事件字典

    Returns:
        dict: 最新的压缩事件数据，或原始事件字典

    Note:
        - 如果 compression_events 不存在或为空，返回原始事件
        - 返回列表中的最后一个元素（最新的压缩记录）
    """
    events = event.get("compression_events")
    if isinstance(events, list) and events and isinstance(events[-1], dict):
        return events[-1]
    return event


def _todo_counts(todos: list[dict[str, Any]]) -> str:
    """统计待办事项的状态分布。

    统计不同状态的待办事项数量，返回格式化的统计字符串。

    Args:
        todos: 待办事项列表，每个元素包含 status 字段

    Returns:
        str: 格式化的统计字符串，如 "completed:3, pending:2, in_progress:1"

    Note:
        - 默认状态为 "pending"
        - 结果按状态名称排序
        - 如果没有待办事项，返回 "0"
    """
    counts: dict[str, int] = {}
    for todo in todos:
        status = str(todo.get("status", "pending"))
        counts[status] = counts.get(status, 0) + 1
    return ", ".join(f"{status}:{count}" for status, count in sorted(counts.items())) or "0"
