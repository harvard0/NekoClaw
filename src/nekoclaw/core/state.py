from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from nekoclaw.core.approval import (
    ApprovalDecision,
    ApprovalRequest,
    normalize_approval_mode,
)
from nekoclaw.core.checkpoint import normalize_checkpoint_mode
from nekoclaw.core.trace import normalize_trace_mode

from nekoclaw.mcp.client import MCPManager
from nekoclaw.skills import SkillRegistry


@dataclass(frozen=True)
class FileSnapshot:
    """
    文件快照，记录某次读取时文件的元信息。
    用于追踪已读文件的状态变化（通过比较 mtime 判断是否被修改）。
    """

    path: Path
    mtime_ns: int  # 文件修改时间戳（纳秒级）
    complete: bool  # 是否读取了完整文件（False 表示仅读取了部分内容）


@dataclass
class RuntimeState:
    """运行时状态容器，管理整个 Agent 会话的配置与上下文。"""

    workspace: Path  # 工作区路径
    read_files: dict[Path, FileSnapshot] = field(
        default_factory=dict
    )  # 已读文件快照（用于写前检查）
    approval_mode: str = "inline"  # 审批策略（inline | auto | deny）
    approval_handler: Callable[[ApprovalRequest], ApprovalDecision | bool] | None = (
        None  # 审批处理函数
    )
    bash_default_timeout_seconds: int = 120  # Bash 默认超时时间
    bash_max_timeout_seconds: int = 600  # Bash 最大超时时间
    bash_max_output_chars: int = 6000  # Bash 最大输出字符数
    bash_env_file: Path | None = None  # Bash 环境变量文件路径（用于自定义环境）
    checkpoint_mode: str = "light"  # 检查点模式（light | strict | off）
    resume_from: Path | None = None  # 恢复源路径
    trace_mode: str = "on"  # 追踪模式（on | off）
    trace_id: str | None = None  # 追踪 ID（用于关联不同会话的追踪数据）
    skill_registry: SkillRegistry | None = None  # SkillRegistry 实例
    mcp_manager: MCPManager | None = None  # MCP 客户端管理器

    def __post_init__(self) -> None:
        """初始化后对枚举类字段进行规范化，确保值合法。"""
        self.approval_mode = normalize_approval_mode(self.approval_mode)
        self.checkpoint_mode = normalize_checkpoint_mode(self.checkpoint_mode)
        self.trace_mode = normalize_trace_mode(self.trace_mode)

    def record_read(self, path: Path, *, complete: bool) -> None:
        """
        记录一次文件读取操作。
        获取文件当前的修改时间戳并存储快照，以便后续判断文件是否被外部修改。
        """
        stat = path.stat()  # 获取文件此刻的所有元数据
        resolved = path.resolve()  # 解析为绝对路径
        self.read_files[resolved] = FileSnapshot(
            path=resolved,
            mtime_ns=stat.st_mtime_ns,
            complete=complete,
        )

    def snapshot_for(self, path: Path) -> FileSnapshot | None:
        """查询指定路径的文件快照，若未读取过则返回 None。"""
        return self.read_files.get(path.resolve())

    def assert_workspace_path(self, path: Path) -> Path:
        """
        校验路径是否位于工作区内部，防止路径逃逸。
        若路径不在工作区范围内则抛出 ValueError，否则返回解析后的绝对路径。
        """
        resolved = path.resolve()
        workspace = self.workspace.resolve()
        if resolved != workspace and workspace not in resolved.parents:
            raise ValueError(f"path must stay inside workspace: {workspace}")
        return resolved
