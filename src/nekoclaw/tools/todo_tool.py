"""NekoClaw Todo 管理工具模块。

本模块实现了 NekoClaw 系统中的待办事项（Todo）管理功能，提供任务清单的
创建、更新、持久化和渲染等核心操作。

主要功能：
1. 规范化输入数据：支持多种输入格式（字符串、列表、字典等）的统一处理
2. 待办事项管理：创建和更新待办任务、验收标准、验证命令
3. 文件持久化：将任务清单渲染为 Markdown 格式并写入工作区
4. 状态跟踪：支持 pending、in_progress、completed、blocked 四种状态

设计特点：
- 采用递归方式处理嵌套数据结构，确保输入数据的灵活性
- 支持 JSON 字符串和 Markdown 列表两种文本格式的自动识别
- 渲染的 Markdown 文件可被人类和 LLM 共同理解，便于协作
"""

from __future__ import annotations

import json
from typing import Any

from nekoclaw.core.state import RuntimeState

VALID_TODO_STATUSES = {"pending", "in_progress", "completed", "blocked"}
"""有效的待办事项状态集合。

包含以下状态：
- pending: 待处理，任务尚未开始
- in_progress: 进行中，任务正在执行
- completed: 已完成，任务执行成功
- blocked: 已阻塞，任务被依赖项或其他原因阻塞
"""

TODO_FILE = "TODO.md"
"""Todo 文件的默认文件名，用于在工作区中持久化存储任务清单。"""


def _normalize_items(items: Any) -> list[str]:
    """将各种输入格式规范化为字符串列表。

    这是一个递归函数，能够处理多种嵌套的数据结构，将其转换为扁平化的
    字符串列表。支持以下输入类型：
    - str: JSON 字符串或 Markdown 列表文本
    - dict: 包含 content/description/title/text 等字段的字典
    - list: 任意嵌套的列表结构
    - 其他: 直接转换为字符串

    Args:
        items: 待规范化的输入数据，支持任意类型。

    Returns:
        list[str]: 规范化后的字符串列表，过滤掉空字符串。

    Note:
        - 对于字典类型，优先提取 content/description/title/text/command 字段
        - 对于无法识别的字典，使用递归处理所有值，键作为回退
        - 对于字符串类型，先尝试 JSON 解析，失败则按 Markdown 列表处理
    """
    # 处理字符串输入：尝试 JSON 解析或按行分割
    if isinstance(items, str):
        stripped = items.strip()
        if not stripped:
            return []
        try:
            # 尝试作为 JSON 解析
            decoded = json.loads(stripped)
        except json.JSONDecodeError:
            # 非 JSON 格式，按 Markdown 列表处理，移除前缀符号
            return [line.strip("- ").strip() for line in stripped.splitlines() if line.strip()]
        return _normalize_items(decoded)

    # 处理字典输入：提取特定字段或递归处理值
    if isinstance(items, dict):
        # 优先提取常见的内容字段
        value = items.get("content") or items.get("description") or items.get("title") or items.get("text") or items.get("command")
        if value:
            return [str(value).strip()]
        # 递归处理所有键值对
        normalized: list[str] = []
        for key, item in items.items():
            child_items = _normalize_items(item)
            normalized.extend(child_items or [str(key).strip()])
        return [item for item in normalized if item]

    # 处理列表输入：递归处理每个元素
    if isinstance(items, list):
        normalized: list[str] = []
        for item in items:
            normalized.extend(_normalize_items(item))
        return [item for item in normalized if item]

    # 处理其他类型：直接转换为字符串
    return [str(items).strip()] if items is not None and str(items).strip() else []


def write_todos(
    todos: list[str],
    acceptance_criteria: list[str],
    verification_commands: list[str],
) -> dict[str, Any]:
    """创建并验证待办事项配置。

    将原始输入数据规范化后，验证所有必需字段是否齐全。
    用于初始化新的任务清单。

    Args:
        todos: 待办任务列表，支持字符串、列表或嵌套结构。
        acceptance_criteria: 验收标准列表，用于判定任务是否完成。
        verification_commands: 验证命令列表，用于执行自动化验证。

    Returns:
        dict[str, Any]: 包含以下字段的结果字典：
            - ok (bool): 所有必需字段是否非空
            - todos (list[str]): 规范化后的待办任务列表
            - acceptance_criteria (list[str]): 规范化后的验收标准列表
            - verification_commands (list[str]): 规范化后的验证命令列表

    Note:
        返回结果中的 ok 字段仅在三个列表都非空时为 True，
        表示任务配置完整可用。
    """
    cleaned_todos = _normalize_items(todos)
    cleaned_criteria = _normalize_items(acceptance_criteria)
    cleaned_commands = _normalize_items(verification_commands)

    return {
        "ok": bool(cleaned_todos and cleaned_criteria and cleaned_commands),
        "todos": cleaned_todos,
        "acceptance_criteria": cleaned_criteria,
        "verification_commands": cleaned_commands,
    }


def update_todo(
    todos: list[dict[str, str]],
    todo_id: str,
    status: str,
    note: str = "",
) -> dict[str, Any]:
    """更新单个待办事项的状态和备注。

    根据 todo_id 查找并更新对应的待办事项，同时可选地添加备注信息。
    用于任务执行过程中的状态流转。

    Args:
        todos: 当前的待办事项列表，每个元素包含 id、status、content 等字段。
        todo_id: 要更新的待办事项 ID。
        status: 目标状态，必须是 VALID_TODO_STATUSES 中的一个。
        note: 可选的备注信息，用于记录状态变更原因或进度说明。

    Returns:
        dict[str, Any]: 包含以下字段的结果字典：
            - ok (bool): 更新是否成功
            - todo_id (str): 更新的待办事项 ID（成功时）
            - status (str): 更新后的状态（成功时）
            - note (str): 更新后的备注（成功时）
            - todos (list[dict]): 更新后的待办事项列表
            - error (str): 错误信息（失败时）

    Note:
        - status 参数必须是 "pending"、"in_progress"、"completed" 或 "blocked" 之一
        - 如果 todo_id 不存在，返回 ok=False 和错误信息
        - 更新时会创建浅拷贝，不修改原始列表中的字典对象
    """
    # 验证状态值是否有效
    if status not in VALID_TODO_STATUSES:
        return {
            "ok": False,
            "error": f"status must be one of: {', '.join(sorted(VALID_TODO_STATUSES))}",
            "todos": todos,
        }

    # 遍历列表查找并更新目标待办事项
    updated: list[dict[str, str]] = []
    found = False
    for todo in todos:
        item = dict(todo)  # 浅拷贝，避免修改原始数据
        if item.get("id") == todo_id:
            item["status"] = status
            item["note"] = note
            found = True
        updated.append(item)

    if not found:
        return {"ok": False, "error": f"unknown todo_id: {todo_id}", "todos": todos}
    return {"ok": True, "todo_id": todo_id, "status": status, "note": note, "todos": updated}


def persist_todos(
    state: RuntimeState,
    todos: list[dict[str, Any]],
    acceptance_criteria: list[str] | None = None,
    verification_commands: list[str] | None = None,
    plan_summary: str = "",
) -> dict[str, Any]:
    """将待办事项持久化到工作区的 Markdown 文件。

    将当前的任务清单、验收标准和验证命令渲染为 Markdown 格式，
    并写入工作区的 TODO.md 文件。同时记录文件读取以触发检查点机制。

    Args:
        state: 运行时状态对象，包含工作区路径等上下文信息。
        todos: 待办事项列表，每个元素包含 id、status、content 等字段。
        acceptance_criteria: 验收标准列表，默认为 None 表示不包含。
        verification_commands: 验证命令列表，默认为 None 表示不包含。
        plan_summary: 可选的计划摘要，用于在文件开头显示任务概述。

    Returns:
        dict[str, Any]: 包含以下字段的结果字典：
            - ok (bool): 持久化是否成功
            - path (str): 写入的文件相对路径（始终为 "TODO.md"）
            - lines (int): 生成的 Markdown 文件行数
            - todos (list[dict]): 传入的待办事项列表（原样返回）

    Note:
        - 文件将写入工作区根目录下的 TODO.md
        - 使用 UTF-8 编码，确保中文内容正确显示
        - 调用 state.record_read 记录文件写入，用于检查点管理
    """
    # 验证并获取安全的工作区路径
    path = state.assert_workspace_path(state.workspace / TODO_FILE)
    # 渲染 Markdown 内容
    content = render_todo_markdown(todos, acceptance_criteria or [], verification_commands or [], plan_summary)
    # 确保父目录存在
    path.parent.mkdir(parents=True, exist_ok=True)
    # 写入文件
    path.write_text(content, encoding="utf-8")
    # 记录文件操作，用于检查点管理
    state.record_read(path, complete=True)
    return {"ok": True, "path": TODO_FILE, "lines": len(content.splitlines()), "todos": todos}


def render_todo_markdown(
    todos: list[dict[str, Any]],
    acceptance_criteria: list[str],
    verification_commands: list[str],
    plan_summary: str = "",
) -> str:
    """将待办事项数据渲染为 Markdown 格式字符串。

    生成结构化的 Markdown 文档，包含任务清单、验收标准和验证命令。
    输出格式既适合人类阅读，也便于 LLM 解析。

    Args:
        todos: 待办事项列表，每个元素包含 id、status、content、note 等字段。
        acceptance_criteria: 验收标准列表。
        verification_commands: 验证命令列表。
        plan_summary: 可选的计划摘要，显示在文件开头。

    Returns:
        str: 格式化的 Markdown 字符串。

    Note:
        - 使用复选框符号表示状态：空格( )表示待处理，减号(-)表示进行中，
          x 表示已完成，感叹号(!)表示已阻塞
        - 验证命令使用行内代码格式，便于复制执行
        - 生成的文档结构清晰，支持折叠查看细节
    """
    lines = ["# NekoClaw Todo", ""]

    # 添加计划摘要部分（如果提供）
    if plan_summary:
        lines.extend(["## Plan", "", plan_summary, ""])

    # 添加待办事项列表
    lines.extend(["## Todos", ""])
    if todos:
        for todo in todos:
            status = str(todo.get("status", "pending"))
            # 状态到复选框符号的映射
            box = {"pending": " ", "in_progress": "-", "completed": "x", "blocked": "!"}.get(status, " ")
            note = str(todo.get("note", ""))
            note_text = f" — {note}" if note else ""
            lines.append(f"- [{box}] **{todo.get('id', '')}** `{status}` {todo.get('content', '')}{note_text}")
    else:
        lines.append("- [ ] No todos yet.")

    # 添加验收标准部分（如果提供）
    if acceptance_criteria:
        lines.extend(["", "## Acceptance Criteria", ""])
        lines.extend(f"- {item}" for item in acceptance_criteria)

    # 添加验证命令部分（如果提供）
    if verification_commands:
        lines.extend(["", "## Verification Commands", ""])
        lines.extend(f"- `{command}`" for command in verification_commands)

    lines.append("")
    return "\n".join(lines)
