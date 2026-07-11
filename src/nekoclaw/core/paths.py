from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4


def find_project_root(start: Path | None = None) -> Path:
    """Find the nearest project root marker from ``start`` upward.

    Walks upward from ``start`` (defaulting to the current working directory)
    looking for ``pyproject.toml`` or ``.git`` as project-root markers.
    Falls back to the resolved start directory when no marker is found.
    """
    current = (start or Path.cwd()).resolve()
    if current.is_file():
        current = current.parent

    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").exists() or (candidate / ".git").exists():
            return candidate
    return current


def default_workspace(root: Path | None = None) -> Path:
    """返回默认的会话工作空间路径。"""
    return new_task_workspace(root)


def default_workspace_root(root: Path | None = None) -> Path:
    """返回默认的工作空间根目录。"""
    return (root or find_project_root()) / ".nekoclaw" / "workspaces"


def new_task_workspace(root: Path | None = None) -> Path:
    """创建新的任务工作空间路径。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = uuid4().hex[:6]    # 将 UUID 转换为不含连字符的32位十六进制字符串，取前6位作为后缀
    return default_workspace_root(root) / f"workspace-{stamp}-{suffix}"
