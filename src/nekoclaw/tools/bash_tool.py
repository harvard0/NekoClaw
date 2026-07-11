"""NekoClaw Bash 命令执行工具模块。

本模块实现了 NekoClaw 系统中的安全 Bash 命令执行功能，提供受控的命令行操作能力。

主要功能：
1. 命令执行：在工作区内安全执行 shell 命令，支持超时控制和输出捕获
2. 安全防护：检测并阻止危险命令模式，防止意外数据丢失或系统损坏
3. 审批流程：对高风险命令实施人工审批机制，支持自动、手动和拒绝三种模式
4. 环境管理：自动配置工作区环境变量、PATH 路径和工具链 shim
5. 平台适配：自动适配 Windows、macOS 和 Linux 的命令语法差异
6. 输出处理：智能截断过长输出，保存完整日志到文件

设计特点：
- 基于 RuntimeState 管理命令执行上下文和安全边界
- 通过正则表达式模式匹配识别危险命令
- 支持后台运行长时间任务，避免阻塞主进程
- 自动生成 python/pip 等工具的 shim 文件，确保环境一致性
- 支持 .nekoclaw.env 文件配置自定义环境变量
"""

from __future__ import annotations

import os
import platform
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from nekoclaw.core.approval import ApprovalDecision, classify_command_risk, make_approval_request
from nekoclaw.core.state import RuntimeState

DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_TIMEOUT_SECONDS = 600
DEFAULT_MAX_OUTPUT_CHARS = 6000

DANGEROUS_PATTERNS = [
    # Linux/macOS: 递归强制删除目录（rm -rf），可能导致数据丢失
    r"\brm\s+-rf\b",
    # Windows PowerShell: 递归强制删除文件/目录（Remove-Item -Recurse -Force）
    r"\bRemove-Item\b.*\b-Recurse\b.*\b-Force\b",
    # Windows CMD: 静默删除文件（del /s 或 del /q），/s 表示递归，/q 表示静默
    r"\bdel\s+/[sq]\b",
    # r"\bformat\b",  # 注释掉的通用 format 检测，避免误判合法的字符串格式化操作
    # Windows CMD: 格式化磁盘命令（format），仅匹配行首以避免误判
    r"^\s*format\b",
    # 系统关机命令（shutdown），可能导致服务中断
    r"\bshutdown\b",
    # 系统重启命令（reboot），可能导致服务中断
    r"\breboot\b",
    # 危险的输出重定向：重定向到磁盘驱动器（如 > C:\）或非 /dev/null 的路径
    # 使用 (?:^|[^0-9]) 避免匹配数字后的 > 比较操作符
    # 排除 /dev/null 是因为它是安全的空设备
    r"(?:^|[^0-9])>\s*(?:[A-Za-z]:\\|/(?!dev/null\b))",
]


def bash_tool_description() -> str:
    """生成 Bash 工具的描述文本，包含平台特定的使用说明。

    根据当前操作系统平台生成相应的命令行使用指南，帮助用户了解如何正确使用
    Bash 工具执行命令。描述内容包括通用规则和平台特定的语法要求。

    Returns:
        str: 包含平台特定使用说明的描述文本。

    Note:
        - 通用规则：工作区相对路径、超时控制、输出捕获、环境变量隔离
        - Windows 平台：使用 cmd.exe 语法，不支持 POSIX 工具
        - macOS/Linux 平台：使用 POSIX shell 语法，支持标准 Unix 工具
        - 长时间运行的服务应使用 run_in_background=true 参数
    """
    system = platform.system().lower()
    common = (
        "Run a safe development shell command inside the workspace with timeout and output capture. "
        "The command already runs with cwd set to the workspace, so use relative paths and do not run cd /workspace, "
        "cd workspace, or long-lived interactive commands. Each call starts a fresh shell; exported variables do not persist "
        "between calls, so write reusable environment values to the configured env file or pass them inline. "
        "Long-running servers should use run_in_background=true. Prefer cross-platform Python one-liners for file checks."
    )
    if system == "windows":
        return (
            common
            + " Current platform: Windows. Commands are executed by cmd.exe, not bash or PowerShell. "
            "Use Windows cmd syntax: dir for listing, type file.txt for printing a file, copy/move/del for simple file operations, "
            "&& for chaining, and set VAR=value for environment variables. Do not use POSIX-only tools like tail, grep, sed, awk, "
            "cat, ls, export, or here-documents unless you implement the behavior with python -c."
        )
    if system == "darwin":
        return (
            common
            + " Current platform: macOS. Commands are executed by a POSIX shell. "
            "Use portable sh/bash-style commands such as ls, cat, grep, tail, export, and python/python3 as available."
        )
    return (
        common
        + " Current platform: Linux/Unix. Commands are executed by a POSIX shell. "
        "Use portable sh/bash-style commands such as ls, cat, grep, tail, export, and python/python3 as available."
    )


def _coerce_timeout(timeout_seconds: int | str | float) -> int:
    """将超时参数转换为整数秒数，提供默认值回退。

    处理各种类型的超时参数，将其转换为有效的整数秒数。如果参数无效或为 None，
    则返回默认超时时间。

    Args:
        timeout_seconds: 超时时间参数，支持整数、浮点数、字符串或 None。

    Returns:
        int: 有效的超时秒数，如果输入无效则返回 DEFAULT_TIMEOUT_SECONDS。

    Note:
        - 支持字符串形式的数字（如 "120"）
        - 浮点数会被截断为整数（如 120.5 -> 120）
        - None 或无效输入返回默认值 120 秒
    """
    if timeout_seconds is None:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        return int(timeout_seconds)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS


def _normalize_command(command: str) -> str:
    """规范化命令字符串，处理平台特定的语法转换。

    根据操作系统平台对命令进行语法转换，确保命令能在当前环境中正确执行。
    主要处理 Windows 和 POSIX 系统之间的语法差异。

    Args:
        command: 原始命令字符串。

    Returns:
        str: 规范化后的命令字符串。

    Note:
        - Windows 平台转换：
          * python3/python3.exe -> python
          * 移除 cd /workspace && 前缀
          * pwd -> cd
          * ls -> dir
          * cat -> type
        - POSIX 平台：
          * 移除 cd workspace && pwd 模式
        - 保留原始命令的其他部分不变
    """
    if os.name == "nt":
        # Windows 平台：转换 POSIX 命令为 cmd.exe 语法
        normalized = re.sub(r"^\s*python3(\.exe)?\b", "python", command, count=1, flags=re.IGNORECASE)
        normalized = re.sub(
            r"^\s*cd\s+(?:/workspace|workspace|\.?/workspace|\.nekoclaw[\\/]+workspace)\s*(?:&&|&)\s*",
            "",
            normalized,
            count=1,
            flags=re.IGNORECASE,
        )
        normalized = re.sub(r"^\s*pwd\s*$", "cd", normalized, count=1, flags=re.IGNORECASE)
        normalized = re.sub(r"\bls\s+-la\b", "dir", normalized)
        normalized = re.sub(r"\bls\b", "dir", normalized)
        normalized = re.sub(r"\bcat\s+([^\s|&<>]+)", r"type \1", normalized)
        return normalized
    # POSIX 平台：移除不必要的 cd workspace && pwd 模式
    return re.sub(
        r"^\s*cd\s+(?:/workspace|workspace|\.?/workspace|\.nekoclaw[\\/]+workspace)\s*(?:&&|;)\s*pwd\s*$",
        "cd",
        command,
        count=1,
        flags=re.IGNORECASE,
    )


def _handle_tail_command(state: RuntimeState, command: str) -> dict[str, Any] | None:
    """处理 tail 命令的特殊逻辑，直接读取文件末尾内容。

    拦截 tail 命令并直接读取文件末尾指定行数的内容，避免启动子进程。
    支持 tail -n <count> <file> 和 tail -<count> <file> 两种语法。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        command: 要检查的命令字符串。

    Returns:
        dict[str, Any] | None: 如果是 tail 命令则返回结果字典，否则返回 None。

    Note:
        - 使用正则表达式匹配 tail 命令的两种常见语法
        - 直接调用 file_tools 模块读取文件，避免子进程开销
        - 返回格式与 run_bash 一致，便于统一处理
        - 如果文件不存在返回错误信息
    """
    # 尝试匹配 tail -n <count> <file> 语法
    match = re.fullmatch(r"\s*tail(?:\s+-n)?\s+(\d+)\s+(.+?)\s*", command)
    if not match:
        # 尝试匹配 tail -<count> <file> 语法
        match = re.fullmatch(r"\s*tail\s+-(\d+)\s+(.+?)\s*", command)
    if not match:
        return None
    
    # 解析参数并读取文件
    count = int(match.group(1))
    raw_path = shlex.split(match.group(2), posix=False)[0]
    from nekoclaw.tools.file_tools import read_text_lossy, resolve_workspace_path

    path = resolve_workspace_path(state, raw_path)
    if not path.exists() or not path.is_file():
        return {"ok": False, "error": f"file does not exist: {raw_path}"}
    
    # 读取文件末尾指定行数
    lines = read_text_lossy(path).splitlines()
    output = "\n".join(lines[-count:])
    return {
        "ok": True,
        "timed_out": False,
        "command": command,
        "exit_code": 0,
        "stdout": output + ("\n" if output else ""),
        "stderr": "",
        "duration_ms": 0,
    }


def _handle_workspace_query(state: RuntimeState, command: str) -> dict[str, Any] | None:
    """处理工作区查询命令（cd 和 pwd），直接返回工作区路径。

    拦截 cd 和 pwd 命令，直接返回工作区路径信息，避免启动子进程。
    这些命令在 NekoClaw 环境中主要用于查询当前工作目录。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        command: 要检查的命令字符串。

    Returns:
        dict[str, Any] | None: 如果是 cd 或 pwd 命令则返回结果字典，否则返回 None。

    Note:
        - 仅匹配单独的 cd 或 pwd 命令，不匹配带参数的 cd 命令
        - 忽略命令大小写
        - 直接返回 state.workspace 路径，避免子进程开销
        - 返回格式与 run_bash 一致，便于统一处理
    """
    if not re.fullmatch(r"\s*(?:cd|pwd)\s*", command, flags=re.IGNORECASE):
        return None
    return {
        "ok": True,
        "timed_out": False,
        "command": command.strip() or "cd",
        "exit_code": 0,
        "stdout": f"{state.workspace}\n",
        "stderr": "",
        "duration_ms": 0,
    }


def _looks_dangerous(command: str) -> str | None:
    """检查命令是否包含危险模式，返回匹配的模式字符串。

    使用预定义的正则表达式模式列表检查命令，识别可能导致数据丢失或系统损坏
    的危险操作。

    Args:
        command: 要检查的命令字符串。

    Returns:
        str | None: 如果匹配到危险模式则返回模式字符串，否则返回 None。

    Note:
        - 检查 DANGEROUS_PATTERNS 列表中的所有模式
        - 使用正则表达式进行模式匹配，忽略大小写
        - 返回第一个匹配的危险模式
        - 常见危险模式包括：rm -rf、Remove-Item -Recurse -Force、shutdown 等
    """
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return pattern
    return None


def _decode_output(output: bytes | str | None) -> str:
    """解码命令输出，支持多种编码格式的容错处理。

    将命令输出从字节流解码为字符串，自动尝试多种编码格式，确保输出内容
    能够正确显示。支持 UTF-8、GBK 和 MBCS 编码。

    Args:
        output: 命令输出，支持字节流、字符串或 None。

    Returns:
        str: 解码后的字符串，如果输入为 None 则返回空字符串。

    Note:
        - None 输入返回空字符串
        - 字符串输入直接返回
        - 字节流按 UTF-8 → GBK → MBCS 顺序尝试解码
        - MBCS 编码用于 Windows 系统的多字节字符集
        - 如果所有编码都失败，使用 UTF-8 errors="replace" 策略
    """
    if output is None:
        return ""
    if isinstance(output, str):
        return output
    for encoding in ("utf-8", "gbk", "mbcs"):
        try:
            return output.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return output.decode("utf-8", errors="replace")


def run_bash(
    state: RuntimeState,
    command: str,
    timeout_seconds: int | str | float | None = None,
    run_in_background: bool | str = False,
) -> dict[str, Any]:
    """在工作区内安全执行 shell 命令，支持超时控制和输出捕获。

    这是 Bash 工具的核心函数，负责命令的完整执行流程：验证、规范化、安全检查、
    审批、环境配置、执行和输出处理。

    Args:
        state: 运行时状态对象，包含工作区路径和配置信息。
        command: 要执行的 shell 命令字符串。
        timeout_seconds: 命令超时时间（秒），支持整数、浮点数、字符串或 None。
            如果为 None，则使用 state.bash_default_timeout_seconds 或默认值 120 秒。
        run_in_background: 是否在后台运行命令，支持布尔值或字符串（"true"/"false"）。

    Returns:
        dict[str, Any]: 包含以下字段的字典：
            - ok (bool): 命令是否成功执行（exit_code == 0）
            - timed_out (bool): 命令是否超时
            - command (str): 实际执行的规范化命令
            - exit_code (int | None): 命令退出码，超时或后台运行时为 None
            - stdout (str): 标准输出内容（截断至 max_output_chars）
            - stderr (str): 标准错误输出内容（截断至 max_output_chars）
            - stdout_path (str): 完整标准输出日志文件路径（如果被截断）
            - stderr_path (str): 完整标准错误日志文件路径（如果被截断）
            - stdout_truncated (bool): 标准输出是否被截断
            - stderr_truncated (bool): 标准错误是否被截断
            - duration_ms (int): 命令执行耗时（毫秒）
            - background (bool): 是否在后台运行（仅后台运行时存在）
            - pid (int): 后台进程 ID（仅后台运行时存在）
            - requires_approval (bool): 是否需要审批（仅高风险命令时存在）
            - approval_id (str): 审批请求 ID（仅高风险命令时存在）
            - risk_reason (str): 风险原因（仅高风险命令时存在）
            - approved (bool): 是否已批准（仅高风险命令时存在）
            - error (str): 错误信息（仅在 ok=False 时存在）

    Note:
        - 命令在工作区目录下执行，使用相对路径
        - 自动规范化命令语法，适配不同操作系统
        - 拦截 tail、cd、pwd 等命令，直接处理避免子进程开销
        - 检测并阻止危险命令模式（如 rm -rf）
        - 对高风险命令实施审批流程
        - 自动配置工作区环境变量和 PATH 路径
        - 支持后台运行长时间任务
        - 输出过长时自动截断并保存完整日志到文件
    """
    # 验证命令非空
    if not command.strip():
        return {"ok": False, "error": "command must not be empty"}
    
    # 处理超时参数
    max_timeout = _state_int(state, "bash_max_timeout_seconds", DEFAULT_MAX_TIMEOUT_SECONDS)
    timeout = _coerce_timeout(timeout_seconds)
    if timeout_seconds is None:
        timeout = _state_int(state, "bash_default_timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if timeout <= 0 or timeout > max_timeout:
        return {"ok": False, "error": f"timeout_seconds must be between 1 and {max_timeout}"}
    
    # 规范化命令并处理后台运行标志
    normalized_command = _normalize_command(command)
    background = _coerce_bool(run_in_background)

    # 拦截特殊命令，直接处理
    handled = _handle_tail_command(state, normalized_command)
    if handled is not None:
        return handled
    handled = _handle_workspace_query(state, normalized_command)
    if handled is not None:
        return handled

    # 安全检查：阻止危险命令
    blocked = _looks_dangerous(normalized_command)
    if blocked:
        return {"ok": False, "error": f"blocked potentially dangerous command pattern: {blocked}"}

    # 审批流程：对高风险命令进行审批
    approval = _resolve_approval(state, normalized_command)
    if approval is not None and not approval.get("approved"):
        return approval

    # 构建执行环境并开始计时
    started = time.perf_counter()
    env, env_error = _build_env(state)
    if env_error is not None:
        return {"ok": False, "error": env_error}
    max_output_chars = _state_int(state, "bash_max_output_chars", DEFAULT_MAX_OUTPUT_CHARS)
    
    # 后台运行模式
    if background:
        return _run_background(state, normalized_command, env, approval)
    
    # 前台运行模式：执行命令并捕获输出
    try:
        completed = subprocess.run(
            normalized_command,
            cwd=state.workspace,
            shell=True,
            capture_output=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        # 命令超时处理
        return {
            "ok": False,
            "timed_out": True,
            "exit_code": None,
            **_format_captured_output(state, _decode_output(exc.stdout), _decode_output(exc.stderr), max_output_chars),
            "duration_ms": round((time.perf_counter() - started) * 1000),
            **(approval or {}),
        }

    # 正常完成：格式化输出并返回结果
    output = _format_captured_output(state, _decode_output(completed.stdout), _decode_output(completed.stderr), max_output_chars)
    return {
        "ok": completed.returncode == 0,
        "timed_out": False,
        "command": normalized_command,
        "exit_code": completed.returncode,
        **output,
        "duration_ms": round((time.perf_counter() - started) * 1000),
        **(approval or {}),
    }


def _resolve_approval(state: RuntimeState, command: str) -> dict[str, Any] | None:
    """解析高风险命令的审批流程，根据审批模式决定是否执行。

    对于被识别为高风险的命令，根据配置的审批模式（auto/deny/handler）
    决定是否允许执行。支持自动批准、拒绝和人工审批三种模式。

    Args:
        state: 运行时状态对象，包含审批配置信息。
        command: 要检查的命令字符串。

    Returns:
        dict[str, Any] | None: 审批结果字典，如果命令不是高风险则返回 None。

    Note:
        - 使用 classify_command_risk 识别高风险命令
        - 审批模式：
          * "auto": 自动批准所有高风险命令
          * "deny": 自动拒绝所有高风险命令
          * 其他: 调用 state.approval_handler 进行人工审批
        - 返回的字典包含 requires_approval、approval_id、risk_reason 等字段
        - 如果命令被拒绝，返回 ok=False 和错误信息
    """
    # 识别命令风险等级
    risk_reason = classify_command_risk(command)
    if risk_reason is None:
        return None

    # 创建审批请求
    request = make_approval_request(command, risk_reason)
    base = {
        "requires_approval": True,
        "approval_id": request.id,
        "risk_reason": risk_reason,
        "command": command,
    }
    
    # 根据审批模式处理
    if state.approval_mode == "auto":
        # 自动批准模式
        return {**base, "approved": True}
    if state.approval_mode == "deny" or state.approval_handler is None:
        # 拒绝模式或无审批处理器
        return {
            **base,
            "ok": False,
            "approved": False,
            "error": f"human approval required for high-risk command: {risk_reason}",
        }

    # 人工审批模式：调用审批处理器
    decision = state.approval_handler(request)
    if isinstance(decision, ApprovalDecision):
        approved = decision.approved
        decision_reason = decision.reason
    else:
        approved = bool(decision)
        decision_reason = ""
    if approved:
        return {**base, "approved": True}
    return {
        **base,
        "ok": False,
        "approved": False,
        "error": decision_reason or f"human rejected high-risk command: {risk_reason}",
    }


def _state_int(state: RuntimeState, name: str, default: int) -> int:
    """从运行时状态对象获取整数值，提供默认值回退。

    安全地从 RuntimeState 对象获取指定名称的属性值，并将其转换为整数。
    如果属性不存在、无法转换或值无效，则返回默认值。

    Args:
        state: 运行时状态对象。
        name: 要获取的属性名称。
        default: 默认值，当属性无效时返回。

    Returns:
        int: 有效的整数值，如果属性无效则返回默认值。

    Note:
        - 使用 getattr 安全获取属性，避免 AttributeError
        - 支持字符串、浮点数等可转换为整数的类型
        - 如果值 <= 0，返回默认值（确保正整数）
        - 常用于获取 bash_max_timeout_seconds、bash_max_output_chars 等配置
    """
    try:
        value = int(getattr(state, name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _coerce_bool(value: bool | str) -> bool:
    """将各种类型的值转换为布尔值。

    处理布尔值和字符串形式的布尔值，将其转换为标准的 Python 布尔值。
    支持多种常见的布尔值表示形式。

    Args:
        value: 要转换的值，支持布尔值或字符串。

    Returns:
        bool: 转换后的布尔值。

    Note:
        - 布尔值直接返回
        - 字符串支持以下形式（忽略大小写和空格）：
          * "1", "true", "yes", "y", "on" -> True
          * 其他所有形式 -> False
        - 常用于处理命令行参数中的布尔标志
    """
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _build_env(state: RuntimeState) -> tuple[dict[str, str], str | None]:
    """构建命令执行的环境变量字典。

    创建命令执行所需的环境变量，包括系统环境变量、Python 编码设置、
    工具链路径和自定义环境变量文件配置。

    Args:
        state: 运行时状态对象，包含工作区路径和配置信息。

    Returns:
        tuple[dict[str, str], str | None]: 包含两个元素的元组：
            - dict[str, str]: 环境变量字典
            - str | None: 错误信息（如果读取环境变量文件失败），成功时为 None

    Note:
        - 基于系统环境变量（os.environ）构建
        - 默认设置 PYTHONIOENCODING=utf-8 和 PYTHONUTF8=1，确保中文兼容
        - 调用 _prepend_harness_paths 添加工具链路径到 PATH
        - 读取 .nekoclaw.env 文件加载自定义环境变量
        - 环境变量文件路径可通过 state.bash_env_file 自定义
        - 如果读取环境变量文件失败，返回部分环境变量和错误信息
    """
    # 复制系统环境变量并设置 Python 编码
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    
    # 添加工具链路径到 PATH
    _prepend_harness_paths(state, env)
    
    # 读取自定义环境变量文件
    env_file = state.bash_env_file or state.workspace / ".nekoclaw.env"
    if env_file.exists():
        try:
            env.update(_parse_env_file(env_file, env))
        except OSError as exc:
            return env, f"failed to read bash env file {env_file}: {exc}"
    return env, None


def _prepend_harness_paths(state: RuntimeState, env: dict[str, str]) -> None:
    """将工具链路径添加到 PATH 环境变量的开头。

    确保命令执行时能够找到 python、pip 等工具链命令。优先使用工作区内的
    虚拟环境和 shim 文件，然后是系统路径。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        env: 要修改的环境变量字典。

    Note:
        - 路径优先级（从高到低）：
          1. .nekoclaw/shims（自动生成的 shim 文件）
          2. .venv/bin 或 .venv/Scripts（虚拟环境）
          3. venv/bin 或 venv/Scripts（备用虚拟环境）
          4. node_modules/.bin（Node.js 工具）
          5. Python 解释器所在目录
          6. 现有 PATH 中的路径
        - 自动检测操作系统使用正确的路径分隔符（Scripts/bin）
        - 去重处理，避免 PATH 中出现重复路径
        - 如果在虚拟环境中，自动设置 VIRTUAL_ENV 环境变量
    """
    # 定义候选路径列表
    path_candidates = [
        _ensure_toolchain_shims(state),
        state.workspace / ".venv" / ("Scripts" if os.name == "nt" else "bin"),
        state.workspace / "venv" / ("Scripts" if os.name == "nt" else "bin"),
        state.workspace / "node_modules" / ".bin",
        Path(sys.executable).parent,
    ]
    
    # 获取现有 PATH 并合并去重
    existing = [part for part in env.get("PATH", "").split(os.pathsep) if part]
    merged: list[str] = []
    for path in [str(candidate) for candidate in path_candidates if candidate.exists()] + existing:
        if path not in merged:
            merged.append(path)
    env["PATH"] = os.pathsep.join(merged)
    
    # 设置虚拟环境变量
    if getattr(sys, "prefix", None) and sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        env.setdefault("VIRTUAL_ENV", sys.prefix)


def _ensure_toolchain_shims(state: RuntimeState) -> Path:
    """确保工具链 shim 文件存在，创建 python、pip 等命令的代理脚本。

    在工作区的 .nekoclaw/shims 目录下创建 shim 文件，确保命令执行时能够
    正确找到 python、pip 等工具。支持 Windows 和 POSIX 系统。

    Args:
        state: 运行时状态对象，包含工作区路径信息。

    Returns:
        Path: shim 目录路径。

    Note:
        - shim 文件是轻量级的代理脚本，将命令转发到实际的 Python 解释器
        - Windows 系统创建 .cmd 批处理文件
        - POSIX 系统创建 shell 脚本并设置可执行权限
        - pip shim 包含 ensurepip 自动安装逻辑，确保 pip 可用
        - 如果 shim 文件已存在且内容相同，则跳过写入（避免不必要的文件操作）
        - 创建的 shim 文件：python、python3、pip、pip3
    """
    shim_dir = state.workspace / ".nekoclaw" / "shims"
    shim_dir.mkdir(parents=True, exist_ok=True)
    python_executable = sys.executable
    
    if os.name == "nt":
        # Windows 系统：创建 .cmd 批处理文件
        _write_shim(shim_dir / "python.cmd", f'@echo off\r\n"{python_executable}" %*\r\n')
        _write_shim(shim_dir / "python3.cmd", f'@echo off\r\n"{python_executable}" %*\r\n')
        pip_cmd = (
            "@echo off\r\n"
            f'"{python_executable}" -c "import pathlib,sys; import pip; '
            'p=pathlib.Path(pip.__file__).resolve(); '
            'prefix=pathlib.Path(sys.prefix).resolve(); '
            'raise SystemExit(0 if p == prefix or prefix in p.parents else 1)" >nul 2>nul\r\n'
            f'if errorlevel 1 "{python_executable}" -m ensurepip --upgrade >nul 2>nul\r\n'
            f'"{python_executable}" -m pip %*\r\n'
        )
        _write_shim(shim_dir / "pip.cmd", pip_cmd)
        _write_shim(shim_dir / "pip3.cmd", pip_cmd)
        return shim_dir
    
    # POSIX 系统：创建 shell 脚本
    _write_shim(shim_dir / "python", f"#!/bin/sh\nexec {shlex.quote(python_executable)} \"$@\"\n")
    _write_shim(shim_dir / "python3", f"#!/bin/sh\nexec {shlex.quote(python_executable)} \"$@\"\n")
    
    # pip shim：包含 ensurepip 自动安装逻辑
    quoted_python = shlex.quote(python_executable)
    pip_shim = (
        "#!/bin/sh\n"
        f"{quoted_python} - <<'PY' >/dev/null 2>&1\n"
        "import pathlib\n"
        "import sys\n"
        "import pip\n"
        "pip_path = pathlib.Path(pip.__file__).resolve()\n"
        "prefix = pathlib.Path(sys.prefix).resolve()\n"
        "raise SystemExit(0 if pip_path == prefix or prefix in pip_path.parents else 1)\n"
        "PY\n"
        "if [ $? -ne 0 ]; then\n"
        f"  {quoted_python} -m ensurepip --upgrade >/dev/null 2>&1 || exit $?\n"
        "fi\n"
        f"exec {quoted_python} -m pip \"$@\"\n"
    )
    _write_shim(shim_dir / "pip", pip_shim)
    _write_shim(shim_dir / "pip3", pip_shim)
    return shim_dir


def _write_shim(path: Path, content: str) -> None:
    """写入 shim 文件，如果内容已存在则跳过。

    将指定内容写入 shim 文件，如果文件已存在且内容相同则跳过写入操作。
    在 POSIX 系统上自动设置可执行权限。

    Args:
        path: shim 文件路径。
        content: 要写入的文件内容。

    Note:
        - 使用 UTF-8 编码写入，确保脚本内容正确
        - 如果文件已存在且内容相同，跳过写入（避免不必要的文件操作）
        - 在 POSIX 系统上设置 755 权限（所有者可读写执行，其他用户可读执行）
        - Windows 系统不需要设置权限（.cmd 文件默认可执行）
        - 使用 errors="replace" 处理读取时的编码错误
    """
    if not path.exists() or path.read_text(encoding="utf-8", errors="replace") != content:
        path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)


def _parse_env_file(path, base_env: dict[str, str]) -> dict[str, str]:
    """解析环境变量文件，支持变量展开和引号处理。

    读取并解析 .env 格式的环境变量文件，支持注释、export 前缀、引号包裹
    和变量引用展开。

    Args:
        path: 环境变量文件路径。
        base_env: 基础环境变量字典，用于变量引用展开。

    Returns:
        dict[str, str]: 解析后的环境变量字典。

    Note:
        - 支持的格式：
          * KEY=value
          * export KEY=value
          * KEY="value with spaces"
          * KEY='value with spaces'
          * KEY=$OTHER_VAR
          * KEY=${OTHER_VAR}
        - 忽略空行和以 # 开头的注释行
        - 变量名必须符合 [A-Za-z_][A-Za-z0-9_]* 格式
        - 变量值支持引用已定义的环境变量（包括基础环境变量和已解析的变量）
        - 使用 _unquote_env_value 去除引号
        - 使用 _expand_env_value 展开变量引用
    """
    parsed: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        # 跳过空行和注释
        if not line or line.startswith("#"):
            continue
        # 去除 export 前缀
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        # 检查是否包含等号
        if "=" not in line:
            continue
        # 解析键值对
        key, value = line.split("=", 1)
        key = key.strip()
        # 验证变量名格式
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        # 处理变量值：去除引号并展开变量引用
        parsed[key] = _expand_env_value(_unquote_env_value(value.strip()), {**base_env, **parsed})
    return parsed


def _unquote_env_value(value: str) -> str:
    """去除环境变量值的引号包裹。

    如果环境变量值被单引号或双引号包裹，则去除引号。支持处理包含空格和特殊字符的值。

    Args:
        value: 可能包含引号的环境变量值。

    Returns:
        str: 去除引号后的值。

    Note:
        - 仅去除首尾匹配的引号对（单引号或双引号）
        - 如果值长度小于2，直接返回原值
        - 如果首尾字符不匹配，返回原值
        - 常见用法：
          * "hello world" -> hello world
          * 'hello world' -> hello world
          * hello world -> hello world（无变化）
    """
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _expand_env_value(value: str, env: dict[str, str]) -> str:
    """展开环境变量值中的变量引用。

    将环境变量值中的 $VAR 或 ${VAR} 格式的引用替换为实际的环境变量值。
    支持带花括号和不带花括号两种语法。

    Args:
        value: 可能包含变量引用的环境变量值。
        env: 环境变量字典，用于查找引用的变量值。

    Returns:
        str: 展开变量引用后的值。

    Note:
        - 支持两种变量引用格式：
          * $VAR - 不带花括号的简单格式
          * ${VAR} - 带花括号的明确格式
        - 变量名必须符合 [A-Za-z_][A-Za-z0-9_]* 格式
        - 如果引用的变量不存在，替换为空字符串
        - 使用正则表达式进行匹配和替换
        - 常见用法：
          * $HOME -> /home/user
          * ${HOME}/bin -> /home/user/bin
          * $NONEXISTENT -> （空字符串）
    """
    def replace_var(match: re.Match[str]) -> str:
        # 提取变量名（优先使用花括号格式）
        name = match.group("braced") or match.group("plain") or ""
        return env.get(name, "")

    return re.sub(r"\$\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)\}|\$(?P<plain>[A-Za-z_][A-Za-z0-9_]*)", replace_var, value)


def _format_captured_output(state: RuntimeState, stdout: str, stderr: str, max_output_chars: int) -> dict[str, Any]:
    """格式化命令输出，处理过长输出的截断和日志保存。

    将命令的标准输出和标准错误输出格式化为字典，如果输出超过最大字符数限制，
    则截断输出并保存完整内容到日志文件。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        stdout: 标准输出内容。
        stderr: 标准错误输出内容。
        max_output_chars: 输出内容的最大字符数限制。

    Returns:
        dict[str, Any]: 包含以下字段的字典：
            - stdout (str): 标准输出内容（截断至 max_output_chars）
            - stderr (str): 标准错误输出内容（截断至 max_output_chars）
            - stdout_path (str): 完整标准输出日志文件路径（如果被截断）
            - stderr_path (str): 完整标准错误日志文件路径（如果被截断）
            - stdout_truncated (bool): 标准输出是否被截断
            - stderr_truncated (bool): 标准错误是否被截断

    Note：
        - 日志文件保存在 .nekoclaw/bash-outputs 目录下
        - 日志文件名使用时间戳（纳秒）确保唯一性
        - 使用 UTF-8 编码和 errors="replace" 策略写入日志
        - 截断后的输出长度不超过 max_output_chars
        - 返回的路径是相对于工作区的相对路径
    """
    output: dict[str, Any] = {}
    output_dir = state.workspace / ".nekoclaw" / "bash-outputs"
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # 处理标准输出
    if len(stdout) > max_output_chars:
        # 输出过长，保存完整内容到日志文件
        stdout_path = output_dir / f"stdout-{time.time_ns()}.log"
        stdout_path.write_text(stdout, encoding="utf-8", errors="replace")
        output["stdout_path"] = str(stdout_path.relative_to(state.workspace))
        output["stdout_truncated"] = True
    
    # 处理标准错误输出
    if len(stderr) > max_output_chars:
        # 输出过长，保存完整内容到日志文件
        stderr_path = output_dir / f"stderr-{time.time_ns()}.log"
        stderr_path.write_text(stderr, encoding="utf-8", errors="replace")
        output["stderr_path"] = str(stderr_path.relative_to(state.workspace))
        output["stderr_truncated"] = True
    
    # 截断输出并返回
    output["stdout"] = stdout[:max_output_chars]
    output["stderr"] = stderr[:max_output_chars]
    return output


def _run_background(
    state: RuntimeState,
    command: str,
    env: dict[str, str],
    approval: dict[str, Any] | None,
) -> dict[str, Any]:
    """在后台运行命令，避免阻塞主进程。

    启动命令的后台进程，将标准输出和标准错误重定向到日志文件。
    适用于长时间运行的服务器、守护进程等任务。

    Args:
        state: 运行时状态对象，包含工作区路径信息。
        command: 要执行的命令字符串。
        env: 环境变量字典。
        approval: 审批信息字典（如果有的话）。

    Returns:
        dict[str, Any]: 包含以下字段的字典：
            - ok (bool): 始终为 True（后台启动成功）
            - timed_out (bool): 始终为 False（后台运行不超时）
            - command (str): 执行的命令
            - background (bool): 始终为 True
            - pid (int): 后台进程 ID
            - exit_code (int | None): 始终为 None（后台运行不等待完成）
            - stdout (str): 始终为空字符串（输出重定向到文件）
            - stderr (str): 始终为空字符串（输出重定向到文件）
            - stdout_path (str): 标准输出日志文件路径（相对于工作区）
            - stderr_path (str): 标准错误日志文件路径（相对于工作区）
            - duration_ms (int): 始终为 0（后台运行不计时）

    Note：
        - 日志文件保存在 .nekoclaw/background 目录下
        - 日志文件名使用时间戳（纳秒）确保唯一性
        - 在 POSIX 系统上使用 start_new_session=True 创建新会话，避免信号传播
        - Windows 系统不支持 start_new_session
        - 标准输入重定向到 DEVNULL，防止后台进程等待输入
        - 返回的路径是相对于工作区的相对路径
        - 审批信息会被合并到返回结果中
    """
    # 创建输出目录
    output_dir = state.workspace / ".nekoclaw" / "background"
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # 生成唯一的日志文件名
    stamp = time.time_ns()
    stdout_path = output_dir / f"job-{stamp}.out"
    stderr_path = output_dir / f"job-{stamp}.err"
    
    # 打开日志文件句柄
    stdout_handle = stdout_path.open("wb")
    stderr_handle = stderr_path.open("wb")
    
    try:
        # 启动后台进程
        process = subprocess.Popen(
            command,
            cwd=state.workspace,
            shell=True,
            stdout=stdout_handle,
            stderr=stderr_handle,
            stdin=subprocess.DEVNULL,
            env=env,
            start_new_session=(os.name != "nt"),
        )
    finally:
        # 确保文件句柄被关闭
        stdout_handle.close()
        stderr_handle.close()
    
    # 返回后台运行结果
    return {
        "ok": True,
        "timed_out": False,
        "command": command,
        "background": True,
        "pid": process.pid,
        "exit_code": None,
        "stdout": "",
        "stderr": "",
        "stdout_path": str(stdout_path.relative_to(state.workspace)),
        "stderr_path": str(stderr_path.relative_to(state.workspace)),
        "duration_ms": 0,
        **(approval or {}),
    }
