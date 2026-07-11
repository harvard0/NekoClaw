"""
NekoClaw 会话管理模块

本模块负责管理 Agent 与用户之间的多轮对话会话，包括会话的创建、持久化、
轮次记录、上下文构建和历史压缩等功能。

会话数据以 JSON 文件形式持久化存储在 workspace 下的 .nekoclaw/session/ 目录中，
同时在 workspace 根目录生成可读的 SESSION_SUMMARY.md 摘要文件。

存储结构：
    <workspace>/
        ├── .nekoclaw/session/session.json    # 完整会话数据
        └── SESSION_SUMMARY.md                 # 可读的会话摘要

会话生命周期：
    1. load_or_create_session()  加载或初始化会话
    2. append_user_turn()        记录用户输入
    3. （Agent 处理任务）
    4. append_assistant_turn()   记录助手回复
    5. save_session()            持久化会话（含历史压缩）
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from nekoclaw.core.checkpoint import workspace_manifest


# ── 模块级常量 ──────────────────────────────────────────────────────────────

# 会话数据存储的相对路径
SESSION_ROOT = Path(".nekoclaw") / "session"

# 会话 JSON 文件名
SESSION_FILE = "session.json"

# 会话摘要 Markdown 文件名（存放在 workspace 根目录）
SESSION_SUMMARY_FILE = "SESSION_SUMMARY.md"

# 最近保留的轮次上限，超出部分将被压缩到 summary 中
MAX_RECENT_TURNS = 18

# 单轮对话内容的最大字符数，超出部分将被截断
MAX_TURN_CONTENT = 1800

# 会话压缩摘要的最大字符数
MAX_SESSION_SUMMARY = 5000

# build_session_context 输出的最大字符数
MAX_SESSION_CONTEXT = 7000


def session_dir(workspace: Path) -> Path:
    """获取会话数据存储目录路径。

    Args:
        workspace: 工作目录路径。

    Returns:
        会话目录路径，即 <workspace>/.nekoclaw/session/。
    """
    return workspace / SESSION_ROOT


def session_file(workspace: Path) -> Path:
    """获取会话 JSON 文件路径。

    Args:
        workspace: 工作目录路径。

    Returns:
        会话文件路径，即 <workspace>/.nekoclaw/session/session.json。
    """
    return session_dir(workspace) / SESSION_FILE


def session_summary_file(workspace: Path) -> Path:
    """获取会话摘要 Markdown 文件路径。

    Args:
        workspace: 工作目录路径。

    Returns:
        摘要文件路径，即 <workspace>/SESSION_SUMMARY.md。
    """
    return workspace / SESSION_SUMMARY_FILE


def load_or_create_session(workspace: Path) -> dict[str, Any]:
    """加载已有会话或创建新会话。

    如果 workspace 下已存在 session.json 文件则加载并标准化，
    否则创建一个全新的会话。加载或创建后会立即保存一次，确保文件存在且格式正确。

    Args:
        workspace: 工作目录路径，会自动创建不存在的目录。

    Returns:
        标准化后的会话字典，包含 session_id、turn_index、recent_turns 等字段。
    """
    workspace.mkdir(parents=True, exist_ok=True)
    path = session_file(workspace)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # 文件损坏或无法读取时，当作新会话处理
            raw = {}
    else:
        raw = {}
    session = _normalize_session(raw, workspace)
    save_session(workspace, session)
    return session


def append_user_turn(session: dict[str, Any], content: str) -> int:
    """向会话中追加一条用户轮次记录。

    自动递增轮次索引，更新 last_task 字段，并将用户输入追加到 recent_turns 列表中。

    Args:
        session: 当前会话字典。
        content: 用户输入的文本内容。

    Returns:
        本次轮次的序号（从 1 开始递增）。
    """
    turn = int(session.get("turn_index", 0)) + 1
    session["turn_index"] = turn
    session["last_task"] = content
    _append_turn(
        session,
        {
            "turn": turn,
            "role": "user",
            "route": "",  # 用户轮次不涉及路由
            "content": trim_text(content, MAX_TURN_CONTENT),
            "timestamp": utc_now(),
        },
    )
    return turn


def append_assistant_turn(
    session: dict[str, Any],
    *,
    turn: int,
    route: str,
    content: str,
    summary: str = "",
) -> None:
    """向会话中追加一条助手轮次记录。

    更新会话的 last_route 和 last_final_answer 字段，并将助手回复追加到 recent_turns。
    每条记录包含完整的回复内容和简短摘要，摘要用于历史压缩时的信息保留。

    Args:
        session: 当前会话字典。
        turn: 对应的轮次序号（应与之前的 append_user_turn 返回值一致）。
        route: 处理路由标识，如 "workflow" 或 "chat"。
        content: 助手的完整回复文本。
        summary: 回复的简短摘要，为空时使用 content 的截断版本。
    """
    session["last_route"] = route
    trimmed_content = trim_text(content, MAX_TURN_CONTENT)
    session["last_final_answer"] = trimmed_content
    _append_turn(
        session,
        {
            "turn": turn,
            "role": "assistant",
            "route": route,
            "content": trimmed_content,
            "summary": trim_text(summary or content, 700),
            "timestamp": utc_now(),
        },
    )


def save_session(workspace: Path, session: dict[str, Any]) -> dict[str, Any]:
    """将会话数据持久化到磁盘。

    执行以下操作：
    1. 标准化会话数据结构
    2. 压缩过旧的轮次记录（保留最近 MAX_RECENT_TURNS 条）
    3. 更新 updated_at 时间戳
    4. 写入 session.json
    5. 生成 SESSION_SUMMARY.md 可读摘要

    Args:
        workspace: 工作目录路径。
        session: 待保存的会话字典。

    Returns:
        标准化后的会话字典（与传入的 session 是同一对象的引用）。
    """
    workspace.mkdir(parents=True, exist_ok=True)
    session = _normalize_session(session, workspace)
    # 超过 MAX_RECENT_TURNS 的旧轮次会被压缩到 summary 中
    _compact_session(session)
    session["updated_at"] = utc_now()
    path = session_file(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(session, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    # 同步生成可读的 Markdown 摘要文件
    session_summary_file(workspace).write_text(build_session_summary_markdown(workspace, session), encoding="utf-8")
    return session


def build_session_context(workspace: Path, session: dict[str, Any] | None = None) -> str:
    """构建会话上下文的 JSON 字符串，供 Agent 在处理任务时参考。

    上下文包含以下信息：
    - 会话元信息（session_id、turn_index、workspace）
    - 历史压缩摘要（summary）
    - 最近一轮的任务和回复（last_task、last_final_answer）
    - 最近 MAX_RECENT_TURNS 轮的精简记录（recent_turns）
    - workspace 中的最近文件列表（recent_files，最多 30 个）

    输出会被截断到 MAX_SESSION_CONTEXT（7000）字符以内，避免占用过多 token。

    Args:
        workspace: 工作目录路径。
        session: 已有会话字典，为 None 时会自动加载或创建。

    Returns:
        JSON 格式的会话上下文字符串。
    """
    session = _normalize_session(session or load_or_create_session(workspace), workspace)
    # 获取 workspace 中的文件清单，排除会话内部文件
    manifest = workspace_manifest(workspace, limit=40)
    files = [
        item.get("path", "")
        for item in manifest
        if item.get("type") == "file" and not str(item.get("path", "")).startswith(".nekoclaw/session/")
    ][:30]
    # 构建最近轮次的精简版本（缩短 content 和 summary 以节省 token）
    recent_turns = [
        {
            "turn": turn.get("turn"),
            "role": turn.get("role", ""),
            "route": turn.get("route", ""),
            "content": trim_text(str(turn.get("content", "")), 600),
            "summary": trim_text(str(turn.get("summary", "")), 300),
        }
        for turn in session.get("recent_turns", [])[-MAX_RECENT_TURNS:]
    ]
    payload = {
        "session_id": session.get("session_id", ""),
        "turn_index": session.get("turn_index", 0),
        "workspace": str(workspace),
        "summary": trim_text(str(session.get("summary", "")), 1800),
        "last_route": session.get("last_route", ""),
        "last_task": str(session.get("last_task", "")),
        "last_final_answer": trim_text(str(session.get("last_final_answer", "")), 900),
        "recent_turns": recent_turns,
        "recent_files": files,
    }
    return trim_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), MAX_SESSION_CONTEXT)


def session_started_event(workspace: Path, session: dict[str, Any], *, resumed: bool = False) -> dict[str, Any]:
    """构建会话启动事件。

    在会话初始化完成后生成，包含会话 ID、工作目录、是否恢复等元信息。

    Args:
        workspace: 工作目录路径。
        session: 当前会话字典。
        resumed: 是否从已有会话恢复。

    Returns:
        会话启动事件字典，type 为 "session_started"。
    """
    return {
        "type": "session_started",
        "session_id": session.get("session_id", ""),
        "workspace": str(workspace),
        "turn_index": session.get("turn_index", 0),
        "resumed": resumed,
        "session_file": str(session_file(workspace)),
        "summary_file": str(session_summary_file(workspace)),
    }


def session_turn_started_event(workspace: Path, session: dict[str, Any], *, turn: int, task: str) -> dict[str, Any]:
    """构建会话轮次开始事件。

    在用户输入被记录后、Agent 开始处理前生成。

    Args:
        workspace: 工作目录路径。
        session: 当前会话字典。
        turn: 本次轮次序号。
        task: 用户输入的任务文本（会被截断到 900 字符）。

    Returns:
        轮次开始事件字典，type 为 "session_turn_started"。
    """
    return {
        "type": "session_turn_started",
        "session_id": session.get("session_id", ""),
        "workspace": str(workspace),
        "turn": turn,
        "task": task,
    }


def session_turn_saved_event(workspace: Path, session: dict[str, Any], *, turn: int, route: str) -> dict[str, Any]:
    """构建会话轮次保存事件。

    在助手回复被记录并持久化后生成，表示一轮对话完成。

    Args:
        workspace: 工作目录路径。
        session: 当前会话字典。
        turn: 本次轮次序号。
        route: 本次轮次的处理路由（"workflow" 或 "chat"）。

    Returns:
        轮次保存事件字典，type 为 "session_turn_saved"。
    """
    return {
        "type": "session_turn_saved",
        "session_id": session.get("session_id", ""),
        "workspace": str(workspace),
        "turn": turn,
        "route": route,
        "turn_count": len(session.get("recent_turns", [])),
        "summary_file": str(session_summary_file(workspace)),
    }


def build_session_summary_markdown(workspace: Path, session: dict[str, Any]) -> str:
    """生成可读的会话摘要 Markdown 文档。

    包含会话元信息、压缩摘要和最近轮次的简要记录，
    便于用户直接查看会话历史而无需解析 JSON。

    Args:
        workspace: 工作目录路径。
        session: 当前会话字典。

    Returns:
        Markdown 格式的会话摘要字符串。
    """
    lines = [
        "# NekoClaw Session Summary",
        "",
        f"- session_id: {session.get('session_id', '')}",
        f"- workspace: {workspace}",
        f"- turns: {session.get('turn_index', 0)}",
        f"- updated_at: {session.get('updated_at', '')}",
        f"- last_route: {session.get('last_route', '') or '(none)'}",
        "",
        "## Summary",
        "",
        str(session.get("summary", "") or "(no compressed summary yet)"),
        "",
        "## Recent Turns",
        "",
    ]
    for turn in session.get("recent_turns", [])[-MAX_RECENT_TURNS:]:
        role = turn.get("role", "")
        route = f" / {turn.get('route')}" if turn.get("route") else ""
        lines.append(f"- turn {turn.get('turn')}: {role}{route}: {trim_text(str(turn.get('content', '')), 260)}")
    return "\n".join(lines).rstrip() + "\n"


def trim_text(text: str, limit: int) -> str:
    """截断文本到指定长度，超出部分用 "..." 替代。

    Args:
        text: 原始文本，None 或空值会被当作空字符串处理。
        limit: 最大字符数。

    Returns:
        截断后的文本。如果原始文本不超过 limit 则原样返回。
    """
    text = text or ""
    if len(text) <= limit:
        return text
    # 保留 limit-3 个字符 + "..." 后缀，总长度恰好为 limit
    return text[: max(0, limit - 3)] + "..."


def utc_now() -> str:
    """获取当前 UTC 时间的 ISO 8601 格式字符串。

    Returns:
        如 "2024-01-15T12:30:45.123456+00:00" 格式的时间字符串。
    """
    return datetime.now(timezone.utc).isoformat()


def _normalize_session(raw: dict[str, Any], workspace: Path) -> dict[str, Any]:
    """标准化会话数据结构。

    确保会话字典包含所有必需字段，并对类型和长度进行规范化处理。
    对于缺失的字段使用 setdefault 设置默认值，不会覆盖已有数据。

    Args:
        raw: 原始会话数据（可能来自 JSON 文件或为空字典）。
        workspace: 工作目录路径，用于设置 workspace 字段。

    Returns:
        标准化后的会话字典。
    """
    now = utc_now()
    session = dict(raw) if isinstance(raw, dict) else {}
    # 设置各字段的默认值（仅在字段不存在时生效）
    session.setdefault("version", 1)
    session.setdefault("session_id", f"session-{uuid4().hex[:8]}")
    session.setdefault("workspace", str(workspace))
    session.setdefault("created_at", now)
    session.setdefault("updated_at", now)
    session.setdefault("turn_index", 0)
    session.setdefault("summary", "")
    session.setdefault("recent_turns", [])
    session.setdefault("last_route", "")
    session.setdefault("last_task", "")
    session.setdefault("last_final_answer", "")
    # 防御性处理：确保 recent_turns 是列表类型
    if not isinstance(session.get("recent_turns"), list):
        session["recent_turns"] = []
    # 强制使用当前 workspace 路径（防止会话文件被移动后路径失效）
    session["workspace"] = str(workspace)
    session["turn_index"] = int(session.get("turn_index") or 0)
    session["summary"] = trim_text(str(session.get("summary", "")), MAX_SESSION_SUMMARY)
    return session


def _append_turn(session: dict[str, Any], turn: dict[str, Any]) -> None:
    """向会话的 recent_turns 列表追加一条轮次记录。

    使用 list() 创建副本再追加，避免直接修改可能导致的引用问题。

    Args:
        session: 当前会话字典。
        turn: 轮次记录字典，包含 turn、role、route、content、timestamp 等字段。
    """
    turns = list(session.get("recent_turns", []))
    turns.append(turn)
    session["recent_turns"] = turns


def _compact_session(session: dict[str, Any]) -> None:
    """压缩会话历史，将超出上限的旧轮次合并到 summary 中。

    当 recent_turns 超过 MAX_RECENT_TURNS 时：
    1. 将最旧的轮次提取出来
    2. 将每条旧轮次格式化为一行摘要文本
    3. 追加到 session["summary"] 中
    4. 仅保留最近 MAX_RECENT_TURNS 条轮次

    这样可以在有限的上下文窗口中保留更多历史信息，
    旧轮次的完整内容虽然丢失，但摘要仍可供 Agent 参考。

    Args:
        session: 当前会话字典，会被原地修改。
    """
    turns = list(session.get("recent_turns", []))
    if len(turns) <= MAX_RECENT_TURNS:
        return
    # 分离旧轮次和保留的最近轮次
    older = turns[: -MAX_RECENT_TURNS]
    kept = turns[-MAX_RECENT_TURNS:]
    additions = []
    for turn in older:
        role = turn.get("role", "")
        route = f"/{turn.get('route')}" if turn.get("route") else ""
        # 优先使用 summary（更短），其次使用 content
        summary = turn.get("summary") or turn.get("content", "")
        additions.append(f"turn {turn.get('turn')}: {role}{route}: {trim_text(str(summary), 260)}")
    # 将旧轮次摘要追加到现有 summary 后面
    existing = str(session.get("summary", ""))
    session["summary"] = trim_text("\n".join(part for part in [existing, *additions] if part), MAX_SESSION_SUMMARY)
    session["recent_turns"] = kept
