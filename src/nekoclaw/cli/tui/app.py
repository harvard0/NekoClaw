"""NekoClaw 文本用户界面（TUI）主应用模块。

本模块实现了 NekoClaw 系统的文本用户界面，基于 Textual 框架构建，
提供持久化的编码会话体验。

主要功能：
1. 支持多轮对话和任务执行
2. 实时显示事件流和执行状态
3. 交互式审批高风险命令
4. 侧边栏显示会话状态和统计信息
5. 支持从检查点恢复执行

设计特点：
- 基于 Textual 框架，提供现代化的终端 UI 体验
- 使用消息队列实现线程安全的事件处理
- 支持事件分类和样式化显示
- 提供可折叠的事件卡片，便于查看详细信息
- 集成分层内存系统和检查点管理
"""

from __future__ import annotations

import json
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Iterable, Literal

from rich.pretty import Pretty
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widgets import Collapsible, Footer, Header, Input, Static

from nekoclaw.cli.event_summary import EventSummary, shorten, summarize_event
from nekoclaw.cli.tui.approval import ApprovalGate, ApprovalModal
from nekoclaw.cli.tui.logo import render_logo
from nekoclaw.core.approval import ApprovalDecision, ApprovalRequest
from nekoclaw.core.agent import stream_session_events
from nekoclaw.core.paths import default_workspace


# 事件流工厂类型，用于创建事件流迭代器
StreamFactory = Callable[..., Iterable[dict[str, Any]]]


class AgentEventMessage(Message):
    """代理事件消息，用于从工作线程向主线程传递事件。

    Attributes:
        event: 事件字典，包含事件类型和数据
    """

    def __init__(self, event: dict[str, Any]) -> None:
        super().__init__()
        self.event = event


class RunFinishedMessage(Message):
    """运行完成消息，用于通知主线程任务执行结束。

    Attributes:
        status: 执行状态，如 finished、interrupted、failed
    """

    def __init__(self, status: str) -> None:
        super().__init__()
        self.status = status


class ApprovalRequestedMessage(Message):
    """审批请求消息，用于触发审批对话框。

    Attributes:
        gate: 审批门控对象，用于等待审批决策
    """

    def __init__(self, gate: ApprovalGate) -> None:
        super().__init__()
        self.gate = gate


class NekoClawTuiApp(App[None]):
    """NekoClaw 文本用户界面主应用类。

    基于 Textual 框架构建的终端应用，提供持久化的编码会话体验。
    支持多轮对话、实时事件流显示、交互式审批等功能。

    Attributes:
        initial_task: 初始任务，启动后自动执行
        workspace: 当前工作空间路径
        session_workspace: 会话工作空间路径
        max_attempts: 最大尝试次数
        approval_mode: 审批模式
        checkpoint_mode: 检查点模式
        trace_mode: 跟踪模式
        resume: 恢复路径
        stream_factory: 事件流工厂函数
        running: 是否正在运行任务
        run_count: 运行次数
        approval_count: 审批次数
        failed_tool_count: 失败工具调用次数
        tool_count: 总工具调用次数
        latest_workspace: 最新工作空间路径
        latest_checkpoint: 最新检查点路径
        latest_trace: 最新跟踪路径
        session_id: 会话 ID
        session_turn: 当前会话轮次
        last_route: 最后路由
        sidebar_text: 侧边栏文本
        todos: 待办事项列表
        _state_lock: 状态锁，用于线程安全
    """
    CSS = """
    Screen {
        background: #101113;
        color: #d7d1c9;
    }

    #root {
        height: 1fr;
    }

    #top {
        height: 14;
        border-bottom: solid #2f3437;
        padding: 0 2;
        background: #151719;
    }

    #logo {
        width: auto;
        max-width: 70%;
        height: 13;
        content-align: left middle;
        overflow: hidden;
    }

    #title-block {
        width: 1fr;
        height: 13;
        padding-left: 2;
        content-align: left middle;
    }

    #title {
        text-style: bold;
        color: #f3ede3;
    }

    #status {
        color: #9aa4a6;
    }

    #subtitle {
        color: #7fd6c2;
    }

    #body {
        height: 1fr;
    }

    #events {
        width: 1fr;
        height: 100%;
        border-right: solid #2f3437;
        padding: 1 1;
        background: #101113;
    }

    #sidebar {
        width: 36;
        min-width: 30;
        height: 100%;
        padding: 1 1;
        background: #151719;
    }

    #side-title {
        text-style: bold;
        color: #f4bf75;
        margin-bottom: 1;
    }

    #side-state {
        color: #d7d1c9;
    }

    #input-row {
        height: 3;
        border: round #4a8f86;
        padding: 0 1;
        background: #151719;
    }

    #prompt {
        width: 3;
        height: 1;
        content-align: center middle;
        color: #7fd6c2;
        text-style: bold;
    }

    #task-input {
        width: 1fr;
        height: 1;
        border: none;
        background: #151719;
        color: #f3ede3;
    }

    #hint {
        color: #8a9294;
        width: 32;
        height: 1;
        padding-left: 1;
        content-align: right middle;
    }

    .event-card {
        height: auto;
        min-height: 1;
        margin: 0 0 1 0;
        padding: 0 1;
        border-left: solid #3f474b;
    }

    .event-summary {
        height: auto;
        min-height: 1;
    }

    .event-running {
        border-left: solid #f4bf75;
    }

    .event-success {
        border-left: solid #7fd68a;
    }

    .event-error {
        border-left: solid #ef6f6c;
    }

    .event-info {
        border-left: solid #7fd6c2;
    }

    .event-user {
        border-left: solid #f4bf75;
        background: #222426;
    }

    .detail {
        height: auto;
        max-height: 12;
        color: #b7b0a8;
        padding: 0 1 1 1;
    }

    .event-card-inner {
        height: auto;
        min-height: 1;
        margin: 0 0 0 1;
        padding: 0 0 0 1;
        border-left: solid #3f474b;
    }

    .event-card-inner .event-summary {
        height: auto;
        min-height: 1;
    }

    .event-card-inner .detail {
        height: auto;
        max-height: 10;
        color: #b7b0a8;
        padding: 0 1 1 1;
    }

    .event-card-sub {
        height: auto;
        min-height: 1;
        margin: 0 0 0 0;
        padding: 0 0 0 1;
        border-left: solid #4a8f86;
    }

    .event-card-sub .event-summary {
        height: auto;
        min-height: 1;
    }
    """

    # 键绑定配置
    BINDINGS = [
        ("ctrl+c", "cancel_or_quit", "Cancel/Quit"),
        ("ctrl+l", "clear_events", "Clear"),
        ("ctrl+q", "quit", "Quit"),
    ]

    def __init__(
        self,
        *,
        initial_task: str | None = None,
        workspace: Path | None = None,
        max_attempts: int = 3,
        approval_mode: Literal["inline", "auto", "deny"] = "inline",
        checkpoint_mode: Literal["light", "strict", "off"] = "light",
        trace_mode: Literal["on", "off"] = "on",
        resume: Path | None = None,
        stream_factory: StreamFactory = stream_session_events,
    ) -> None:
        """初始化 TUI 应用。

        Args:
            initial_task: 可选的初始任务，启动后自动执行
            workspace: 工作空间路径，默认自动创建
            max_attempts: 最大尝试次数，默认为 3
            approval_mode: 审批模式，可选 inline/auto/deny
            checkpoint_mode: 检查点模式，可选 light/strict/off
            trace_mode: 跟踪模式，可选 on/off
            resume: 从现有工作空间恢复的路径
            stream_factory: 事件流工厂函数，默认为 stream_session_events
        """
        super().__init__()
        self.initial_task = initial_task
        self.workspace = resume or workspace or default_workspace()
        self.session_workspace = self.workspace
        self.max_attempts = max_attempts
        self.approval_mode = approval_mode
        self.checkpoint_mode = checkpoint_mode
        self.trace_mode = trace_mode
        self.resume = resume
        self.stream_factory = stream_factory
        self.running = False
        self.run_count = 0
        self.approval_count = 0
        self.failed_tool_count = 0
        self.tool_count = 0
        self.latest_workspace = str(self.session_workspace)
        self.latest_checkpoint = ""
        self.latest_trace = ""
        self.session_id = ""
        self.session_turn = 0
        self.last_route = ""
        self.sidebar_text = ""
        self.todos: list[dict[str, Any]] = []
        self._state_lock = Lock()
        # 流式阶段追踪：按 node 分组缓冲，阶段结束时创建 2 级嵌套卡片
        self._phase_buffer: list[EventSummary] = []  # 当前阶段的事件缓冲
        self._last_final_answer: str = ""
        # 实时占位卡片：任务执行期间在事件流中显示进展
        self._live_card: Vertical | None = None
        self._live_body: Static | None = None

    def compose(self) -> ComposeResult:
        """构建 UI 布局。

        创建应用的 UI 组件树，包括：
        - 顶部区域：Logo、标题、状态
        - 主体区域：事件流、侧边栏
        - 底部区域：输入框、提示信息

        Returns:
            ComposeResult: UI 组件树
        """
        yield Header(show_clock=True)
        with Vertical(id="root"):
            # 顶部区域：Logo 和标题
            with Horizontal(id="top"):
                yield Static(render_logo(max_width=94, max_rows=13), id="logo")
                with Vertical(id="title-block"):
                    yield Static("NekoClaw", id="title")
                    yield Static("ready", id="status")
                    yield Static("coding session with context + harness", id="subtitle")
            # 主体区域：事件流和侧边栏
            with Horizontal(id="body"):
                yield VerticalScroll(id="events")
                with Vertical(id="sidebar"):
                    yield Static("Session", id="side-title")
                    yield Static("", id="side-state")
            # 底部区域：输入框
            with Horizontal(id="input-row"):
                yield Static("❯", id="prompt")
                yield Input(placeholder="Chat or ask for coding work, then press Enter", id="task-input")
                yield Static("Enter send · /new session · Ctrl+L clear", id="hint")
        yield Footer()

    def on_mount(self) -> None:
        """应用挂载时的初始化处理。

        在应用启动后执行以下操作：
        - 显示欢迎信息
        - 刷新侧边栏
        - 聚焦输入框
        - 如果有初始任务，自动开始执行
        """
        self._write_welcome()
        self._refresh_sidebar()
        self.query_one("#task-input", Input).focus()
        # 如果有初始任务，在刷新后自动开始执行
        if self.initial_task:
            self.call_after_refresh(self.start_task, self.initial_task, self.resume)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """处理输入提交事件。

        当用户在输入框中按下 Enter 时触发。
        支持 /new 命令创建新会话，其他输入作为任务执行。

        Args:
            event: 输入提交事件
        """
        if event.input.id != "task-input":
            return
        task = event.value.strip()
        # 忽略空输入或正在运行的任务
        if not task or self.running:
            return
        event.input.value = ""
        # 处理 /new 命令
        if task == "/new":
            self.start_new_session()
            return
        self.start_task(task, None)

    def on_agent_event_message(self, message: AgentEventMessage) -> None:
        """处理代理事件消息。

        Args:
            message: 代理事件消息
        """
        self._handle_event(message.event)

    def on_run_finished_message(self, message: RunFinishedMessage) -> None:
        """处理运行完成消息。

        当任务执行完成时，刷写剩余缓冲，显示结果摘要并重新启用输入框。

        Args:
            message: 运行完成消息
        """
        self._flush_phase()
        self.running = False
        self.resume = None
        self.query_one("#task-input", Input).disabled = False
        self.query_one("#task-input", Input).focus()
        # 显示结果摘要而非仅状态
        status = message.status
        if self._last_final_answer:
            result_line = self._last_final_answer.split("\n")[0]
            self.query_one("#status", Static).update(f"{status} · {shorten(result_line, 100)}; ready")
        else:
            self.query_one("#status", Static).update(f"{status}; ready for next task")
        self._refresh_sidebar()

    def on_approval_requested_message(self, message: ApprovalRequestedMessage) -> None:
        """处理审批请求消息。

        当需要人工审批时，显示审批对话框。

        Args:
            message: 审批请求消息
        """
        workspace = self.latest_workspace or str(self.workspace or "")
        self.push_screen(ApprovalModal(message.gate.request, workspace), self._resolve_approval(message.gate))

    def action_cancel_or_quit(self) -> None:
        """取消当前任务或退出应用。

        如果正在运行任务，显示警告并要求使用 Ctrl+Q 退出。
        否则直接退出应用。
        """
        if self.running:
            self.notify("A run is active. Press Ctrl+Q to quit and let checkpoint handle recovery.", severity="warning")
            return
        self.exit()

    def action_clear_events(self) -> None:
        """清除事件流显示。

        移除所有事件卡片并重新显示欢迎信息。
        """
        self.query_one("#events", VerticalScroll).remove_children()
        self._write_welcome()

    def start_task(self, task: str, resume: Path | None = None) -> None:
        """开始执行任务。

        在新的工作线程中启动任务执行，更新 UI 状态。

        Args:
            task: 任务描述
            resume: 从检查点恢复的路径
        """
        # 防止重复运行
        if self.running:
            self.notify("NekoClaw is already running a task.", severity="warning")
            return
        self.running = True
        self.run_count += 1
        self.todos = []
        self.failed_tool_count = 0
        self.tool_count = 0
        self._last_final_answer = ""
        # 禁用输入框并更新状态
        self.query_one("#task-input", Input).disabled = True
        self.query_one("#status", Static).update("running")
        self._refresh_sidebar()
        self._write_run_start(task, resume)
        # 在工作线程中执行任务流
        self.run_worker(lambda: self._run_stream(task, resume), thread=True, exclusive=False, name=f"nekoclaw-run-{self.run_count}")

    def _run_stream(self, task: str, resume: Path | None) -> None:
        """执行任务事件流。

        在工作线程中运行，通过消息队列向主线程发送事件。

        Args:
            task: 任务描述
            resume: 从检查点恢复的路径
        """
        status = "finished"
        try:
            # 获取审批处理器
            approval_handler = self._approval_handler if self.approval_mode == "inline" else None
            # 流式执行任务
            for event in self.stream_factory(
                task,
                session_workspace=self.session_workspace,
                max_attempts=self.max_attempts,
                approval_mode=self.approval_mode,
                approval_handler=approval_handler,
                checkpoint_mode=self.checkpoint_mode,
                resume_workspace=resume,
                trace_mode=self.trace_mode,
            ):
                self.call_from_thread(self.post_message, AgentEventMessage(event))
        except KeyboardInterrupt:
            status = "interrupted"
        except Exception as exc:
            status = "failed"
            # 发送错误事件
            error_event = {"type": "custom_event", "event": {"type": "tui_error", "error": f"{type(exc).__name__}: {exc}"}}
            self.call_from_thread(self.post_message, AgentEventMessage(error_event))
        finally:
            # 发送完成消息
            self.call_from_thread(self.post_message, RunFinishedMessage(status))

    def _approval_handler(self, request: ApprovalRequest) -> ApprovalDecision:
        """审批处理器，用于 inline 模式。

        创建审批门控对象并通过消息队列请求审批。

        Args:
            request: 审批请求

        Returns:
            ApprovalDecision: 审批决策
        """
        gate = ApprovalGate(request)
        self.call_from_thread(self.post_message, ApprovalRequestedMessage(gate))
        return gate.wait()

    def _resolve_approval(self, gate: ApprovalGate) -> Callable[[bool | None], None]:
        """创建审批回调函数。

        Args:
            gate: 审批门控对象

        Returns:
            Callable: 审批回调函数
        """
        def resolve(result: bool | None) -> None:
            approved = bool(result)
            gate.resolve(approved)
            self._refresh_sidebar()

        return resolve

    def _handle_event(self, event: dict[str, Any]) -> None:
        """处理事件并更新 UI（流式阶段追踪）。

        所有中间事件缓冲到一个阶段，直到 final 事件才刷写为 2 级嵌套卡片。
        chat/user 事件单独展示，verifier 等不单独刷写。

        Args:
            event: 事件字典
        """
        self._update_state_from_event(event)
        if self._should_hide_event(event):
            self._refresh_sidebar()
            return
        summary = summarize_event(event)
        # 重要事件：刷写缓冲后单独展示
        if summary.category in self._FLUSH_CATEGORIES:
            self._flush_phase()
            self._write_summary(summary)
        else:
            self._phase_buffer.append(summary)
            self._ensure_live_card()
            phase = self._infer_phase()
            self._update_live_card(f"{phase} · {len(self._phase_buffer)} events buffered")
        self._refresh_sidebar()

    def _update_state_from_event(self, event: dict[str, Any]) -> None:
        """从事件更新应用状态。

        使用状态锁确保线程安全。

        Args:
            event: 事件字典
        """
        with self._state_lock:
            # 工作空间事件
            if event.get("type") == "workspace":
                self.latest_workspace = str(event.get("path", ""))
                self.session_workspace = Path(self.latest_workspace)
                return
            payload = event.get("event")
            # 图事件：遍历所有节点更新
            if event.get("type") == "graph_event" and isinstance(payload, dict):
                for update in payload.values():
                    if isinstance(update, dict):
                        self._update_from_payload(update)
            # 自定义事件
            elif event.get("type") == "custom_event" and isinstance(payload, dict):
                self._update_from_payload(payload)

    def _update_from_payload(self, payload: dict[str, Any]) -> None:
        """从事件载荷更新状态。

        Args:
            payload: 事件载荷字典
        """
        # 更新待办事项
        if isinstance(payload.get("todos"), list):
            self.todos = payload["todos"]
        # 统计工具调用
        if payload.get("type") == "tool_call":
            self.tool_count += 1
        # 统计工具结果
        if payload.get("type") == "tool_result":
            result = payload.get("result")
            if isinstance(result, dict):
                if result.get("ok") is False:
                    self.failed_tool_count += 1
                if result.get("requires_approval"):
                    self.approval_count += 1
        # 捕获最终结果摘要
        if "result_summary" in payload:
            self._last_final_answer = str(payload["result_summary"])
        elif "final_answer" in payload and not self._last_final_answer:
            self._last_final_answer = str(payload["final_answer"])
        # 更新检查点路径
        if payload.get("type") == "checkpoint_saved":
            self.latest_checkpoint = str(payload.get("path", ""))
        # 更新跟踪路径
        if payload.get("type") == "trace_summary":
            self.latest_trace = str(payload.get("trace_dir", ""))
        # 更新会话信息
        if payload.get("type") == "session_started":
            self.session_id = str(payload.get("session_id", ""))
            self.session_turn = int(payload.get("turn_index", 0) or 0)
            self.latest_workspace = str(payload.get("workspace", self.latest_workspace))
        if payload.get("type") == "session_turn_started":
            self.session_turn = int(payload.get("turn", self.session_turn) or self.session_turn)
        if payload.get("type") == "session_turn_saved":
            self.session_turn = int(payload.get("turn", self.session_turn) or self.session_turn)
            self.last_route = str(payload.get("route", self.last_route))

    def _write_welcome(self) -> None:
        """显示欢迎信息。

        在事件流中添加欢迎卡片，提示用户如何使用。
        """
        self._mount_event_card(
            "NekoClaw",
            "Ask for a quick answer or coding work. Use /new to open a fresh workspace.",
            category="info",
            collapsed=True,
            detail="Persistent TUI sessions keep one workspace across turns. Workflow turns still use approval, checkpoint, trace, and layered memory.",
        )

    def _write_run_start(self, task: str, resume: Path | None) -> None:
        """显示任务开始信息。

        Args:
            task: 任务描述
            resume: 恢复路径
        """
        mode = f"resume: {resume}" if resume is not None else f"workspace: {self.session_workspace}"
        self._mount_event_card(
            f"You · turn {self.run_count}",
            shorten(task, 500),
            category="user",
            collapsed=False,
            detail=mode,
        )

    def _write_summary(self, summary: EventSummary) -> None:
        """显示事件摘要。

        Args:
            summary: 事件摘要对象
        """
        self._mount_event_card(
            summary.title,
            self._compact_body(summary),
            category=self._event_category(summary),
            collapsed=self._should_collapse(summary),
            detail=summary.body,
        )

    def _refresh_sidebar(self) -> None:
        """刷新侧边栏显示。

        更新侧边栏的状态信息，包括运行状态、会话信息、工具统计等。
        """
        status = "running" if self.running else "ready"
        workspace = shorten(self.latest_workspace or str(self.session_workspace), 80)
        checkpoint = shorten(self.latest_checkpoint or "(waiting)", 80)
        trace = shorten(self.latest_trace or "(waiting)", 80)
        tools = f"{self.tool_count} total / {self.failed_tool_count} failed"
        approvals = str(self.approval_count)
        todos = self._todo_sidebar_text()
        # 构建侧边栏文本
        self.sidebar_text = "\n".join(
            [
                f"status {status}",
                f"turns {self.run_count}",
                f"session {self.session_id}",
                f"route {self.last_route or '(none)'}",
                f"workspace {workspace}",
                f"checkpoint {checkpoint}",
                f"trace {trace}",
                f"tools {tools}",
                f"approvals {approvals}",
                f"todos {todos}",
            ]
        )
        # 创建状态表格
        table = Table.grid(padding=(0, 1))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        table.add_row("status", status)
        if self.running and self._phase_buffer:
            phase = self._infer_phase()
            table.add_row("phase", f"{phase} ({len(self._phase_buffer)} events)")
        table.add_row("turns", str(self.run_count))
        table.add_row("session", shorten(self.session_id or "(starting)", 24))
        table.add_row("route", self.last_route or "(none)")
        table.add_row("workspace", workspace)
        table.add_row("checkpoint", checkpoint)
        table.add_row("trace", trace)
        table.add_row("tools", tools)
        table.add_row("approvals", approvals)
        table.add_row("todos", todos)
        self.query_one("#side-state", Static).update(table)

    def _todo_sidebar_text(self) -> str:
        """生成待办事项侧边栏文本。

        Returns:
            str: 格式化的待办事项统计文本
        """
        if not self.todos:
            return "(none yet)"
        # 统计各状态数量
        counts: dict[str, int] = {}
        for todo in self.todos:
            status = str(todo.get("status", "pending"))
            counts[status] = counts.get(status, 0) + 1
        # 查找当前进行中的任务
        current = next((todo for todo in self.todos if todo.get("status") == "in_progress"), None)
        count_text = ", ".join(f"{key}:{value}" for key, value in sorted(counts.items()))
        if current:
            return f"{count_text}\n{shorten(current.get('content', current.get('description', '')), 120)}"
        return count_text

    def _infer_phase(self) -> str:
        """从缓冲区最后一个事件推断当前执行阶段。

        Returns:
            str: 当前阶段名称
        """
        if not self._phase_buffer:
            return "init"
        last = self._phase_buffer[-1]
        title = last.title
        if " · " in title:
            return title.split(" · ")[0]
        return last.category

    def _ensure_live_card(self) -> None:
        """确保实时占位卡片存在。首次调用时创建并挂载。"""
        if self._live_card is not None:
            return
        events = self.query_one("#events", VerticalScroll)
        self._live_body = Static(Text("working...", style="#9aa4a6"), classes="event-summary")
        self._live_card = Vertical(
            Static(Text("● Neko Working...", style="bold #f4bf75")),
            self._live_body,
            classes="event-card event-running",
        )
        self._live_card.styles.height = "auto"
        events.mount(self._live_card)
        events.scroll_end(animate=False)

    def _update_live_card(self, text: str) -> None:
        """更新实时占位卡片内容。

        Args:
            text: 显示的最新状态文本
        """
        if self._live_body is not None:
            self._live_body.update(Text(text, style="#9aa4a6"))
        self.query_one("#events", VerticalScroll).scroll_end(animate=False)

    def _remove_live_card(self) -> None:
        """移除实时占位卡片。"""
        if self._live_card is not None:
            self._live_card.remove()
            self._live_card = None
            self._live_body = None

    # 需要单独展示的事件分类（不进阶段缓冲）
    _FLUSH_CATEGORIES: set[str] = {"final", "verifier", "chat", "user"}

    def _flush_phase(self) -> None:
        """将当前阶段缓冲刷写为 2 级嵌套卡片组。

        结构：
          ▶ Neko Working... · N events          ← 外层折叠
            ▶ Planner · M events                ← 按 node 前缀分组
              ▶ planner · SkillLoadTool         ← 事件卡片
              ▶ planner · TodoWriteTool
            ▶ SearchAgent · K events
              ▶ searchAgent · WebSearchTool
        """
        if not self._phase_buffer:
            return
        self._remove_live_card()
        buf = self._phase_buffer
        self._phase_buffer = []
        events = self.query_one("#events", VerticalScroll)
        # 按 node 前缀分组（"planner · bash" → "planner"）
        groups: dict[str, list[EventSummary]] = {}
        for s in buf:
            key = s.title.split(" · ")[0] if " · " in s.title else "_general"
            groups.setdefault(key, []).append(s)
        # 构建各 node 子组卡片
        sub_cards: list[Collapsible] = []
        for group_name, group_items in groups.items():
            event_cards: list[Collapsible] = []
            for s in group_items:
                cat = self._event_category(s)
                inner_title = f"{self._category_marker(cat)} {s.title}"
                inner_compact = self._compact_body(s)
                inner_detail = s.body or ""
                if len(inner_detail) > 1600:
                    inner_detail = inner_detail[:1597] + "..."
                event_cards.append(
                    Collapsible(
                        Static(Text(inner_compact or " ", style=self._category_style(cat)), classes="event-summary"),
                        Static(self._detail_renderable(inner_detail), classes="detail"),
                        title=inner_title,
                        collapsed=True,
                        classes="event-card-inner",
                    )
                )
            sub_cards.append(
                Collapsible(
                    Static(Text(f"{len(group_items)} events", style="#9aa4a6"), classes="event-summary"),
                    *event_cards,
                    title=f"{self._category_marker('running')} {group_name} · {len(group_items)} events",
                    collapsed=True,
                    classes="event-card-sub",
                )
            )
        # 外层阶段组卡片（所有子组件通过构造函数传入）
        total = len(buf)
        outer = Collapsible(
            Static(Text(f"{len(sub_cards)} groups, {total} events", style="#9aa4a6"), classes="event-summary"),
            *sub_cards,
            title=f"{self._category_marker('running')} Neko Working... · {total} events",
            collapsed=True,
            classes=f"event-card {self._category_class('running')}",
        )
        events.mount(outer)
        events.scroll_end(animate=False)

    def _mount_event_card(
        self,
        title: str,
        body: str,
        *,
        category: str = "info",
        collapsed: bool = True,
        detail: str | None = None,
    ) -> None:
        """在事件流中添加事件卡片。

        根据 category 和 collapsed 参数创建不同样式的事件卡片。
        折叠模式下使用 Collapsible 组件，展开模式下使用 Vertical 组件。

        Args:
            title: 卡片标题
            body: 卡片主体内容
            category: 事件分类，影响样式和标记符号
            collapsed: 是否折叠显示，默认折叠
            detail: 详细信息，折叠时显示在展开区域
        """
        events = self.query_one("#events", VerticalScroll)
        title_text = f"{self._category_marker(category)} {title}"
        summary = Static(Text(body or " ", style=self._category_style(category)), classes="event-summary")
        detail_text = detail if detail is not None else body
        if collapsed:
            # 折叠模式：使用 Collapsible 组件
            card = Collapsible(
                summary,
                Static(self._detail_renderable(detail_text), classes="detail"),
                title=title_text,
                collapsed=True,
                classes=f"event-card {self._category_class(category)}",
            )
        else:
            # 展开模式：使用 Vertical 组件
            card = Vertical(
                Static(Text(title_text, style=f"bold {self._category_style(category)}")),
                summary,
                classes=f"event-card {self._category_class(category)}",
            )
            card.styles.height = "auto"
        events.mount(card)
        events.scroll_end(animate=False)

    def _compact_body(self, summary: EventSummary) -> str:
        """根据事件分类生成紧凑的摘要文本。

        不同分类的事件使用不同的格式化策略，提取最关键的信息。

        Args:
            summary: 事件摘要对象

        Returns:
            str: 紧凑格式的摘要文本
        """
        title = summary.title
        body = summary.body or ""
        # 会话事件：显示路由、轮次或工作空间
        if summary.category == "session":
            return self._first_matching_line(body, ("route:", "turn:", "workspace:", "session:")) or shorten(body, 140)
        # 意图事件：显示路由和原因
        if summary.category == "intent":
            route = self._line_value(body, "route")
            reason = self._line_value(body, "reason")
            return f"route {route or 'workflow'}" + (f" · {shorten(reason, 90)}" if reason else "")
        # 聊天事件：显示响应内容
        if summary.category == "chat":
            return shorten(body.split("\nmode:")[0], 2400)
        # 计划事件：显示摘要和待办数量
        if summary.category == "plan":
            todos = self._line_value(body, "todos")
            first = body.splitlines()[0] if body.splitlines() else title
            return shorten(first + (f" · todos {todos}" if todos else ""), 180)
        # 工具调用事件：显示参数
        if summary.category == "tool_call":
            return shorten(body, 160)
        # 工具结果事件：显示状态和路径
        if summary.category == "tool_result":
            ok = self._line_value(body, "ok")
            path = self._line_value(body, "path") or self._line_value(body, "stdout_path")
            pieces = [f"ok={ok}" if ok else "tool result"]
            if path:
                pieces.append(path)
            return shorten(" · ".join(pieces), 180)
        # 移交事件
        if summary.category == "handoff":
            return shorten(body, 180)
        # 内存事件
        if summary.category == "memory":
            return "memory snapshot updated"
        # 上下文事件：显示 token 信息
        if summary.category == "context":
            return self._first_matching_line(body, ("tokens:", "compress:", "next:")) or shorten(body, 160)
        # 检查点事件：显示状态
        if summary.category == "checkpoint":
            status = self._line_value(body, "status") or self._line_value(body, "mode")
            return f"checkpoint {status}" if status else "checkpoint updated"
        # 跟踪事件：显示状态和工具统计
        if summary.category == "trace":
            status = self._line_value(body, "status")
            tools = self._line_value(body, "tools")
            return " · ".join(part for part in [f"status {status}" if status else "", f"tools {tools}" if tools else ""] if part)
        # 最终事件：LLM 总结，限制最大长度防止布局溢出
        if summary.category == "final":
            return shorten(body, 3000)
        # 验证器事件：显示首行内容
        if summary.category == "verifier":
            return shorten(body.splitlines()[0] if body.splitlines() else body, 180)
        return shorten(body, 180)

    def _should_collapse(self, summary: EventSummary) -> bool:
        """判断事件卡片是否应该折叠。

        聊天、最终结果和验证器事件默认展开显示。

        Args:
            summary: 事件摘要对象

        Returns:
            bool: 是否应该折叠
        """
        return summary.category not in {"chat", "final", "verifier"}

    def _event_category(self, summary: EventSummary) -> str:
        """将事件分类映射为 UI 展示分类。

        Args:
            summary: 事件摘要对象

        Returns:
            str: UI 展示分类（success/error/running/info）
        """
        if summary.category in {"final", "trace"}:
            return "success"
        if summary.category in {"verifier", "tool_result"} and "FAIL" in summary.body:
            return "error"
        if summary.category in {"plan", "tool_call", "handoff", "context", "checkpoint"}:
            return "running"
        return "info"

    def _should_hide_event(self, event: dict[str, Any]) -> bool:
        """判断事件是否应该隐藏，不显示在事件流中。

        隐藏的事件包括：工作空间事件、某些图节点事件（intent_router、chat_responder）、
        某些自定义事件（session_started、session_turn_started、memory_snapshot）。

        Args:
            event: 事件字典

        Returns:
            bool: 是否应该隐藏
        """
        if event.get("type") == "workspace":
            return True
        payload = event.get("event")
        if event.get("type") == "graph_event" and isinstance(payload, dict):
            hidden_nodes = {"intent_router", "chat_responder", "context_monitor", "context_compressor"}
            return all(node in hidden_nodes for node in payload)
        if event.get("type") == "custom_event" and isinstance(payload, dict):
            return payload.get("type") in {"session_started", "session_turn_started", "memory_snapshot"}
        return False

    def _detail_renderable(self, detail: str) -> Any:
        """将详细信息转换为 Rich 可渲染对象。

        尝试将文本解析为 JSON，成功则使用 Pretty 格式化，否则使用 Text。

        Args:
            detail: 详细信息文本

        Returns:
            Rich 可渲染对象（Text 或 Pretty）
        """
        text = detail or "(no details)"
        if len(text) > 1600:
            text = text[:1597] + "..."
        try:
            parsed = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return Text(text)
        return Pretty(parsed, max_depth=4)

    def _category_marker(self, category: str) -> str:
        """获取事件分类的标记符号。

        Args:
            category: 事件分类

        Returns:
            str: 标记符号
        """
        return {
            "running": "•",
            "success": "✓",
            "error": "!",
            "info": "·",
            "user": ">",
        }.get(category, "·")

    def _category_style(self, category: str) -> str:
        """获取事件分类的 Rich 样式颜色。

        Args:
            category: 事件分类

        Returns:
            str: Rich 颜色字符串
        """
        return {
            "running": "#f4bf75",
            "success": "#7fd68a",
            "error": "#ef6f6c",
            "info": "#7fd6c2",
            "user": "#f3ede3",
        }.get(category, "#d7d1c9")

    def _category_class(self, category: str) -> str:
        """获取事件分类对应的 CSS 类名。

        Args:
            category: 事件分类

        Returns:
            str: CSS 类名
        """
        return {
            "running": "event-running",
            "success": "event-success",
            "error": "event-error",
            "info": "event-info",
            "user": "event-user",
        }.get(category, "event-info")

    def _line_value(self, body: str, key: str) -> str:
        """从文本中提取指定键的值。

        在多行文本中查找以 `key:` 开头的行，返回冒号后的值。

        Args:
            body: 多行文本
            key: 要查找的键名

        Returns:
            str: 键对应的值，未找到则返回空字符串
        """
        prefix = f"{key}:"
        for line in body.splitlines():
            if line.strip().startswith(prefix):
                return line.split(":", 1)[1].strip()
        return ""

    def _first_matching_line(self, body: str, prefixes: tuple[str, ...]) -> str:
        """查找第一个匹配指定前缀的行。

        Args:
            body: 多行文本
            prefixes: 前缀元组

        Returns:
            str: 第一个匹配的行，未找到则返回空字符串
        """
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith(prefixes):
                return stripped
        return ""

    def start_new_session(self) -> None:
        """开始新的会话。

        重置所有运行状态，创建新的工作空间，并显示新会话信息卡片。
        如果当前有任务正在运行，显示警告并拒绝创建新会话。
        """
        if self.running:
            self.notify("NekoClaw is already running a task.", severity="warning")
            return
        # 创建新的工作空间
        self.workspace = default_workspace()
        self.session_workspace = self.workspace
        self.resume = None
        self.latest_workspace = str(self.session_workspace)
        # 重置所有统计信息
        self.latest_checkpoint = ""
        self.latest_trace = ""
        self.session_id = ""
        self.session_turn = 0
        self.last_route = ""
        self.todos = []
        self.failed_tool_count = 0
        self.tool_count = 0
        self.approval_count = 0
        self._last_final_answer = ""
        self._refresh_sidebar()
        self._mount_event_card(
            "New Session",
            str(self.session_workspace),
            category="info",
            collapsed=False,
        )
