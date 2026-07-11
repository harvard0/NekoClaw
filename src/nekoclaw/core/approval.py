from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import uuid4


VALID_APPROVAL_MODES = {"inline", "auto", "deny"}


@dataclass(frozen=True)
class ApprovalRequest:
    """审批请求数据类，包含命令、风险原因和工具名称。"""
    id: str
    command: str
    risk_reason: str
    tool_name: str = "BashTool"


@dataclass(frozen=True)
class ApprovalDecision:
    """审批决策数据类，包含审批结果和原因。"""
    approved: bool
    reason: str = ""


# 需要用户审批的风险命令模式列表。
# 每个元素为 (正则表达式, 风险原因描述) 的元组。
# 正则表达式统一使用 (?:^|&&|\|\||;) 前缀，确保只匹配命令起始位置或链式连接符后的命令，
# 避免误匹配出现在字符串参数或注释中的关键词。
RISK_PATTERNS = [
    # Python 包安装：pip install / python -m pip install，可能修改项目依赖
    (r"(?:^|&&|\|\||;)\s*(?:python\s+-m\s+)?pip\s+install\b", "Python package installation"),
    # uv 依赖添加：uv add，修改 pyproject.toml 中的项目依赖
    (r"(?:^|&&|\|\||;)\s*uv\s+add\b", "Project dependency change with uv add"),
    # uv 依赖同步：uv sync，根据锁文件同步安装所有依赖
    (r"(?:^|&&|\|\||;)\s*uv\s+sync\b", "Dependency synchronization with uv sync"),
    # uv 包安装：uv pip install，使用 uv 的 pip 兼容接口安装包
    (r"(?:^|&&|\|\||;)\s*uv\s+pip\s+install\b", "Python package installation with uv pip"),
    # Node.js 包安装：npm install，修改 node_modules 和 package.json
    (r"(?:^|&&|\|\||;)\s*npm\s+install\b", "Node package installation"),
    # pnpm 包安装：pnpm install，修改 node_modules 和 pnpm-lock.yaml
    (r"(?:^|&&|\|\||;)\s*pnpm\s+install\b", "Node package installation"),
    # Yarn 包安装/添加：yarn install 或 yarn add，修改 node_modules 和 yarn.lock
    (r"(?:^|&&|\|\||;)\s*yarn\s+(?:install\b|add\b)", "Node package installation"),
    # 网络下载命令：curl / wget，可能从远程下载并执行内容
    (r"(?:^|&&|\|\||;)\s*(?:curl|wget)\b", "Network download command"),
    # 长时间运行的开发服务器：uvicorn（ASGI 服务器），会长期占用终端
    (r"(?:^|&&|\|\||;)\s*uvicorn\b", "Long-running development server"),
    # 长时间运行的开发服务器：python -m http.server（内置 HTTP 服务器），会长期占用终端
    (r"(?:^|&&|\|\||;)\s*python\s+-m\s+http\.server\b", "Long-running development server"),
]


def normalize_approval_mode(mode: str | None) -> str:
    """将审批模式字符串归一化为小写并验证是否有效。"""
    normalized = (mode or "inline").strip().lower()
    return normalized if normalized in VALID_APPROVAL_MODES else "inline"


def classify_command_risk(command: str) -> str | None:
    """根据命令内容分类风险等级。"""
    for pattern, reason in RISK_PATTERNS:
        if re.search(pattern, command, flags=re.IGNORECASE):
            return reason
    return None


def make_approval_request(command: str, risk_reason: str) -> ApprovalRequest:
    """创建审批请求。"""
    return ApprovalRequest(id=f"approval-{uuid4().hex[:8]}", command=command, risk_reason=risk_reason)
