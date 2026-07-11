"""NekoClaw 文件操作工具模块。

本模块实现了 NekoClaw 系统中的文件操作核心功能，提供安全的文件读写、编辑和路径管理能力。

主要功能：
1. 工作区路径管理：处理工作区前缀剥离和路径解析，确保文件操作在安全范围内
2. 文件读取：支持带行号的大文件分页读取，处理多种文本编码
3. 文件写入：支持创建新文件和更新现有文件，自动生成差异报告
4. 文件编辑：基于精确文本匹配的文件内容替换，确保修改的唯一性
5. 编码处理：自动尝试多种编码格式，提供容错读取机制

设计特点：
- 所有文件操作都基于 RuntimeState 工作区上下文，确保安全性
- 支持 UTF-8、UTF-8-BOM 和 GBK 等常见中文编码
- 通过检查点机制（state.record_read）跟踪文件访问状态
- 生成 unified diff 格式的差异报告，便于代码审查和版本控制
"""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

from nekoclaw.core.state import RuntimeState

MAX_READ_LINES = 2000
TEXT_ENCODINGS = ("utf-8", "utf-8-sig", "gbk")


def _strip_workspace_prefix(file_path: str) -> str:
    """去除文件路径中的工作区前缀，规范化路径格式。

    处理各种以 "workspace" 开头的路径格式，将其转换为相对于工作区根目录的路径。
    支持 Windows 和 Unix 风格的路径分隔符。

    Args:
        file_path: 原始文件路径字符串，可能包含 "workspace" 前缀。

    Returns:
        str: 去除工作区前缀后的规范化路径字符串。

    Note:
        - 自动将反斜杠转换为正斜杠以统一路径格式
        - 处理 "./workspace"、"workspace"、"./workspace/" 等多种前缀格式
        - 对于仅包含 "workspace" 的路径，返回 "." 表示当前目录
    """
    normalized = file_path.replace("\\", "/").strip()
    while normalized in {"workspace", "./workspace"} or normalized.startswith(("workspace/", "./workspace/")):
        if normalized in {"workspace", "./workspace"}:
            normalized = "."
        elif normalized.startswith("./workspace/"):
            normalized = normalized[len("./workspace/") :]
        else:
            normalized = normalized[len("workspace/") :]
    return normalized


def read_text_lossy(path: Path) -> str:
    """读取文本文件，自动处理编码问题，提供容错机制。

    按照预定义的编码顺序尝试读取文件，如果所有编码都失败，则使用 UTF-8 编码
    并替换无法解码的字符，确保始终能读取文件内容。

    Args:
        path: 要读取的文件路径对象。

    Returns:
        str: 文件的文本内容，如果遇到编码错误则替换无法解码的字符。

    Note:
        - 按照 UTF-8 → UTF-8-BOM → GBK 的顺序尝试编码
        - UTF-8-BOM 用于处理带有字节顺序标记的 Windows 文本文件
        - GBK 编码用于兼容旧的中文 Windows 系统生成的文件
        - 如果所有编码都失败，使用 errors="replace" 策略确保读取成功
    """
    last_error: UnicodeDecodeError | None = None
    for encoding in TEXT_ENCODINGS:
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error is not None:
        return path.read_text(encoding="utf-8", errors="replace")
    return path.read_text(encoding="utf-8")


def resolve_workspace_path(state: RuntimeState, file_path: str) -> Path:
    """解析并验证工作区内的文件路径。

    将用户提供的文件路径转换为绝对路径，并确保该路径位于工作区安全范围内。
    处理用户主目录展开和相对路径解析。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        file_path: 用户提供的文件路径字符串。

    Returns:
        Path: 解析后的绝对路径对象。

    Raises:
        ValueError: 当路径不在工作区安全范围内时抛出异常。

    Note:
        - 先调用 _strip_workspace_prefix 去除工作区前缀
        - 使用 Path.expanduser() 展开用户主目录（如 ~）
        - 对于相对路径，基于 state.workspace 进行解析
        - 最终通过 state.assert_workspace_path 确保路径安全性
    """
    raw = Path(_strip_workspace_prefix(file_path)).expanduser()
    if not raw.is_absolute():
        raw = state.workspace / raw
    return state.assert_workspace_path(raw)


def display_path(state: RuntimeState, path: Path) -> str:
    """获取路径的显示字符串，优先使用相对于工作区的路径。

    将绝对路径转换为相对于工作区的相对路径，便于用户理解和显示。
    如果路径不在工作区内，则返回原始路径字符串。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        path: 要转换的绝对路径对象。

    Returns:
        str: 路径的显示字符串，优先为相对路径。

    Note:
        - 使用 Path.resolve() 解析符号链接并规范化路径
        - 如果路径不在工作区范围内，捕获 ValueError 异常并返回原路径
        - 返回的路径使用正斜杠作为分隔符，便于跨平台显示
    """
    try:
        return str(path.resolve().relative_to(state.workspace.resolve()))
    except ValueError:
        return str(path)


def read_file(
    state: RuntimeState,
    file_path: str,
    offset: int | str = 0,
    limit: int | str = MAX_READ_LINES,
) -> dict[str, Any]:
    """读取文件内容，支持分页和行号显示。

    读取指定文件的内容，返回带行号的文本。支持通过 offset 和 limit 参数
    进行分页读取，适用于大文件的局部查看。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        file_path: 文件路径字符串，支持相对路径和绝对路径。
        offset: 起始行号（从0开始），默认为 0。支持字符串或整数类型。
        limit: 最大读取行数，默认为 MAX_READ_LINES (2000)。支持字符串或整数类型。

    Returns:
        dict[str, Any]: 包含以下字段的字典：
            - ok (bool): 操作是否成功
            - path (str): 文件的显示路径
            - total_lines (int): 文件总行数
            - offset (int): 实际起始行号
            - limit (int): 实际读取行数限制
            - complete (bool): 是否读取了完整文件
            - content (str): 带行号的文件内容
            - error (str): 错误信息（仅在 ok=False 时存在）

    Note:
        - 通过 state.record_read 记录文件访问检查点
        - complete 字段表示是否从文件开头读取了全部内容
        - 行号从1开始显示，便于用户定位
        - 读取行数限制不超过 MAX_READ_LINES 以防止内存溢出
    """
    # 解析并验证文件路径
    try:
        path = resolve_workspace_path(state, file_path)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not path.exists():
        return {"ok": False, "error": f"file does not exist: {display_path(state, path)}"}
    if not path.is_file():
        return {"ok": False, "error": f"path is not a file: {display_path(state, path)}"}
    
    # 验证和转换分页参数
    try:
        offset_value = int(offset)
        limit_value = int(limit)
    except (TypeError, ValueError):
        return {"ok": False, "error": "offset and limit must be integers"}
    if offset_value < 0:
        return {"ok": False, "error": "offset must be >= 0"}
    if limit_value <= 0:
        return {"ok": False, "error": "limit must be > 0"}

    # 读取文件内容并应用分页
    text = read_text_lossy(path)
    lines = text.splitlines()
    limit_value = min(limit_value, MAX_READ_LINES)
    selected = lines[offset_value : offset_value + limit_value]
    complete = offset_value == 0 and len(selected) == len(lines)
    
    # 记录文件访问检查点
    state.record_read(path, complete=complete)

    # 生成带行号的文本内容
    numbered = "\n".join(f"{offset_value + idx + 1}: {line}" for idx, line in enumerate(selected))
    return {
        "ok": True,
        "path": display_path(state, path),
        "total_lines": len(lines),
        "offset": offset_value,
        "limit": limit_value,
        "complete": complete,
        "content": numbered,
    }


def write_file(state: RuntimeState, file_path: str, content: str) -> dict[str, Any]:
    """写入文件内容，支持创建新文件和更新现有文件。

    将指定内容写入文件，如果文件已存在则进行更新。在更新现有文件前会检查
    文件是否已被读取且未被修改，确保数据一致性。自动生成 unified diff 格式的差异报告。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        file_path: 文件路径字符串，支持相对路径和绝对路径。
        content: 要写入的文本内容。

    Returns:
        dict[str, Any]: 包含以下字段的字典：
            - ok (bool): 操作是否成功
            - type (str): 操作类型，"create" 或 "update"
            - path (str): 文件的显示路径
            - lines (int): 写入后的文件总行数
            - diff (str): unified diff 格式的差异报告（截断至4000字符）
            - error (str): 错误信息（仅在 ok=False 时存在）

    Raises:
        ValueError: 当路径不在工作区安全范围内时抛出异常。

    Note:
        - 更新现有文件前必须先读取该文件（通过 read_file）
        - 通过 mtime_ns 检查文件是否在读取后被修改，防止覆盖外部更改
        - 自动创建父目录（如果不存在）
        - 使用 UTF-8 编码写入，确保中文兼容性
        - 写入后记录文件访问检查点，支持后续编辑操作
    """
    # 解析并验证文件路径
    try:
        path = resolve_workspace_path(state, file_path)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    existed = path.exists()

    # 更新现有文件的安全检查
    if existed:
        snapshot = state.snapshot_for(path)
        if snapshot is None:
            return {"ok": False, "error": "file has not been read yet. Read it before overwriting."}
        if path.stat().st_mtime_ns != snapshot.mtime_ns:
            return {"ok": False, "error": "file changed after it was read. Read it again before writing."}
        original = read_text_lossy(path)
    else:
        original = ""

    # 写入文件并记录检查点
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    state.record_read(path, complete=True)

    # 生成差异报告
    diff = "\n".join(
        difflib.unified_diff(
            original.splitlines(),
            content.splitlines(),
            fromfile=f"a/{display_path(state, path)}",
            tofile=f"b/{display_path(state, path)}",
            lineterm="",
        )
    )
    return {
        "ok": True,
        "type": "update" if existed else "create",
        "path": display_path(state, path),
        "lines": len(content.splitlines()),
        "diff": diff[:4000],
    }


def edit_file(state: RuntimeState, file_path: str, old_text: str, new_text: str) -> dict[str, Any]:
    """编辑文件内容，基于精确文本匹配进行替换。

    在文件中查找指定的 old_text 并将其替换为 new_text。要求 old_text 在文件中
    唯一匹配，确保编辑的精确性和可预测性。自动生成 unified diff 格式的差异报告。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        file_path: 文件路径字符串，支持相对路径和绝对路径。
        old_text: 要查找并替换的原始文本，不能为空。
        new_text: 替换后的新文本。

    Returns:
        dict[str, Any]: 包含以下字段的字典：
            - ok (bool): 操作是否成功
            - path (str): 文件的显示路径
            - replacements (int): 替换次数（始终为1）
            - diff (str): unified diff 格式的差异报告（截断至4000字符）
            - error (str): 错误信息（仅在 ok=False 时存在）

    Raises:
        ValueError: 当路径不在工作区安全范围内时抛出异常。

    Note:
        - 编辑前必须先读取该文件（通过 read_file）
        - 通过 mtime_ns 检查文件是否在读取后被修改，防止覆盖外部更改
        - old_text 必须在文件中唯一匹配，避免意外的多处替换
        - 使用 str.replace(old_text, new_text, 1) 确保只替换第一处匹配
        - 编辑后记录文件访问检查点，支持后续编辑操作
    """
    # 解析并验证文件路径
    try:
        path = resolve_workspace_path(state, file_path)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not path.exists():
        return {"ok": False, "error": f"file does not exist: {display_path(state, path)}"}

    # 编辑前的安全检查
    snapshot = state.snapshot_for(path)
    if snapshot is None:
        return {"ok": False, "error": "file has not been read yet. Read it before editing."}
    if path.stat().st_mtime_ns != snapshot.mtime_ns:
        return {"ok": False, "error": "file changed after it was read. Read it again before editing."}
    if not old_text:
        return {"ok": False, "error": "old_text must not be empty"}

    # 验证文本匹配的唯一性
    original = read_text_lossy(path)
    count = original.count(old_text)
    if count == 0:
        return {"ok": False, "error": "old_text was not found"}
    if count > 1:
        return {"ok": False, "error": f"old_text matched {count} times. Provide a unique snippet."}

    # 执行替换并保存文件
    updated = original.replace(old_text, new_text, 1)
    path.write_text(updated, encoding="utf-8")
    state.record_read(path, complete=True)

    # 生成差异报告
    diff = "\n".join(
        difflib.unified_diff(
            original.splitlines(),
            updated.splitlines(),
            fromfile=f"a/{display_path(state, path)}",
            tofile=f"b/{display_path(state, path)}",
            lineterm="",
        )
    )
    return {
        "ok": True,
        "path": display_path(state, path),
        "replacements": 1,
        "diff": diff[:4000],
    }
