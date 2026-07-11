"""NekoClaw 笔记本工具模块。

本模块实现了 NekoClaw 系统中的持久化笔记本功能，提供在工作区内记录和管理笔记的能力。

主要功能：
1. 笔记读取：读取工作区中的 NOTEPAD.md 文件内容，支持文件不存在的情况
2. 笔记追加：向笔记本中添加新的笔记条目，自动添加时间戳和标题
3. Markdown 格式：使用 Markdown 格式存储笔记，便于阅读和编辑
4. 自动初始化：如果笔记本文件不存在，首次写入时会自动创建并添加默认标题

设计特点：
- 笔记存储在工作区根目录的 NOTEPAD.md 文件中
- 每个笔记条目包含二级标题、时间戳和正文内容
- 使用 read_text_lossy 进行容错文件读取，支持多种编码格式
- 通过 state.record_read 记录文件访问状态，支持检查点机制
- 笔记内容追加到文件末尾，保留历史记录
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from nekoclaw.core.state import RuntimeState
from nekoclaw.tools.file_tools import read_text_lossy

NOTEPAD_FILE = "NOTEPAD.md"
"""笔记本文件名。

笔记本文件存储在工作区根目录下，使用 Markdown 格式。
文件名固定为 NOTEPAD.md，便于用户直接查看和编辑。
"""


def read_notepad(state: RuntimeState) -> dict[str, Any]:
    """读取笔记本内容。

    从工作区中读取 NOTEPAD.md 文件的完整内容。如果文件不存在，
    返回空内容但标记为成功，便于调用方处理首次使用的情况。

    Args:
        state (RuntimeState): 运行时状态对象，提供工作区路径和上下文信息

    Returns:
        dict[str, Any]: 操作结果字典，包含以下字段：
            - ok (bool): 操作是否成功（始终为 True）
            - path (str): 笔记本文件名（固定为 "NOTEPAD.md"）
            - content (str): 笔记本文件内容，如果文件不存在则为空字符串
            - exists (bool): 笔记本文件是否存在

    Note:
        - 使用 assert_workspace_path 确保路径在工作区安全范围内
        - 使用 read_text_lossy 进行容错读取，支持多种编码
        - 通过 state.record_read 记录文件访问，支持检查点机制
        - 即使文件不存在也返回 ok: True，便于上层逻辑处理
    """
    # 构建并验证笔记本文件路径
    path = state.assert_workspace_path(state.workspace / NOTEPAD_FILE)
    # 检查文件是否存在
    if not path.exists():
        return {"ok": True, "path": NOTEPAD_FILE, "content": "", "exists": False}
    # 读取文件内容（容错模式）
    content = read_text_lossy(path)
    # 记录文件访问状态
    state.record_read(path, complete=True)
    return {"ok": True, "path": NOTEPAD_FILE, "content": content, "exists": True}


def append_notepad(state: RuntimeState, heading: str, content: str) -> dict[str, Any]:
    """向笔记本追加新的笔记条目。

    在 NOTEPAD.md 文件末尾追加一个新的笔记条目，包含标题、时间戳和正文内容。
    如果文件不存在，会自动创建并添加默认的文档标题。

    Args:
        state (RuntimeState): 运行时状态对象，提供工作区路径和上下文信息
        heading (str): 笔记标题，如果为空则使用默认标题 "Note"
        content (str): 笔记正文内容，不能为空

    Returns:
        dict[str, Any]: 操作结果字典，包含以下字段：
            - ok (bool): 操作是否成功
            - path (str): 笔记本文件名（固定为 "NOTEPAD.md"）
            - heading (str): 实际使用的笔记标题
            - lines (int): 更新后文件的总行数
            - error (str): 仅在失败时存在，描述错误信息

    Note:
        - content 参数不能为空或仅包含空白字符
        - heading 会被去除首尾空白，如果结果为空则使用 "Note" 作为默认标题
        - 时间戳格式为 "YYYY-MM-DD HH:MM:SS"，精确到秒
        - 笔记条目使用 Markdown 二级标题格式，便于在文档中区分
        - 如果文件不存在，会自动创建并添加 "# NekoClaw Notepad" 作为文档标题
        - 使用 UTF-8 编码写入文件，确保中文等字符正确保存
    """
    # 验证追加笔记内容不能为空
    if not content.strip():
        return {"ok": False, "error": "content must not be empty"}
    # 构建并验证笔记本文件路径
    path = state.assert_workspace_path(state.workspace / NOTEPAD_FILE)
    # 确保父目录存在
    path.parent.mkdir(parents=True, exist_ok=True)
    # 读取现有内容或使用默认文档标题
    existing = read_text_lossy(path) if path.exists() else "# NekoClaw Notepad\n"
    # 处理标题：去除空白，使用默认值
    title = heading.strip() or "Note"
    # 生成当前时间戳
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 构建笔记条目：标题、时间戳、正文
    entry = f"\n## {title}\n\n_Recorded: {timestamp}_\n\n{content.strip()}\n"
    # 拼接现有内容和新条目
    updated = existing.rstrip() + "\n" + entry
    # 写入更新后的内容
    path.write_text(updated, encoding="utf-8")
    # 记录文件访问状态
    state.record_read(path, complete=True)
    return {"ok": True, "path": NOTEPAD_FILE, "heading": title, "lines": len(updated.splitlines())}
