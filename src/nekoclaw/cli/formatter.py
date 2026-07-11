"""CLI 格式化输出模块。

本模块实现了 NekoClaw 系统的命令行输出格式化功能，负责将各种事件
和状态信息以美观、结构化的方式显示在终端中。

主要功能：
1. 使用 Rich 库进行终端输出美化
2. 支持多种事件类型的格式化显示（工具调用、搜索结果、验证结果等）
3. 提供安全的输出函数，处理编码异常
4. 支持表格、面板等多种展示形式

设计特点：
- 基于 Rich 库构建，支持丰富的终端样式和布局
- 使用统一的 Panel 组件展示事件信息
- 提供截断函数防止输出过长
- 支持颜色编码，不同状态使用不同颜色标识
"""

from __future__ import annotations

import json
from typing import Any

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

# 全局 Console 实例，用于所有 Rich 输出
console = Console()

# 待办事项状态符号映射
STATUS_SYMBOLS = {
    "pending": "[ ]",
    "in_progress": "[>]",
    "completed": "[x]",
    "blocked": "[!]",
}

# 待办事项状态样式映射
STATUS_STYLES = {
    "pending": "dim",
    "in_progress": "bold yellow",
    "completed": "bold green",
    "blocked": "bold red",
}


def safe_echo(message: Any = "", **_: Any) -> None:
    """安全地输出消息到控制台。

    将任意类型的消息转换为字符串后输出，忽略额外的关键字参数。
    使用 Rich Console 进行输出，确保编码安全。

    Args:
        message: 要输出的消息，可以是任意类型
        **_: 忽略的关键字参数（兼容性保留）
    """
    console.print(str(message))


def safe_secho(message: Any = "", **kwargs: Any) -> None:
    """安全地输出带样式的消息到控制台。

    支持通过 fg 或 style 参数指定文本颜色/样式。

    Args:
        message: 要输出的消息，可以是任意类型
        **kwargs: 可选参数，支持 fg（前景色）和 style（样式）
    """
    color = kwargs.get("fg") or kwargs.get("style")
    console.print(str(message), style=color)


def _shorten(value: Any, limit: int = 260) -> str:
    """将任意值截断为指定长度的字符串。

    对于非字符串值，先转换为 JSON 字符串。
    超出限制时在末尾添加省略号（...）。

    Args:
        value: 需要截断的值
        limit: 最大字符数，默认为 260

    Returns:
        str: 截断后的字符串
    """
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def print_event(event: dict[str, Any]) -> None:
    """打印事件到控制台。

    根据事件类型分发到不同的渲染函数，支持三种主要事件类型：
    - workspace: 工作空间事件
    - custom_event: 自定义事件
    - graph_event: 图执行事件

    Args:
        event: 事件字典，必须包含 type 字段
    """
    event_type = event.get("type")
    if event_type == "workspace":
        console.print(Panel(str(event["path"]), title="Workspace", border_style="blue", box=box.ROUNDED))
        return
    if event_type == "custom_event":
        print_custom_event(event["event"])
        return
    if event_type == "graph_event":
        print_graph_event(event["event"])
        return
    console.print(_shorten(event))


def print_custom_event(event: dict[str, Any]) -> None:
    """打印自定义事件到控制台。

    根据事件类型分发到对应的渲染函数，支持多种事件类型：
    - intent_decision: 意图路由决策
    - chat_response: 聊天响应
    - session_*: 会话管理事件
    - plan_snapshot/todo_update: 计划和待办事项
    - tool_call/tool_result: 工具调用和结果
    - handoff/handoff_result: 任务移交
    - search_results/search_summary: 搜索结果
    - memory_snapshot: 内存快照
    - context_*: 上下文监控和压缩
    - checkpoint_*: 检查点管理
    - trace_summary: 执行跟踪摘要

    Args:
        event: 自定义事件字典，必须包含 type 字段
    """
    event_type = event.get("type")
    # 意图决策事件
    if event_type == "intent_decision":
        render_intent_decision(event)
        return
    # 聊天响应事件
    if event_type == "chat_response":
        render_chat_response(event)
        return
    # 会话管理事件
    if event_type in {"session_started", "session_turn_started", "session_turn_saved"}:
        render_session_event(event)
        return
    # 计划快照事件
    if event_type == "plan_snapshot":
        render_plan(event, title=f"Plan Snapshot · {event.get('node', 'graph')}")
        return
    # 待办更新事件
    if event_type == "todo_update":
        render_plan(event, title="Todo Updated", border_style="yellow")
        return
    # 工具调用事件
    if event_type == "tool_call":
        console.print(
            Panel(
                _format_args(event.get("args", {})),
                title=f"Tool Call · {event.get('node', 'agent')} · {event.get('name')}",
                border_style="magenta",
                box=box.ROUNDED,
            )
        )
        return
    # 工具结果事件
    if event_type == "tool_result":
        result = event.get("result")
        style = "green"
        if isinstance(result, dict) and result.get("ok") is False:
            style = "red"
        console.print(
            Panel(
                _format_tool_result(result),
                title=f"Tool Result · {event.get('node', 'agent')} · {event.get('name')}",
                border_style=style,
                box=box.ROUNDED,
            )
        )
        return
    # 任务移交事件
    if event_type == "handoff":
        render_handoff(event)
        return
    # 任务移交结果事件
    if event_type == "handoff_result":
        render_handoff_result(event)
        return
    # 搜索结果事件
    if event_type == "search_results":
        render_sources(event.get("sources", []), title=f"searchAgent · {event.get('query', '')}", answer=event.get("answer", ""))
        return
    # 搜索摘要事件
    if event_type == "search_summary":
        render_sources(event.get("sources", []), title="searchAgent Summary", answer=event.get("summary", ""))
        return
    # 内存快照事件
    if event_type == "memory_snapshot":
        render_memory_snapshot(event)
        return
    # 上下文监控事件
    if event_type == "context_monitor":
        render_context_monitor(event)
        return
    # 上下文压缩事件
    if event_type == "context_compression":
        render_context_compression(event)
        return
    # 检查点保存事件
    if event_type == "checkpoint_saved":
        render_checkpoint_saved(event)
        return
    # 检查点恢复事件
    if event_type == "checkpoint_resumed":
        render_checkpoint_resumed(event)
        return
    # 跟踪摘要事件
    if event_type == "trace_summary":
        render_trace_summary(event)
        return
    # 未知事件类型，使用通用格式
    console.print(Panel(_shorten(event, 1000), title="Event", box=box.ROUNDED))


def render_intent_decision(event: dict[str, Any]) -> None:
    """渲染意图决策事件为面板显示。

    显示意图路由器的决策结果，包括路由类型、置信度和原因。

    Args:
        event: 意图决策事件字典，包含 route、confidence、reason 字段
    """
    lines = [
        f"route: {event.get('route', '')}",
        f"confidence: {event.get('confidence', 0)}",
        f"reason: {_shorten(event.get('reason', ''), 600)}",
    ]
    # 聊天路由使用青色，工作流路由使用洋红色
    style = "cyan" if event.get("route") == "chat" else "magenta"
    console.print(Panel("\n".join(lines), title="Intent Router", border_style=style, box=box.ROUNDED))


def render_chat_response(event: dict[str, Any]) -> None:
    """渲染聊天响应事件为面板显示。

    显示 AI 的聊天回复内容，包括模式和原因信息。

    Args:
        event: 聊天响应事件字典，包含 response、mode、reason 字段
    """
    lines = [_shorten(event.get("response", ""), 1600)]
    reason = event.get("reason")
    if reason:
        lines.append(f"\nmode: {event.get('mode', 'lightweight')} | reason: {reason}")
    console.print(Panel("\n".join(lines), title="NekoClaw", border_style="cyan", box=box.ROUNDED))


def render_session_event(event: dict[str, Any]) -> None:
    """渲染会话管理事件为面板显示。

    根据会话事件类型（开始、轮次、保存）显示不同的信息。

    Args:
        event: 会话事件字典，包含 type 和相关会话信息
    """
    event_type = event.get("type", "")
    # 会话开始事件
    if event_type == "session_started":
        title = "Session Started"
        lines = [
            f"session: {event.get('session_id', '')}",
            f"workspace: {event.get('workspace', '')}",
            f"turns: {event.get('turn_index', 0)}",
            f"resumed: {event.get('resumed', False)}",
        ]
    # 会话轮次事件
    elif event_type == "session_turn_started":
        title = "Session Turn"
        lines = [
            f"turn: {event.get('turn', 0)}",
            f"task: {_shorten(event.get('task', ''), 900)}",
        ]
    # 会话保存事件
    else:
        title = "Session Saved"
        lines = [
            f"turn: {event.get('turn', 0)}",
            f"route: {event.get('route', '')}",
            f"summary: {event.get('summary_file', '')}",
        ]
    console.print(Panel("\n".join(lines), title=title, border_style="cyan", box=box.ROUNDED))


def print_graph_event(payload: dict[str, Any]) -> None:
    """打印图执行事件到控制台。

    处理 LangGraph 执行过程中产生的节点更新事件，根据节点类型
    分发到不同的渲染函数。

    Args:
        payload: 图事件字典，键为节点名称，值为节点更新数据
    """
    if not isinstance(payload, dict):
        console.print(_shorten(payload))
        return

    for node, update in payload.items():
        if not isinstance(update, dict):
            console.print(Panel(_shorten(update), title=str(node), box=box.ROUNDED))
            continue
        # planner 节点：显示计划
        if node == "planner":
            render_plan(update, title="Planner", border_style="cyan")
        # codeAgent/actor 节点：显示代码执行摘要
        elif node in {"actor", "codeAgent"}:
            summary = update.get("code_agent_summary") or update.get("last_actor_summary")
            if summary:
                console.print(Panel(_shorten(summary, 1200), title="codeAgent Summary", border_style="cyan"))
        # verifier 节点：显示验证结果
        elif node == "verifier":
            render_verifier(update)
        # 内存快照节点
        elif node == "memory_snapshot":
            render_memory_snapshot(update)
        # 上下文监控节点
        elif node == "context_monitor":
            render_context_monitor(update)
        # 上下文压缩节点
        elif node == "context_compressor":
            render_context_compression(update)
        # final 节点：显示最终结果
        elif node == "final":
            render_final(update)
        # 其他节点：通用显示
        else:
            console.print(Panel(_shorten(update, 1200), title=str(node), box=box.ROUNDED))


def render_plan(update: dict[str, Any], *, title: str, border_style: str = "cyan") -> None:
    """渲染计划或待办事项为表格面板。

    将计划数据格式化为包含待办事项列表和验证命令的 Rich Panel。

    Args:
        update: 包含计划信息的字典
        title: 面板标题
        border_style: 面板边框样式，默认为 cyan
    """
    plan = update.get("plan_summary", "")
    todos = update.get("todos", [])
    commands = update.get("verification_commands", [])

    # 创建待办事项表格
    table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("State", no_wrap=True)
    table.add_column("Todo")
    table.add_column("Note", style="dim")
    for todo in todos:
        status = todo.get("status", "pending")
        table.add_row(
            todo.get("id", ""),
            Text(STATUS_SYMBOLS.get(status, "[?]"), style=STATUS_STYLES.get(status, "")),
            todo.get("content", ""),
            todo.get("note", ""),
        )

    # 构建面板内容
    command_text = "\n".join(f"  - {command}" for command in commands)
    body = Table.grid(expand=True)
    if plan:
        body.add_row(Text(plan, style="bold"))
    if todos:
        body.add_row(table)
    if commands:
        body.add_row(Text("Verifier commands\n" + command_text, style="green"))
    console.print(Panel(body, title=title, border_style=border_style, box=box.ROUNDED))


def render_verifier(update: dict[str, Any]) -> None:
    """渲染验证器结果为表格面板。

    显示验证检查的结果，包括通过/失败状态和详细信息。

    Args:
        update: 验证器更新字典，包含验证结果和检查详情
    """
    # 创建验证结果表格
    table = Table(box=box.SIMPLE_HEAVY, header_style="bold")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")
    checks = update.get("verification_checks") or []
    # 处理检查结果
    if checks:
        for check in checks:
            ok = bool(check.get("passed"))
            status = Text("PASS" if ok else "FAIL", style="bold green" if ok else "bold red")
            table.add_row(check.get("name", "check"), status, _shorten(check.get("detail", ""), 260))
    else:
        # 处理命令执行结果
        for result in update.get("verification_results", []):
            ok = bool(result.get("ok"))
            status = Text("PASS" if ok else "FAIL", style="bold green" if ok else "bold red")
            output = result.get("stdout") or result.get("stderr") or ""
            table.add_row(result.get("command", ""), status, _shorten(output, 260))
    # 构建面板内容
    footer = f"passed={update.get('passed')} | attempts={update.get('attempts')}"
    panel_grid = Table.grid(expand=True)
    summary = update.get("verifier_summary")
    if summary:
        panel_grid.add_row(Text(_shorten(summary, 600), style="bold"))
    panel_grid.add_row(table)
    panel_grid.add_row(Text(footer, style="yellow"))
    console.print(Panel(panel_grid, title="Verifier", border_style="green" if update.get("passed") else "red"))


def render_final(update: dict[str, Any]) -> None:
    """渲染最终结果为面板显示。

    显示任务执行的最终结果，根据是否包含 PASSED 关键字使用不同颜色。

    Args:
        update: 最终结果字典，包含 final_answer 字段
    """
    answer = update.get("final_answer", "")
    style = "green" if "PASSED" in answer else "red"
    console.print(Panel(_shorten(answer, 2000), title="Final", border_style=style, box=box.ROUNDED))


def render_context_monitor(update: dict[str, Any]) -> None:
    """渲染上下文监控事件为面板显示。

    显示当前上下文的 token 使用情况、是否需要压缩等信息。

    Args:
        update: 上下文监控事件字典，包含 token 计数和压缩状态
    """
    should = bool(update.get("context_should_compress", update.get("should_compress")))
    token_count = update.get("context_token_count", update.get("token_count", 0))
    token_limit = update.get("context_token_limit", update.get("token_limit", 0))
    next_node = update.get("context_next_node", update.get("next_node", ""))
    message_count = update.get("message_count")
    lines = [
        f"tokens: {token_count} / {token_limit}",
        f"compress: {should}",
        f"next: {next_node}",
    ]
    if message_count is not None:
        lines.append(f"messages: {message_count}")
    # 需要压缩时使用黄色边框，否则使用蓝色
    console.print(
        Panel(
            "\n".join(lines),
            title="Context Monitor",
            border_style="yellow" if should else "blue",
            box=box.ROUNDED,
        )
    )


def render_context_compression(update: dict[str, Any]) -> None:
    """渲染上下文压缩事件为面板显示。

    显示上下文压缩的结果，包括压缩前后的 token 数量和摘要。

    Args:
        update: 上下文压缩事件字典，包含压缩前后的 token 信息
    """
    events = update.get("compression_events")
    # 获取最新的压缩事件
    if events:
        event = events[-1]
    else:
        event = update
    lines = [
        f"tokens: {event.get('before_tokens')} -> {event.get('after_tokens')}",
        f"removed messages: {event.get('removed_messages')}",
        f"next: {event.get('next_node')}",
    ]
    summary = event.get("summary")
    if summary:
        lines.append("summary:\n" + _shorten(summary, 900))
    console.print(Panel("\n".join(lines), title="Context Compression", border_style="yellow", box=box.ROUNDED))


def render_memory_snapshot(update: dict[str, Any]) -> None:
    """渲染内存快照事件为面板显示。

    显示分层内存系统的状态，包括各层内容和统计信息。

    Args:
        update: 内存快照事件字典，包含 layers 和统计信息
    """
    layers = update.get("layers", {})
    # 创建内存层表格
    table = Table(box=box.SIMPLE_HEAVY, header_style="bold")
    table.add_column("Layer", no_wrap=True)
    table.add_column("Summary")
    for name in ("rules", "working_memory", "history_summary_store"):
        table.add_row(name, _shorten(layers.get(name, ""), 360))

    # 统计信息
    footer = (
        f"node={update.get('node', '')} | "
        f"rules={update.get('rules_count', 0)} | "
        f"todos={update.get('todo_count', 0)} | "
        f"sources={update.get('source_count', 0)} | "
        f"handoffs={update.get('handoff_count', 0)} | "
        f"notepad={update.get('notepad_exists')} | "
        f"history={update.get('history_exists')} {update.get('history_path', '')}"
    )
    body = Table.grid(expand=True)
    body.add_row(table)
    body.add_row(Text(footer, style="yellow"))
    console.print(Panel(body, title="Memory Snapshot", border_style="cyan", box=box.ROUNDED))


def render_checkpoint_saved(event: dict[str, Any]) -> None:
    """渲染检查点保存事件为面板显示。

    显示检查点保存的状态、路径和恢复命令。

    Args:
        event: 检查点保存事件字典，包含检查点路径和状态信息
    """
    lines = [
        f"mode: {event.get('mode', '')}",
        f"status: {event.get('status', '')}",
        f"path: {event.get('path', '')}",
        f"checkpoint: {event.get('checkpoint_file', '')}",
        f"recovery: {event.get('recovery_file', '')}",
        f"git: {event.get('git_commit') or '(not available)'}",
        f"resume: {event.get('resume_command', '')}",
    ]
    if event.get("git_error"):
        lines.append(f"git_error: {_shorten(event.get('git_error'), 180)}")
    # 中断状态使用黄色，否则使用蓝色
    style = "yellow" if event.get("status") == "interrupted" else "blue"
    console.print(Panel("\n".join(lines), title="Checkpoint Saved", border_style=style, box=box.ROUNDED))


def render_checkpoint_resumed(event: dict[str, Any]) -> None:
    """渲染检查点恢复事件为面板显示。

    显示从检查点恢复的状态和相关信息。

    Args:
        event: 检查点恢复事件字典，包含恢复来源和状态信息
    """
    lines = [
        f"mode: {event.get('mode', '')}",
        f"workspace: {event.get('workspace', '')}",
        f"source: {event.get('source', '')}",
        f"fallback: {event.get('fallback', False)}",
    ]
    if event.get("reason"):
        lines.append(f"reason: {_shorten(event.get('reason'), 300)}")
    console.print(Panel("\n".join(lines), title="Checkpoint Resumed", border_style="green", box=box.ROUNDED))


def render_trace_summary(event: dict[str, Any]) -> None:
    """渲染执行跟踪摘要为面板显示。

    显示任务执行的完整跟踪信息，包括节点访问、工具调用统计等。

    Args:
        event: 跟踪摘要事件字典，包含执行统计和路径信息
    """
    node_visits = event.get("node_visits") if isinstance(event.get("node_visits"), dict) else {}
    node_text = ", ".join(f"{node}:{count}" for node, count in node_visits.items()) or "(none)"
    lines = [
        f"trace: {event.get('trace_id', '')}",
        f"status: {event.get('status', '')}",
        f"duration_ms: {event.get('duration_ms', 0)}",
        f"path: {event.get('trace_dir', '')}",
        f"nodes: {node_text}",
        f"tools: {event.get('tool_calls', 0)} total / {event.get('failed_tool_calls', 0)} failed",
        f"approvals: {event.get('approval_count', 0)}",
        f"checkpoints: {event.get('checkpoint_count', 0)}",
        f"final: {event.get('final_status', '') or '(unknown)'}",
    ]
    errors = event.get("errors") if isinstance(event.get("errors"), list) else []
    if errors:
        lines.append("errors: " + _shorten(errors, 260))
    # 完成状态使用绿色，否则使用黄色
    style = "green" if event.get("status") == "finished" else "yellow"
    console.print(Panel("\n".join(lines), title="Trace Summary", border_style=style, box=box.ROUNDED))


def _format_args(args: Any) -> str:
    """格式化工具参数为显示字符串。

    Args:
        args: 工具参数，可以是任意类型

    Returns:
        str: 截断后的参数字符串，最大 900 字符
    """
    return _shorten(args, 900)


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
        return _shorten(result, 900)
    # 定义需要显示的关键字段
    keys = [
        "ok",
        "type",
        "path",
        "exit_code",
        "timed_out",
        "duration_ms",
        "background",
        "pid",
        "requires_approval",
        "approved",
        "approval_id",
        "risk_reason",
        "error",
    ]
    # 提取存在的字段
    lines = [f"{key}: {result[key]}" for key in keys if key in result]
    # 添加标准输出
    if "stdout" in result and result["stdout"]:
        lines.append("stdout:\n" + _shorten(result["stdout"], 500))
    # 添加标准错误
    if "stderr" in result and result["stderr"]:
        lines.append("stderr:\n" + _shorten(result["stderr"], 500))
    # 添加输出文件路径
    for path_key in ("stdout_path", "stderr_path"):
        if result.get(path_key):
            lines.append(f"{path_key}: {result[path_key]}")
    # 添加待办事项统计
    if "todos" in result:
        lines.append(f"todos: {len(result['todos'])} item(s)")
    # 添加文档内容
    if "heading" in result:
        lines.append(f"heading: {result['heading']}")
    if "content" in result and result["content"]:
        lines.append("content:\n" + _shorten(result["content"], 500))
    # 添加搜索结果
    if "answer" in result and result["answer"]:
        lines.append("answer:\n" + _shorten(result["answer"], 500))
    if "results" in result:
        lines.append(f"sources: {len(result['results'])} item(s)")
    # 添加摘要
    if "summary" in result and result["summary"]:
        lines.append("summary:\n" + _shorten(result["summary"], 500))
    if "sources" in result:
        lines.append(f"sources: {len(result['sources'])} item(s)")
    # 如果没有提取到任何字段，使用通用格式
    if not lines:
        lines.append(_shorten(result, 900))
    return "\n".join(lines)


def render_handoff(event: dict[str, Any]) -> None:
    """渲染任务移交事件为面板显示。

    显示任务从一个代理移交给另一个代理的信息。

    Args:
        event: 任务移交事件字典，包含 from、to、instruction 字段
    """
    title = f"Handoff · {event.get('from', 'agent')} -> {event.get('to', 'agent')}"
    console.print(Panel(_shorten(event.get("instruction", ""), 900), title=title, border_style="blue", box=box.ROUNDED))


def render_handoff_result(event: dict[str, Any]) -> None:
    """渲染任务移交结果为面板显示。

    显示任务移交后的执行结果。

    Args:
        event: 任务移交结果事件字典，包含 from、to、result 字段
    """
    title = f"Return · {event.get('from', 'agent')} -> {event.get('to', 'agent')}"
    console.print(Panel(_shorten(event.get("result", ""), 1200), title=title, border_style="cyan", box=box.ROUNDED))


def render_sources(sources: list[dict[str, Any]], *, title: str, answer: str = "") -> None:
    """渲染搜索结果来源为表格面板。

    显示搜索结果的来源列表，包括标题、URL 和内容摘要。

    Args:
        sources: 来源列表，每个元素包含 title、url、content 字段
        title: 面板标题
        answer: 搜索答案，显示在表格上方
    """
    # 创建来源表格
    table = Table(box=box.SIMPLE_HEAVY, header_style="bold")
    table.add_column("Title")
    table.add_column("URL")
    table.add_column("Snippet")
    # 最多显示 6 个来源
    for source in sources[:6]:
        table.add_row(
            _shorten(source.get("title", ""), 48),
            _shorten(source.get("url", ""), 58),
            _shorten(source.get("content", ""), 120),
        )
    # 构建面板内容
    body = Table.grid(expand=True)
    if answer:
        body.add_row(Text(_shorten(answer, 900), style="bold"))
    if sources:
        body.add_row(table)
    console.print(Panel(body, title=title, border_style="blue", box=box.ROUNDED))
