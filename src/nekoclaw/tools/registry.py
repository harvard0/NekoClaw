"""NekoClaw 工具注册表模块。

本模块实现了 NekoClaw 系统中的工具注册和管理功能，负责将各个工具模块
组装成 LangChain 可用的 StructuredTool 实例。

主要功能：
1. 工具注册：将各个工具模块的函数包装成 StructuredTool 对象
2. 工具分类：提供完整工具集和只读工具集两种配置
3. 工具描述：为每个工具生成符合 LangChain 规范的描述信息
4. 状态绑定：通过闭包将 RuntimeState 绑定到工具函数中

设计特点：
- 使用 lambda 表达式捕获 RuntimeState 实例，实现工具与状态的绑定
- 工具描述信息用于 LLM 理解工具功能，影响工具调用决策
- 只读工具集排除了文件写入和编辑工具，适用于安全敏感场景
- 支持动态工具构建，如 web_search_tool 的延迟导入
"""
from __future__ import annotations

from langchain_core.tools import StructuredTool

from nekoclaw.core.state import RuntimeState
from nekoclaw.tools.bash_tool import bash_tool_description, run_bash
from nekoclaw.tools.file_tools import edit_file, read_file, write_file
from nekoclaw.tools.grep_tool import grep
from nekoclaw.tools.notepad_tool import append_notepad, read_notepad
from nekoclaw.tools.web_search_tool import build_web_search_tool


def build_tools(state: RuntimeState) -> list[StructuredTool]:
    """构建完整的工具集。

    创建 NekoClaw 系统的完整工具列表，包含所有可用的工具。
    这些工具包括文件读写、编辑、搜索、命令执行和笔记本管理等功能。

    Args:
        state (RuntimeState): 运行时状态对象，提供工作区路径和上下文信息

    Returns:
        list[StructuredTool]: 工具对象列表，每个工具都是 LangChain StructuredTool 实例

    Note:
        - 返回的工具列表按照功能分组排列：文件操作、搜索、命令执行、笔记本
        - 每个工具通过 lambda 闭包捕获 state 参数，实现状态绑定
        - bash_tool_description() 函数动态生成 BashTool 的描述信息
        - 该工具集包含写操作，适用于需要修改文件的场景
    """
    return [
        # 文件读取工具：支持分页读取和偏移量控制
        StructuredTool.from_function(
            name="FileReadTool",
            func=lambda file_path, offset=0, limit=2000: read_file(state, file_path, offset, limit),
            description="Read a UTF-8 text file inside the workspace. Supports offset and limit.",
        ),
        # 文件写入工具：创建新文件或覆盖现有文件
        StructuredTool.from_function(
            name="FileWriteTool",
            func=lambda file_path, content: write_file(state, file_path, content),
            description="Create a new file or rewrite an existing file inside the workspace.",
        ),
        # 文件编辑工具：基于精确文本匹配的内容替换
        StructuredTool.from_function(
            name="FileEditTool",
            func=lambda file_path, old_text, new_text: edit_file(state, file_path, old_text, new_text),
            description="Edit an existing workspace file by replacing one unique old_text snippet.",
        ),
        # 文本搜索工具：正则表达式搜索，支持 glob 过滤
        StructuredTool.from_function(
            name="GrepTool",
            func=lambda pattern, path=".", glob=None, head_limit=50, ignore_case=False: grep(
                state, pattern, path, glob, head_limit, ignore_case
            ),
            description="Search workspace text files by regex pattern and return matching lines.",
        ),
        # 命令执行工具：安全执行 bash 命令，支持超时和后台运行
        StructuredTool.from_function(
            name="BashTool",
            func=lambda command, timeout_seconds=None, run_in_background=False: run_bash(
                state, command, timeout_seconds, run_in_background
            ),
            description=bash_tool_description(),
        ),
        # 笔记本读取工具：读取 NOTEPAD.md 内容
        StructuredTool.from_function(
            name="NotepadReadTool",
            func=lambda: read_notepad(state),
            description="Read the durable workspace notepad from NOTEPAD.md.",
        ),
        # 笔记本追加工具：向 NOTEPAD.md 添加新笔记
        StructuredTool.from_function(
            name="NotepadAppendTool",
            func=lambda heading, content: append_notepad(state, heading, content),
            description="Append a durable markdown note to NOTEPAD.md. Args: heading, content.",
        ),
    ]


def build_read_only_tools(state: RuntimeState) -> list[StructuredTool]:
    """构建只读工具集。

    创建 NekoClaw 系统的只读工具列表，排除了文件写入和编辑工具。
    该工具集适用于安全敏感场景，如代码审查、只读分析等。

    Args:
        state (RuntimeState): 运行时状态对象，提供工作区路径和上下文信息

    Returns:
        list[StructuredTool]: 只读工具对象列表，不包含文件修改工具

    Note:
        - 与 build_tools 相比，排除了 FileWriteTool 和 FileEditTool
        - 包含了 WebSearchTool，支持网络搜索功能
        - 适用于只读模式下的代码分析和信息查询场景
        - 可以防止意外修改工作区文件，提高安全性
    """
    return [
        # 文件读取工具：支持分页读取和偏移量控制
        StructuredTool.from_function(
            name="FileReadTool",
            func=lambda file_path, offset=0, limit=2000: read_file(state, file_path, offset, limit),
            description="Read a UTF-8 text file inside the workspace. Supports offset and limit.",
        ),
        # 文本搜索工具：正则表达式搜索，支持 glob 过滤
        StructuredTool.from_function(
            name="GrepTool",
            func=lambda pattern, path=".", glob=None, head_limit=50, ignore_case=False: grep(
                state, pattern, path, glob, head_limit, ignore_case
            ),
            description="Search workspace text files by regex pattern and return matching lines.",
        ),
        # 命令执行工具：安全执行 bash 命令，支持超时和后台运行
        StructuredTool.from_function(
            name="BashTool",
            func=lambda command, timeout_seconds=None, run_in_background=False: run_bash(
                state, command, timeout_seconds, run_in_background
            ),
            description=bash_tool_description(),
        ),
        # 笔记本读取工具：读取 NOTEPAD.md 内容
        StructuredTool.from_function(
            name="NotepadReadTool",
            func=lambda: read_notepad(state),
            description="Read the durable workspace notepad from NOTEPAD.md.",
        ),
        # 网络搜索工具：使用 Tavily API 进行网络搜索
        build_web_search_tool(),
    ]
