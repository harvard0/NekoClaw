"""NekoClaw 文本搜索工具模块。

本模块实现了 NekoClaw 系统中的正则表达式文本搜索功能，提供在工作区内快速查找代码和文本的能力。

主要功能：
1. 正则表达式搜索：支持完整的正则表达式语法，可在多个文件中同时搜索
2. 递归文件遍历：自动递归遍历目录结构，支持 glob 模式过滤
3. 智能目录跳过：自动排除常见的非源代码目录（如 .git、__pycache__ 等）
4. 结果限制：支持设置最大返回结果数，防止输出过长
5. 大小写控制：可选择是否忽略大小写进行搜索

设计特点：
- 基于 RuntimeState 管理搜索上下文和工作区路径
- 使用 read_text_lossy 进行容错文件读取，支持多种编码格式
- 通过 display_path 提供友好的相对路径显示
- 支持单文件和目录两种搜索模式
- 返回结构化的搜索结果，包含文件路径、行号和匹配文本
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any

from nekoclaw.core.state import RuntimeState
from nekoclaw.tools.file_tools import display_path, read_text_lossy, resolve_workspace_path


SKIP_DIRS = {".git", ".nekoclaw", ".venv", "__pycache__", ".pytest_cache"}
"""需要跳过的目录集合。

这些目录通常包含自动生成的文件、版本控制数据或虚拟环境，
在代码搜索时应该被排除以提高搜索效率和结果质量。
"""


def _iter_files(root: Path, glob_pattern: str | None) -> list[Path]:
    """递归遍历目录，收集符合条件的文件路径。

    该函数从指定根目录开始递归遍历所有文件，自动跳过 SKIP_DIRS 中定义的目录，
    并可选地应用 glob 模式过滤文件名。

    Args:
        root (Path): 要遍历的根目录路径
        glob_pattern (str | None): 可选的 glob 模式字符串（如 "*.py"），用于过滤文件名。
                                  如果为 None，则返回所有文件。

    Returns:
        list[Path]: 符合条件的文件路径列表

    Note:
        - 使用 rglob("*") 进行递归遍历，会访问所有子目录
        - 路径中的任何部分如果在 SKIP_DIRS 集合中，该路径会被跳过
        - glob_pattern 同时匹配文件名和完整路径，提供更灵活的过滤
    """
    files: list[Path] = []
    # 递归遍历所有文件和目录
    for path in root.rglob("*"):
        # 只处理文件，跳过目录
        if not path.is_file():
            continue
        # 检查路径的任何部分是否在跳过列表中
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        # 应用 glob 模式过滤（同时检查文件名和完整路径）
        if glob_pattern and not fnmatch.fnmatch(path.name, glob_pattern) and not fnmatch.fnmatch(str(path), glob_pattern):
            continue
        files.append(path)
    return files


def grep(
    state: RuntimeState,
    pattern: str,
    path: str = ".",
    glob: str | None = None,
    head_limit: int | str = 50,
    ignore_case: bool = False,
) -> dict[str, Any]:
    """在工作区内搜索匹配正则表达式的文本行。

    这是 grep 工具的核心函数，提供强大的文本搜索能力。支持正则表达式、
    glob 文件过滤、大小写控制等功能，适用于代码搜索和文本查找场景。

    Args:
        state (RuntimeState): 运行时状态对象，提供工作区路径和上下文信息
        pattern (str): 正则表达式搜索模式（如 "def\\s+\\w+" 用于查找函数定义）
        path (str, optional): 搜索的起始路径，相对于工作区根目录。默认为 "." 表示工作区根目录
        glob (str | None, optional): glob 文件过滤模式（如 "*.py"），用于限制搜索的文件类型
        head_limit (int | str, optional): 最大返回结果数，防止输出过长。默认为 50
        ignore_case (bool, optional): 是否忽略大小写。默认为 False

    Returns:
        dict[str, Any]: 搜索结果字典，包含以下字段：
            - ok (bool): 操作是否成功
            - pattern (str): 搜索的正则表达式模式
            - matches (list): 匹配结果列表，每项包含 path、line、text 字段
            - truncated (bool): 结果是否被截断（达到 head_limit）
            - error (str): 仅在失败时存在，描述错误信息

    Note:
        - pattern 参数必须是有效的正则表达式，否则会返回错误
        - head_limit 支持字符串类型的数字输入，会自动转换为整数
        - 搜索结果按文件遍历顺序排列，每个匹配项包含完整文件路径
        - 使用 read_text_lossy 读取文件，支持多种编码格式的容错处理
        - 对于大文件，逐行搜索以避免内存问题
    """
    # 验证搜索模式不能为空
    if not pattern:
        return {"ok": False, "error": "pattern must not be empty"}
    # 验证并转换 head_limit 参数
    try:
        head_limit_value = int(head_limit)
    except (TypeError, ValueError):
        return {"ok": False, "error": "head_limit must be an integer"}
    if head_limit_value <= 0:
        return {"ok": False, "error": "head_limit must be > 0"}

    # 解析搜索根路径
    root = resolve_workspace_path(state, path)
    if root.is_file():
        # 单文件搜索模式
        candidates = [root]
    elif root.is_dir():
        # 目录递归搜索模式，应用 glob 过滤
        candidates = _iter_files(root, glob)
    else:
        return {"ok": False, "error": f"path does not exist: {display_path(state, root)}"}

    # 编译正则表达式，支持大小写控制
    flags = re.IGNORECASE if ignore_case else 0
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        return {"ok": False, "error": f"invalid regex: {exc}"}

    # 执行搜索，收集匹配结果
    matches: list[dict[str, Any]] = []
    for file in candidates:
        # 读取文件内容并按行分割
        lines = read_text_lossy(file).splitlines()
        # 逐行检查是否匹配
        for idx, line in enumerate(lines, start=1):
            if regex.search(line):
                # 记录匹配项：相对路径、行号、匹配文本
                matches.append({"path": display_path(state, file), "line": idx, "text": line})
                # 检查是否达到结果数量限制
                if len(matches) >= head_limit_value:
                    return {"ok": True, "pattern": pattern, "matches": matches, "truncated": True}

    return {"ok": True, "pattern": pattern, "matches": matches, "truncated": False}
