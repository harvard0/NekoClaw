"""NekoClaw CLI 主应用模块。

本模块实现了 NekoClaw 系统的命令行接口（CLI），提供两种主要运行模式：
1. 交互式命令行模式：通过 `nekoclaw "task"` 直接执行任务
2. 文本用户界面（TUI）模式：通过 `nekoclaw tui` 启动持久化终端会话

设计特点：
- 基于 Typer 框架构建，支持子命令和任务参数的灵活解析
- 支持多种配置选项，包括工作空间、最大尝试次数、审批模式等
- 集成人机审批机制，对高风险操作进行安全控制
- 支持从检查点恢复执行，实现任务的断点续传
- 提供丰富的事件流输出，支持实时监控执行状态
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich import box
from rich.panel import Panel
from typer.core import TyperGroup

from nekoclaw.cli.formatter import print_event, safe_echo, safe_secho
from nekoclaw.core.approval import ApprovalDecision, ApprovalRequest
from nekoclaw.core.agent import stream_agent_events


class NekoClawGroup(TyperGroup):
    """自定义 Typer 命令组，支持任务参数与子命令共存。

    该类扩展了 TyperGroup 的参数解析逻辑，允许用户直接传递任务字符串
    作为位置参数，同时保持对子命令（如 tui）的支持。

    设计考量：
    - 当参数以 `-` 开头时视为选项，保持原有解析逻辑
    - 当参数匹配已知子命令或 `--help` 时，按标准子命令处理
    - 其他情况将剩余参数拼接为任务字符串，存储到 context.obj 中
    """

    def parse_args(self, ctx, args):  # type: ignore[no-untyped-def]
        """解析命令行参数，分离任务参数和子命令参数。

        Args:
            ctx: Typer 上下文对象
            args: 命令行参数列表

        Returns:
            解析后的参数，传递给父类处理
        """
        commands = set(self.commands)
        remaining: list[str] = []
        task_parts: list[str] = []
        index = 0
        while index < len(args):
            arg = args[index]
            # 如果是已知子命令或 --help，按标准方式处理
            if arg in commands or arg == "--help":
                remaining.extend(args[index:])
                break
            # 如果是选项参数，保持原有解析逻辑
            if arg.startswith("-"):
                remaining.append(arg)
                # 处理选项的值（非 -k=v 形式）
                if "=" not in arg and index + 1 < len(args) and not args[index + 1].startswith("-"):
                    remaining.append(args[index + 1])
                    index += 2
                    continue
                index += 1
                continue
            # 其他情况，将剩余参数作为任务字符串
            task_parts.extend(args[index:])
            break
        # 如果有任务参数，存储到上下文中
        if task_parts:
            ctx.obj = dict(ctx.obj or {})
            ctx.obj["task_arg"] = " ".join(task_parts)
        return super().parse_args(ctx, remaining)


# 创建 CLI 应用实例，使用自定义命令组
app = typer.Typer(
    cls=NekoClawGroup,
    help='nekoclaw: a teaching-first mini CodeAgent. Use `nekoclaw "task"` for Rich output or `nekoclaw tui` for Textual TUI.',
)


def configure_console() -> None:
    """配置控制台输出编码为 UTF-8。

    对 stdout 和 stderr 进行编码配置，确保中文字符能够正常显示。
    使用 errors='replace' 策略，当遇到无法编码的字符时替换而非报错。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    workspace: Annotated[
        Path | None,
        typer.Option("--workspace", "-w", help="Workspace for generated files. Defaults to a fresh .nekoclaw/workspaces/workspace-* directory."),
    ] = None,
    max_attempts: Annotated[
        int,
        typer.Option("--max-attempts", help="Maximum verifier attempts before finalizing."),
    ] = 3,
    approval_mode: Annotated[
        Literal["inline", "auto", "deny"],
        typer.Option("--approval-mode", help="Human approval mode for high-risk BashTool commands: inline, auto, or deny."),
    ] = "inline",
    checkpoint_mode: Annotated[
        Literal["light", "strict", "off"],
        typer.Option("--checkpoint-mode", help="Checkpoint mode: light, strict, or off."),
    ] = "light",
    trace_mode: Annotated[
        Literal["on", "off"],
        typer.Option("--trace-mode", help="Trace logging mode: on or off."),
    ] = "on",
    resume: Annotated[
        Path | None,
        typer.Option("--resume", help="Resume from an existing NekoClaw workspace."),
    ] = None,
) -> None:
    """NekoClaw CLI 主入口函数。

    当没有指定子命令时自动调用，执行交互式命令行任务。
    支持从上下文中获取任务参数，或从检查点恢复执行。

    Args:
        ctx: Typer 上下文，包含命令组解析的任务参数
        workspace: 工作空间路径，用于存储生成的文件，默认自动创建
        max_attempts: verifier 的最大尝试次数，默认为 3
        approval_mode: 人机审批模式，可选 inline/auto/deny
        checkpoint_mode: 检查点模式，可选 light/strict/off
        trace_mode: 跟踪日志模式，可选 on/off
        resume: 从现有工作空间恢复执行的路径

    Note:
        - 如果没有任务参数且没有 resume 路径，将显示帮助信息
        - 审批模式为 inline 时，会启动交互式审批处理器
        - 事件流通过 print_event 实时输出到控制台
    """
    # 如果调用了子命令，直接返回
    if ctx.invoked_subcommand is not None:
        return
    configure_console()
    task = None
    # 从上下文中获取任务参数
    if isinstance(ctx.obj, dict):
        task = ctx.obj.get("task_arg")
    # 如果没有任务且没有恢复路径，显示帮助信息
    if not task and resume is None:
        safe_echo(ctx.get_help())
        raise typer.Exit()

    safe_secho("nekoclaw stage 5: MultiAgent + context/harness engineering", fg=typer.colors.MAGENTA)
    # 根据审批模式选择处理器
    approval_handler = _inline_approval_handler if approval_mode == "inline" else None
    # 流式执行任务并输出事件
    for event in stream_agent_events(
        task,
        workspace=workspace,
        max_attempts=max_attempts,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        checkpoint_mode=checkpoint_mode,
        resume_workspace=resume,
        trace_mode=trace_mode,
    ):
        print_event(event)


@app.command("tui")
def tui(
    task: Annotated[str | None, typer.Argument(help="Optional initial task for the Textual TUI.")] = None,
    workspace: Annotated[
        Path | None,
        typer.Option("--workspace", "-w", help="Workspace for the persistent TUI coding session."),
    ] = None,
    max_attempts: Annotated[
        int,
        typer.Option("--max-attempts", help="Maximum verifier attempts before finalizing."),
    ] = 3,
    approval_mode: Annotated[
        Literal["inline", "auto", "deny"],
        typer.Option("--approval-mode", help="Human approval mode for high-risk BashTool commands: inline, auto, or deny."),
    ] = "inline",
    checkpoint_mode: Annotated[
        Literal["light", "strict", "off"],
        typer.Option("--checkpoint-mode", help="Checkpoint mode: light, strict, or off."),
    ] = "light",
    trace_mode: Annotated[
        Literal["on", "off"],
        typer.Option("--trace-mode", help="Trace logging mode: on or off."),
    ] = "on",
    resume: Annotated[
        Path | None,
        typer.Option("--resume", help="Resume from an existing NekoClaw workspace."),
    ] = None,
) -> None:
    """启动文本用户界面（TUI）模式。

    打开基于 Textual 框架的终端界面，提供持久化的编码会话体验。
    TUI 模式支持多轮对话、实时事件流显示和交互式审批。

    Args:
        task: 可选的初始任务，启动后自动开始执行
        workspace: 工作空间路径，用于持久化会话数据
        max_attempts: verifier 的最大尝试次数
        approval_mode: 人机审批模式
        checkpoint_mode: 检查点模式
        trace_mode: 跟踪日志模式
        resume: 从现有工作空间恢复执行的路径

    Note:
        - TUI 模式会保持工作空间跨轮次使用
        - 使用 /new 命令可以创建新的工作空间
        - 支持 Ctrl+C 取消当前任务，Ctrl+Q 退出应用
    """
    configure_console()
    # 延迟导入 TUI 应用，避免在非 TUI 模式下加载相关依赖
    from nekoclaw.cli.tui import NekoClawTuiApp

    NekoClawTuiApp(
        initial_task=task,
        workspace=workspace,
        max_attempts=max_attempts,
        approval_mode=approval_mode,
        checkpoint_mode=checkpoint_mode,
        trace_mode=trace_mode,
        resume=resume,
    ).run()


def _inline_approval_handler(request: ApprovalRequest) -> ApprovalDecision:
    """交互式审批处理器，在命令行中显示审批请求并等待用户输入。

    当审批模式设置为 inline 时，对高风险命令使用此处理器。
    会在控制台中显示命令内容和风险说明，等待用户确认或拒绝。

    Args:
        request: 审批请求对象，包含命令内容、工具名称和风险说明

    Returns:
        ApprovalDecision: 审批决策对象，包含是否批准和拒绝原因

    Note:
        - 使用 Rich Panel 美化显示审批信息
        - 默认选项为拒绝（N），需要显式输入 y/yes 才会批准
    """
    from nekoclaw.cli.formatter import console

    # 使用 Rich Panel 显示审批请求信息
    console.print(
        Panel(
            f"Command:\n{request.command}\n\nRisk:\n{request.risk_reason}",
            title=f"Human Approval · {request.tool_name}",
            border_style="yellow",
            box=box.ROUNDED,
        )
    )
    # 等待用户输入，默认为拒绝
    answer = typer.prompt("Approve? [y/N]", default="n", show_default=False).strip().lower()
    console.print()
    approved = answer in {"y", "yes"}
    return ApprovalDecision(approved=approved, reason="" if approved else "Rejected by human operator.")
