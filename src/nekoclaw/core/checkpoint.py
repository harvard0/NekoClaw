"""
checkpoint —— 检查点与恢复模块。

负责在 Agent 工作流执行过程中保存检查点（checkpoint），并在任务中断后
提供恢复（resume）能力。主要功能包括：

1. **检查点保存**：在工作流每个关键节点保存当前状态快照，支持两种模式：
   - light 模式：仅保存轻量级恢复上下文（RECOVERY.md），启动快速
   - strict 模式：完整序列化整个运行时状态（state.json + events.jsonl），可精确恢复
   - off 模式：关闭检查点功能

2. **工作区快照**：通过内部 Git 仓库记录工作区文件变更历史，用于回溯

3. **恢复加载**：从已保存的检查点恢复任务上下文，重建运行时状态

4. **恢复文档生成**：自动生成 RECOVERY.md，便于人工查看和调试中断的任务状态
"""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
from dataclasses import is_dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from langchain_core.messages import BaseMessage, messages_from_dict, message_to_dict


# ── 模块级常量 ──────────────────────────────────────────────────────────────

VALID_CHECKPOINT_MODES = {"light", "strict", "off"}    # 合法的检查点模式集合
CHECKPOINT_ROOT = Path(".nekoclaw") / "checkpoints"    # 检查点在工作区内的相对根路径
CHECKPOINT_FILE = "checkpoint.json"    # 检查点主文件（包含摘要与元数据）
EVENTS_FILE = "events.jsonl"           # 事件流文件（strict 模式下逐条追加事件）
STATE_FILE = "state.json"              # 完整状态文件（strict 模式下保存）
RECOVERY_FILE = "RECOVERY.md"          # 人类可读的恢复文档
GIT_DIR = "git"                        # 内部 Git 仓库目录名
MAX_RECOVERY_TEXT = 6000               # 恢复文本最大字符数（防止上下文溢出）
MAX_MANIFEST_ITEMS = 160               # 工作区清单最大文件数



def normalize_checkpoint_mode(mode: str | None) -> str:
    """将检查点模式字符串规范化为合法值。"""
    normalized = (mode or "light").strip().lower()
    return normalized if normalized in VALID_CHECKPOINT_MODES else "light"


def checkpoint_dir(workspace: Path) -> Path:
    """返回指定工作区下的检查点存储目录路径。"""
    return workspace / CHECKPOINT_ROOT


class CheckpointManager:
    """检查点管理器，负责保存和管理 Agent 工作流的状态快照。

    - light 模式下仅生成轻量的 RECOVERY.md 恢复文档，不序列化完整状态
    - strict 模式下额外保存 state.json（完整状态）和 events.jsonl（事件流）
    - 每次保存都会同步创建工作区 Git 快照，记录文件变更历史
    - 所有模式都会生成 checkpoint.json（元数据）和 RECOVERY.md（人类可读摘要）
    """

    def __init__(self, runtime: Any, task: str = "") -> None:
        """初始化检查点管理器。

        Args:
            runtime: 运行时状态对象（RuntimeState），需提供 workspace 和 checkpoint_mode 属性。
            task: 当前任务描述文本。
        """
        self.runtime = runtime
        self.workspace = runtime.workspace
        self.mode = normalize_checkpoint_mode(getattr(runtime, "checkpoint_mode", "light"))
        self.task = task
        self.root = checkpoint_dir(self.workspace)

    @property
    def enabled(self) -> bool:
        """检查点是否启用（mode 不为 "off" 时启用）。"""
        return self.mode != "off"

    def save(
        self,
        state: dict[str, Any],
        *,
        status: str = "running",
        latest_node: str | None = None,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """保存一次检查点快照。

        根据当前模式执行不同级别的保存：
        - off 模式：直接跳过，返回 None
        - light 模式：保存 checkpoint.json + RECOVERY.md + Git 快照
        - strict 模式：额外追加事件到 events.jsonl，保存完整 state.json

        Args:
            state: 当前工作流状态字典。
            status: 当前执行状态，如 "running"、"finished"、"interrupted"。
            latest_node: 最近执行的图节点名称。
            event: 可选的触发事件数据（strict 模式下追加到事件流）。

        Returns:
            保存成功时返回 checkpoint_saved_event 事件字典，未启用时返回 None。
        """
        if not self.enabled:
            return None

        self.root.mkdir(parents=True, exist_ok=True)
        if event is not None and self.mode == "strict":
            self._append_event(event)

        if self.mode == "strict":
            _write_json(self.root / STATE_FILE, serialize_state(state))

        # 生成工作区清单（包含所有文件路径）
        manifest = workspace_manifest(self.workspace)
        
        # 创建 Git 快照
        git_commit, git_error = snapshot_workspace_git(self.workspace, self.root)
        
        # 构建checkpoint并保存
        payload = self._payload(state, status=status, latest_node=latest_node, manifest=manifest, git_commit=git_commit, git_error=git_error)
        _write_json(self.root / CHECKPOINT_FILE, payload)
        
        # 生成人类可读恢复文档
        (self.root / RECOVERY_FILE).write_text(build_recovery_markdown(payload), encoding="utf-8")

        return checkpoint_saved_event(payload)

    def _append_event(self, event: dict[str, Any]) -> None:
        """向 events.jsonl 文件追加一条事件记录（strict 模式专用）。

        每条记录包含时间戳和事件数据，以 JSON Lines 格式逐行追加，
        保证即使中途崩溃也不会丢失已写入的事件。
        """
        line = {
            "timestamp": utc_now(),
            "event": json_safe(event),
        }
        with (self.root / EVENTS_FILE).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")

    def _payload(
        self,
        state: dict[str, Any],
        *,
        status: str,
        latest_node: str | None,
        manifest: list[dict[str, Any]],
        git_commit: str | None,
        git_error: str | None,
    ) -> dict[str, Any]:
        """构建检查点持久化载荷。

        将当前工作流状态、文件路径、Git 信息等聚合为一个完整的载荷字典，
        同时写入 checkpoint.json 和 RECOVERY.md。载荷遵循 version 1 格式，
        保证向前兼容——后续版本可新增字段但不得修改已有字段的语义。

        载荷中部分字段仅在 strict 模式下有值（state_file、events_file），
        其他模式下为空字符串，恢复端应据此判断可用的恢复数据源。

        Args:
            state: 当前图状态字典，需包含 task、attempts、context_next_node 等键。
            status: 检查点状态标签（如 "saved"、"interrupted"）。
            latest_node: 最近执行完成的图节点名称，为 None 时视为空字符串。
            manifest: 工作区文件清单，由调用方扫描生成。
            git_commit: 本次检查点对应的 Git 提交哈希，为 None 表示未捕获。
            git_error: Git 操作失败时的错误信息，为 None 表示无错误。

        Returns:
            载荷字典，包含以下字段：
            - version: 载荷格式版本号（当前为 1，向前兼容）。
            - updated_at: 载荷生成时间的 ISO 8601 时间戳。
            - mode: 检查点模式（light / strict / off）。
            - status: 检查点状态标签。
            - workspace: 工作目录绝对路径。
            - checkpoint_dir: 检查点输出目录路径。
            - checkpoint_file: checkpoint.json 文件路径。
            - recovery_file: RECOVERY.md 文件路径。
            - state_file: 图状态快照文件路径（仅 strict 模式）。
            - events_file: 事件日志文件路径（仅 strict 模式）。
            - task: 当前任务描述文本。
            - latest_node: 最近执行的图节点名称。
            - next_node: 预期的下一个待执行节点。
            - attempts: 已尝试次数。
            - max_attempts: 最大允许尝试次数。
            - summary: 工作流状态摘要（用于生成 RECOVERY.md）。
            - workspace_manifest: 工作区文件清单。
            - git: Git 子对象，包含 dir、commit、error。
            - resume_command: 恢复运行的命令行字符串。
        """
        task = str(state.get("task") or self.task or "")
        summary = state_summary(state)
        return {
            "version": 1,
            "updated_at": utc_now(),
            "mode": self.mode,
            "status": status,
            "workspace": str(self.workspace),
            "checkpoint_dir": str(self.root),
            "checkpoint_file": str(self.root / CHECKPOINT_FILE),
            "recovery_file": str(self.root / RECOVERY_FILE),
            "state_file": str(self.root / STATE_FILE) if self.mode == "strict" else "",
            "events_file": str(self.root / EVENTS_FILE) if self.mode == "strict" else "",
            "task": task,
            "latest_node": latest_node or "",
            "next_node": state.get("context_next_node", ""),
            "attempts": state.get("attempts", 0),
            "max_attempts": state.get("max_attempts", 0),
            "summary": summary,
            "workspace_manifest": manifest,
            "git": {
                "dir": str(self.root / GIT_DIR),
                "commit": git_commit,
                "error": git_error,
            },
            "resume_command": resume_command(self.workspace),
        }


def checkpoint_saved_event(payload: dict[str, Any]) -> dict[str, Any]:
    """从检查点载荷中提取关键信息，构建 checkpoint_saved 事件。

    用于向外部报告检查点已保存的通知。

    Args:
        payload: 完整的检查点载荷字典。

    Returns:
        精简的事件字典，包含 type、mode、status、路径、Git 信息等。
    """
    git_info = payload.get("git") or {}
    return {
        "type": "checkpoint_saved",
        "mode": payload.get("mode", ""),
        "status": payload.get("status", ""),
        "workspace": payload.get("workspace", ""),
        "path": payload.get("checkpoint_dir", ""),
        "checkpoint_file": payload.get("checkpoint_file", ""),
        "recovery_file": payload.get("recovery_file", ""),
        "git_commit": git_info.get("commit"),
        "git_error": git_info.get("error"),
        "resume_command": payload.get("resume_command", ""),
    }


def checkpoint_resumed_event(
    *,
    workspace: Path,
    mode: str,
    source: str,
    fallback: bool = False,
    reason: str = "",
) -> dict[str, Any]:
    """构建 checkpoint_resumed 事件，报告从检查点恢复的状态。

    Args:
        workspace: 工作区路径。
        mode: 实际使用的恢复模式（light 或 strict）。
        source: 恢复数据来源文件路径。
        fallback: 是否发生了降级回退（如 strict 失败后回退到 light）。
        reason: 降级回退的原因说明。

    Returns:
        checkpoint_resumed 事件字典。
    """
    root = checkpoint_dir(workspace)
    return {
        "type": "checkpoint_resumed",
        "mode": mode,
        "workspace": str(workspace),
        "path": str(root),
        "source": source,
        "fallback": fallback,
        "reason": reason,
    }


def load_resume_inputs(
    runtime: Any,
    *,
    task: str | None = None,
    max_attempts: int = 3,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """从检查点加载恢复所需的输入数据和恢复事件。

    根据 checkpoint_mode 决定恢复策略：strict 模式尝试完整恢复，
    失败则自动降级为 light 模式。

    Args:
        runtime: 运行时状态对象（RuntimeState）。
        task: 可选的用户新任务描述。
        max_attempts: 最大重试次数。

    Returns:
        (inputs, event) 元组：工作流输入字典和 checkpoint_resumed 事件字典。
    """
    requested_mode = normalize_checkpoint_mode(getattr(runtime, "checkpoint_mode", "light"))
    if requested_mode == "strict":
        try:
            state = load_strict_state(runtime, max_attempts=max_attempts)
        except Exception as exc:
            # strict 恢复失败时自动降级为 light 模式，确保任务不会因恢复失败而完全中断
            inputs = build_light_resume_inputs(runtime, task=task, max_attempts=max_attempts)
            event = checkpoint_resumed_event(
                workspace=runtime.workspace,
                mode="light",
                source=str(checkpoint_dir(runtime.workspace) / RECOVERY_FILE),
                fallback=True,
                reason=f"strict resume unavailable: {type(exc).__name__}: {exc}",
            )
            return inputs, event
        event = checkpoint_resumed_event(
            workspace=runtime.workspace,
            mode="strict",
            source=str(checkpoint_dir(runtime.workspace) / STATE_FILE),
        )
        return state, event

    inputs = build_light_resume_inputs(runtime, task=task, max_attempts=max_attempts)
    event = checkpoint_resumed_event(
        workspace=runtime.workspace,
        mode="light",
        source=str(checkpoint_dir(runtime.workspace) / RECOVERY_FILE),
    )
    return inputs, event


def load_strict_state(runtime: Any, *, max_attempts: int = 3) -> dict[str, Any]:
    """从 state.json 加载 strict 模式的完整工作流状态。

    Args:
        runtime: 运行时状态对象，用于提供 workspace 路径。
        max_attempts: 最大重试次数。

    Returns:
        反序列化后的工作流状态字典。

    Raises:
        FileNotFoundError: state.json 不存在。
        ValueError: state.json 不是合法的 JSON 对象。
    """
    state_path = checkpoint_dir(runtime.workspace) / STATE_FILE
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("state.json is not an object")
    state = deserialize_state(raw, runtime)
    state["max_attempts"] = max_attempts
    metadata = dict(state.get("metadata", {}))
    metadata.update(
        {
            "resumed": True,
            "resume_mode": "strict",
            "resume_workspace": str(runtime.workspace),
        }
    )
    state["metadata"] = metadata
    return state


def build_light_resume_inputs(runtime: Any, *, task: str | None = None, max_attempts: int = 3) -> dict[str, Any]:
    """从轻量级恢复文档构建工作流恢复输入。

    读取 checkpoint.json、RECOVERY.md、TODO.md 等文档，组装成工作流所需的状态字典。
    适用于 light 模式，也作为 strict 模式失败时的降级回退方案。

    Args:
        runtime: 运行时状态对象（RuntimeState）。
        task: 可选的用户新任务描述。
        max_attempts: 最大重试次数。

    Returns:
        工作流输入字典，包含 task、runtime、messages、context_summary 等字段。
    """
    checkpoint = read_checkpoint(runtime.workspace)
    recovery = read_checkpoint_text(runtime.workspace, RECOVERY_FILE)
    todo = read_workspace_text(runtime.workspace, "TODO.md")
    notepad = read_workspace_text(runtime.workspace, "NOTEPAD.md")
    history = read_workspace_text(runtime.workspace, "HISTORY_SUMMARY.md")

    original_task = str(checkpoint.get("task") or "").strip()
    # 优先使用用户新传入的任务描述，否则使用检查点中的原始任务
    resume_task = normalize_resume_task(task.strip() if isinstance(task, str) and task.strip() else original_task)
    if not resume_task:
        resume_task = "Continue the interrupted NekoClaw task from the checkpoint."
    else:
        resume_task = f"Continue this NekoClaw task from the checkpoint: {resume_task}"

    # 将各恢复文档拼接为统一的上下文摘要，供 LLM 了解中断前的状态
    context_parts = [
        "# Checkpoint Recovery Context",
        recovery,
        "## TODO.md",
        todo,
        "## NOTEPAD.md",
        notepad,
        "## HISTORY_SUMMARY.md",
        history,
    ]
    context_summary = trim_text("\n\n".join(part for part in context_parts if part), MAX_RECOVERY_TEXT)
    summary = checkpoint.get("summary") if isinstance(checkpoint.get("summary"), dict) else {}

    inputs: dict[str, Any] = {
        "task": resume_task,
        "runtime": runtime,
        "messages": [],
        "attempts": 0,
        "max_attempts": max_attempts,
        "context_summary": context_summary,
        "history_summary": trim_text(history, 2400),
        "metadata": {
            "resumed": True,
            "resume_mode": "light",
            "resume_workspace": str(runtime.workspace),
            "original_task": original_task,
        },
    }
    _copy_summary_fields(inputs, summary)
    return inputs


def read_checkpoint(workspace: Path) -> dict[str, Any]:
    """读取 checkpoint.json 文件内容。

    Args:
        workspace: 工作区路径。

    Returns:
        检查点数据字典，文件不存在或解析失败时返回空字典。
    """
    path = checkpoint_dir(workspace) / CHECKPOINT_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def normalize_resume_task(task: str) -> str:
    """去除恢复任务描述中的重复前缀，提取原始任务内容。

    防止多次恢复时任务描述被嵌套追加前缀。

    Args:
        task: 可能包含恢复前缀的任务描述。

    Returns:
        去除前缀后的原始任务描述。
    """
    prefixes = (
        "Continue this NekoClaw task from the checkpoint:",
        "Continue the interrupted NekoClaw task from the checkpoint:",
    )
    normalized = task.strip()
    # 使用 while 循环处理嵌套前缀的情况（如多次恢复叠加导致的重复前缀）
    changed = True
    while changed:
        changed = False
        for prefix in prefixes:
            if normalized.startswith(prefix):
                normalized = normalized[len(prefix) :].strip()
                changed = True  # 去除了一层前缀，标记继续循环检查
    return normalized


def read_checkpoint_text(workspace: Path, name: str) -> str:
    """读取检查点目录下的文本文件内容。"""
    path = checkpoint_dir(workspace) / name
    if not path.exists():
        return ""
    try:
        return trim_text(path.read_text(encoding="utf-8", errors="replace"), MAX_RECOVERY_TEXT)
    except OSError:
        return ""


def read_workspace_text(workspace: Path, name: str) -> str:
    """读取工作区根目录下的文本文件内容（最多 2400 字符）。"""
    path = workspace / name
    if not path.exists():
        return ""
    try:
        return trim_text(path.read_text(encoding="utf-8", errors="replace"), 2400)
    except OSError:
        return ""


def serialize_state(state: dict[str, Any]) -> dict[str, Any]:
    """将工作流状态序列化为可 JSON 化的字典。

    跳过 runtime 字段，将 messages 中的 BaseMessage 对象转为字典。

    Args:
        state: 原始工作流状态字典。

    Returns:
        可直接 json.dumps 的状态字典。
    """
    serialized: dict[str, Any] = {}
    for key, value in state.items():
        if key == "runtime":
            continue  # runtime 是运行时对象引用，不可也不应序列化
        if key == "messages" and isinstance(value, list):
            # 消息列表需要特殊处理，保留 LangChain 消息类型信息
            serialized[key] = [serialize_message(message) for message in value]
            continue
        serialized[key] = json_safe(value)
    return serialized


def deserialize_state(data: dict[str, Any], runtime: Any) -> dict[str, Any]:
    """将 JSON 反序列化后的字典还原为工作流状态，注入当前 runtime 引用。"""
    state = dict(data)
    messages = state.get("messages")
    if isinstance(messages, list):
        state["messages"] = deserialize_messages(messages)
    else:
        state["messages"] = []
    state["runtime"] = runtime  # 注入当前运行时引用，恢复运行时上下文
    return state


def serialize_message(message: Any) -> dict[str, Any]:
    """将单条消息序列化为可 JSON 化的字典。"""
    if isinstance(message, BaseMessage):
        return message_to_dict(message)
    return json_safe(message)


def deserialize_messages(messages: list[Any]) -> list[BaseMessage]:
    typed_messages = [message for message in messages if isinstance(message, dict) and "type" in message and "data" in message]
    # 严格校验：若存在格式不合法的消息则整体丢弃，避免部分还原导致状态不一致
    if len(typed_messages) != len(messages):
        return []
    return list(messages_from_dict(typed_messages))


def state_summary(state: dict[str, Any]) -> dict[str, Any]:
    todos = state.get("todos", [])
    sources = state.get("sources", [])
    return {
        "plan_summary": trim_text(state.get("plan_summary", ""), 1200),
        "todos": json_safe(todos),
        "todo_count": len(todos) if isinstance(todos, list) else 0,
        "acceptance_criteria": json_safe(state.get("acceptance_criteria", [])),
        "verification_commands": json_safe(state.get("verification_commands", [])),
        "passed": state.get("passed"),
        "attempts": state.get("attempts", 0),
        "sources": json_safe(sources[:10] if isinstance(sources, list) else []),
        "source_count": len(sources) if isinstance(sources, list) else 0,
        "research_notes": trim_text(state.get("research_notes", ""), 1600),
        "code_agent_summary": trim_text(state.get("code_agent_summary", "") or state.get("last_actor_summary", ""), 1600),
        "verifier_summary": trim_text(state.get("verifier_summary", ""), 1600),
        "last_error": trim_text(state.get("last_error", ""), 1600),
        "context_summary": trim_text(state.get("context_summary", ""), 1800),
        "history_summary": trim_text(state.get("history_summary", ""), 1800),
        "final_answer": trim_text(state.get("final_answer", ""), 1800),
    }


def build_recovery_markdown(payload: dict[str, Any]) -> str:
    """根据检查点载荷生成人类可读的 RECOVERY.md 文档。

    包含任务状态、计划、TODO 列表、验收标准、验证命令、
    来源引用、各阶段摘要、工作区文件清单等完整信息，
    便于开发者在任务中断后快速了解上下文并决定恢复策略。

    Args:
        payload: 完整的检查点载荷字典。

    Returns:
        格式化的 Markdown 文本。
    """
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    manifest = payload.get("workspace_manifest") if isinstance(payload.get("workspace_manifest"), list) else []
    todos = summary.get("todos") if isinstance(summary.get("todos"), list) else []
    sources = summary.get("sources") if isinstance(summary.get("sources"), list) else []
    commands = summary.get("verification_commands") if isinstance(summary.get("verification_commands"), list) else []
    criteria = summary.get("acceptance_criteria") if isinstance(summary.get("acceptance_criteria"), list) else []

    lines = [
        "# NekoClaw Recovery",
        "",
        f"- status: {payload.get('status', '')}",
        f"- mode: {payload.get('mode', '')}",
        f"- updated_at: {payload.get('updated_at', '')}",
        f"- latest_node: {payload.get('latest_node', '')}",
        f"- next_node: {payload.get('next_node', '')}",
        f"- attempts: {payload.get('attempts', 0)} / {payload.get('max_attempts', 0)}",
        f"- workspace: {payload.get('workspace', '')}",
        f"- resume: `{payload.get('resume_command', '')}`",
        "",
        "## Task",
        payload.get("task", "") or "(unknown)",
        "",
        "## Plan",
        summary.get("plan_summary") or "(none)",
        "",
        "## Todos",
    ]
    lines.extend(_markdown_items([f"[{todo.get('status', '')}] {todo.get('content', '')}" for todo in todos]))
    lines.extend(["", "## Acceptance Criteria"])
    lines.extend(_markdown_items(criteria))
    lines.extend(["", "## Verification Commands"])
    lines.extend(_markdown_items(commands))
    lines.extend(["", "## Sources"])
    lines.extend(_markdown_items([f"{source.get('title', '')}: {source.get('url', '')}" for source in sources]))
    lines.extend(
        [
            "",
            "## Recent Summaries",
            f"- research: {summary.get('research_notes') or '(none)'}",
            f"- codeAgent: {summary.get('code_agent_summary') or '(none)'}",
            f"- verifier: {summary.get('verifier_summary') or '(none)'}",
            f"- last_error: {summary.get('last_error') or '(none)'}",
            "",
            "## Recent Files",
        ]
    )
    lines.extend(_markdown_items([f"{item.get('path', '')} ({item.get('size', 0)} bytes)" for item in manifest[:40]]))
    return "\n".join(lines).rstrip() + "\n"


def workspace_manifest(workspace: Path, *, limit: int = MAX_MANIFEST_ITEMS) -> list[dict[str, Any]]:
    """扫描工作区，生成文件清单（manifest）。

    递归遍历工作区中的所有文件，记录每个文件的相对路径、大小和修改时间。
    跳过 .git、node_modules、__pycache__ 等无关目录，以及检查点目录本身。

    Args:
        workspace: 工作区路径。
        limit: 最大扫描文件数，防止文件过多时性能问题。

    Returns:
        文件信息字典列表，每个字典包含 path、size、mtime 字段。
    """
    items: list[dict[str, Any]] = []
    if not workspace.exists():
        return items
    for path in sorted(workspace.rglob("*")):
        if len(items) >= limit:
            break
        if not path.is_file():
            continue
        # 计算文件相对于工作区根目录的相对路径，确保清单路径与具体的宿主机器环境无关
        rel = path.relative_to(workspace)
        if should_skip_workspace_path(rel):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {   
                # 将路径统一转换为使用正斜杠 (/) 分隔的 POSIX 规范字符串，保证跨操作系统表现一致
                "path": rel.as_posix(),
                "size": stat.st_size,
                # 将文件的修改时间戳转换为 UTC 时区的 ISO 8601 标准时间字符串，消除本地时区差异造成的歧义
                "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return items


def snapshot_workspace_git(workspace: Path, root: Path) -> tuple[str | None, str | None]:
    """使用内部 Git 仓库对工作区进行快照。

    在检查点目录下维护一个独立的 Git 仓库，每次保存检查点时
    将工作区当前状态提交为一个新的 commit。

    Args:
        workspace: 工作区路径。
        root: 检查点根目录路径。

    Returns:
        (git_commit, git_error) 元组：
        - git_commit: 成功时为 commit 的短哈希，失败时为 None
        - git_error: 失败时为错误描述字符串，成功时为 None
    """
    # 检查宿主机是否安装了 Git 环境，若无则静默退出，防止子进程崩溃
    if shutil.which("git") is None:
        return None, "git executable not found"

    workspace = workspace.resolve()
    root = root.resolve()
    # 设定内部 Git 数据库的专属目录（与工作区物理隔离）
    git_dir = root / GIT_DIR
    git_dir.mkdir(parents=True, exist_ok=True)
    try:
        # 初始化内部 Git 仓库（如果已存在则 -q 会静默安全跳过）
        _git(workspace, git_dir, ["init", "-q"])
        # 设置专属的提交者身份，避免读取用户全局配置，防止污染用户个人的 Git 统计
        _git(workspace, git_dir, ["config", "user.name", "NekoClaw Checkpoint"])
        _git(workspace, git_dir, ["config", "user.email", "nekoclaw-checkpoint@example.local"])
        
        # 植入“隐形”的文件忽略规则（跳过 node_modules 等）
        _ensure_git_excludes(git_dir)
       
        # 暂存工作区所有的文件变更（新增、修改、删除）
        _git(workspace, git_dir, ["add", "-A", "--", "."])
        # 获取机器可读的状态输出，检查是否有实质性的文件变动
        status = _git(workspace, git_dir, ["status", "--porcelain"]).stdout.strip()
        # 获取当前的 Commit Hash，如果没提交过则为 None
        head = git_head(workspace, git_dir)
       
        # 无变更且已有 commit → 直接返回当前 HEAD，无需重复提交
        if not status and head:
            return head, None
        args = ["commit", "-q", "-m", f"checkpoint {utc_now()}"]
        
        # 【冷启动兼容】如果是全新仓库且刚好没有文件，Git 默认拒绝空提交，需强制放行
        if not status:
            args.append("--allow-empty")  # 无变更但首次提交时允许空 commit
        _git(workspace, git_dir, args)
        return git_head(workspace, git_dir), None
    except Exception as exc:
        # 捕获权限不足、磁盘满等一切异常，并返回最后一次成功的状态
        return git_head(workspace, git_dir), f"{type(exc).__name__}: {exc}"


def git_head(workspace: Path, git_dir: Path) -> str | None:
    """获取当前最新的短 Commit Hash。"""
    try:
        # 使用底层指令安全获取 HEAD 指针的哈希值
        result = _git(workspace, git_dir, ["rev-parse", "--short", "HEAD"])
    except Exception:
        # 如果仓库刚初始化还未进行过任何 commit，HEAD 不存在会报错，此时安全返回 None
        return None
    value = result.stdout.strip()
    return value or None


def resume_command(workspace: Path) -> str:
    """生成恢复命令，用于从指定工作区恢复运行。
    使用 shlex.quote 安全转义路径中的特殊字符，防止命令注入攻击。
    Args:
        workspace: 工作区路径。

    Returns:
        恢复命令字符串。
    """
    return f"uv run nekoclaw --resume {shlex.quote(str(workspace))}"


def json_safe(value: Any) -> Any:
    """将任意类型的值转换为 JSON 序列化安全的格式。

    递归处理嵌套结构，按优先级进行以下转换：
    - LangChain BaseMessage → 通过 message_to_dict 转换
    - Path → 字符串
    - dataclass 实例 → 转为 dict 后递归处理
    - dict/list/tuple/set → 递归处理每个元素
    - 基本类型（str/int/float/bool/None）→ 直接返回
    - 其他类型 → 尝试 json.dumps 验证，失败则使用 repr()

    Args:
        value: 待转换的任意类型数据。

    Returns:
        JSON 序列化安全的数据。
    """
    # LangChain 消息对象需要特殊转换
    if isinstance(value, BaseMessage):
        return message_to_dict(value)
    # Path 对象转为字符串
    if isinstance(value, Path):
        return str(value)
    # dataclass 实例先转为 dict
    if is_dataclass(value) and not isinstance(value, type):
        return json_safe(asdict(value))
    # 字典：递归处理每个 value
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    # 列表/元组/集合：统一转为列表并递归处理
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    # JSON 基本类型直接返回
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    # 其他类型：尝试序列化验证，失败则回退到 repr
    try:
        json.dumps(value)
        return value
    except TypeError:
        return repr(value)

def trim_text(value: Any, limit: int) -> str:
    """将文本截断到指定长度，超出部分用 "..." 替代。

    如果输入不是字符串，会先通过 json_safe 转换为 JSON 字符串。

    Args:
        value: 任意值，非字符串类型会被转换为 JSON 字符串。
        limit: 最大字符数。

    Returns:
        截断后的字符串。
    """
    text = value if isinstance(value, str) else json.dumps(json_safe(value), ensure_ascii=False, default=str)
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def utc_now() -> str:
    """获取当前 UTC 时间的 ISO 格式字符串。"""
    return datetime.now(timezone.utc).isoformat()


def should_skip_workspace_path(rel: Path) -> bool:
    """判断工作区中的文件路径是否应被跳过（不纳入 manifest）。

    跳过的路径包括：
    - 检查点目录本身（.nekoclaw/checkpoints/）
    - 常见的无关目录：.git、.venv、venv、node_modules、__pycache__、.pytest_cache

    Args:
        rel: 相对于工作区根目录的路径。

    Returns:
        如果应跳过则返回 True。
    """
    parts = rel.parts
    if len(parts) >= 2 and parts[0] == ".nekoclaw" and parts[1] == "checkpoints":
        return True
    skip_names = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}
    return any(part in skip_names for part in parts)


def _copy_summary_fields(inputs: dict[str, Any], summary: dict[str, Any]) -> None:
    """从检查点摘要中复制关键字段到工作流输入字典。

    仅复制非空字段，确保恢复时保留计划、TODO、验证命令、
    来源引用、各阶段摘要和错误信息等上下文。

    Args:
        inputs: 工作流输入字典（会被原地修改）。
        summary: 检查点摘要字典。
    """
    for key in (
        "plan_summary",
        "todos",
        "acceptance_criteria",
        "verification_commands",
        "sources",
        "research_notes",
        "code_agent_summary",
        "verifier_summary",
        "last_error",
    ):
        if key in summary and summary[key]:
            inputs[key] = summary[key]


def _markdown_items(items: list[Any]) -> list[str]:
    """将列表转换为 Markdown 无序列表行。

    空列表会返回 ["- (none)"] 作为占位符。

    Args:
        items: 待转换的项目列表。

    Returns:
        Markdown 格式的列表行。
    """
    return [f"- {item}" for item in items if item] or ["- (none)"]


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """原子性地写入 JSON 文件。

    先写入临时文件（.tmp 后缀），再通过 replace 原子替换目标文件，
    防止写入过程中崩溃导致文件损坏。

    Args:
        path: 目标文件路径。
        payload: 待写入的字典数据。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _git(workspace: Path, git_dir: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """执行 Git 命令。

    使用 --git-dir 和 --work-tree 参数将内部 Git 仓库与工作区关联，
    避免与工作区自身可能存在的 .git 冲突。

    Args:
        workspace: 工作区路径（作为 --work-tree）。
        git_dir: 内部 Git 仓库目录（作为 --git-dir）。
        args: Git 子命令及参数列表。

    Returns:
        subprocess.CompletedProcess 对象。

    Raises:
        subprocess.CalledProcessError: Git 命令执行失败时。
    """
    return subprocess.run(
        # 强行指定 Git 的数据目录和工作区目录，实现物理隔离
        ["git", f"--git-dir={git_dir}", f"--work-tree={workspace}", *args],
        cwd=workspace,
        check=True,          # 命令失败时自动抛出异常，被外层 try...except 捕获
        text=True,           # 将输出解码为字符串，而非字节流
        capture_output=True, # 捕获 stdout 和 stderr，供代码解析
    )


def _ensure_git_excludes(git_dir: Path) -> None:
    """确保内部 Git 仓库的 exclude 文件包含必要的忽略规则。

    追加缺失的忽略模式（如 .venv、node_modules 等），
    防止将无关文件纳入检查点快照。

    Args:
        git_dir: 内部 Git 仓库目录路径。
    """
    exclude_path = git_dir / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    patterns = [
        ".nekoclaw/checkpoints/",
        ".venv/",
        "venv/",
        "node_modules/",
        "__pycache__/",
        ".pytest_cache/",
    ]
    # 追加写入缺失的忽略模式（不覆盖已有的规则）
    with exclude_path.open("a", encoding="utf-8") as handle:
        for pattern in patterns:
            if pattern not in existing:
                handle.write(pattern + "\n")
