"""TUI 审批对话框模块。

本模块实现了 NekoClaw 系统的文本用户界面中的审批对话框功能，
用于在 TUI 模式下对高风险命令进行人工审批。

主要功能：
1. 提供模态审批对话框，阻塞任务执行直到用户做出决策
2. 支持键盘快捷键（y/Enter 批准，n/Esc 拒绝）和按钮点击
3. 使用线程同步原语（Event）实现跨线程的审批等待

设计特点：
- 基于 Textual 的 ModalScreen 实现模态对话框
- 使用 ApprovalGate 数据类管理审批状态和线程同步
- 支持 Rich Text 美化显示命令内容
"""

from __future__ import annotations

from dataclasses import dataclass
from threading import Event

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from nekoclaw.core.approval import ApprovalDecision, ApprovalRequest


@dataclass
class ApprovalGate:
    """审批门控类，管理审批请求的状态和线程同步。

    使用 threading.Event 实现跨线程的审批等待机制。
    工作线程调用 wait() 阻塞等待，UI 线程调用 resolve() 通知决策结果。

    Attributes:
        request: 审批请求对象，包含命令内容和风险说明
        decision: 审批决策结果，在 resolve() 后设置
    """
    request: ApprovalRequest
    decision: ApprovalDecision | None = None

    def __post_init__(self) -> None:
        """初始化线程同步事件。"""
        self._ready = Event()

    def resolve(self, approved: bool) -> None:
        """设置审批决策并通知等待线程。

        Args:
            approved: 是否批准该命令
        """
        reason = "" if approved else "Rejected by human operator."
        self.decision = ApprovalDecision(approved=approved, reason=reason)
        self._ready.set()

    def wait(self) -> ApprovalDecision:
        """阻塞等待审批决策结果。

        Returns:
            ApprovalDecision: 审批决策对象，包含是否批准和原因
        """
        self._ready.wait()
        return self.decision or ApprovalDecision(approved=False, reason="Approval dialog closed.")


class ApprovalModal(ModalScreen[bool]):
    """审批模态对话框，用于在 TUI 中请求人工审批。

    继承 Textual 的 ModalScreen，提供阻塞式的审批界面。
    支持键盘快捷键和按钮点击两种交互方式。

    键绑定：
    - y / Enter: 批准命令
    - n / Escape: 拒绝命令

    Attributes:
        request: 审批请求对象
        workspace: 当前工作空间路径
    """

    BINDINGS = [
        ("y", "approve", "Approve"),
        ("enter", "approve", "Approve"),
        ("n", "deny", "Deny"),
        ("escape", "deny", "Deny"),
    ]

    DEFAULT_CSS = """
    ApprovalModal {
        align: center middle;
    }

    ApprovalModal #approval-dialog {
        width: 74;
        max-width: 90%;
        height: auto;
        border: round $warning;
        background: $surface;
        padding: 1 2;
    }

    ApprovalModal #approval-title {
        text-style: bold;
        color: $warning;
        margin-bottom: 1;
    }

    ApprovalModal #approval-command {
        border: tall $panel;
        padding: 1;
        margin: 1 0;
        max-height: 10;
    }

    ApprovalModal #approval-buttons {
        height: auto;
        margin-top: 1;
    }
    """

    def __init__(self, request: ApprovalRequest, workspace: str) -> None:
        """初始化审批对话框。

        Args:
            request: 审批请求对象，包含工具名称、命令内容和风险说明
            workspace: 当前工作空间路径，显示在对话框中
        """
        super().__init__()
        self.request = request
        self.workspace = workspace

    def compose(self) -> ComposeResult:
        """构建审批对话框的 UI 布局。

        包含标题、风险说明、工作空间、命令内容、操作提示和按钮。

        Returns:
            ComposeResult: UI 组件树
        """
        with Container(id="approval-dialog"):
            yield Static(f"Human Approval · {self.request.tool_name}", id="approval-title")
            yield Static(f"Risk: {self.request.risk_reason}")
            yield Static(f"Workspace: {self.workspace}")
            yield Static(Text(self.request.command, overflow="fold"), id="approval-command")
            yield Static("Approve this command?  y/Enter = approve · n/Esc = deny")
            with Horizontal(id="approval-buttons"):
                yield Button("Approve", variant="success", id="approve")
                yield Button("Deny", variant="error", id="deny")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """处理按钮点击事件。

        Args:
            event: 按钮点击事件
        """
        self.dismiss(event.button.id == "approve")

    def on_key(self, event: events.Key) -> None:
        """处理键盘按键事件。

        Args:
            event: 键盘事件
        """
        if event.key in {"y", "enter"}:
            self.dismiss(True)
        elif event.key in {"n", "escape"}:
            self.dismiss(False)

    def action_approve(self) -> None:
        """执行批准操作。"""
        self.dismiss(True)

    def action_deny(self) -> None:
        """执行拒绝操作。"""
        self.dismiss(False)
