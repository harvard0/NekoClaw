"""NekoClaw 网络搜索工具模块。

本模块实现了 NekoClaw 系统中的网络搜索功能，基于 Tavily API 提供实时网络信息检索能力。

主要功能：
1. 网络搜索：使用 Tavily API 执行网络搜索，获取相关网页信息
2. 结果结构化：将搜索结果转换为统一的结构化格式，包含标题、URL、内容和评分
3. 答案提取：支持 Tavily 的智能答案生成功能，提供直接的问题解答
4. 参数验证：对搜索参数进行验证和规范化，确保 API 调用的稳定性
5. 错误处理：优雅处理 API 调用失败、依赖缺失等异常情况

设计特点：
- 使用 dotenv 加载环境变量，支持 .env 文件配置 API 密钥
- 延迟导入 tavily 库，避免在未安装时影响其他功能
- 结果内容截断到 1200 字符，避免输出过长
- 支持字符串类型的布尔值输入，提高接口兼容性
- 返回统一的结果格式，便于上层逻辑处理
"""
from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from langchain_core.tools import StructuredTool


def web_search(
    query: str,
    max_results: int | str = 5,
    include_answer: bool | str = True,
) -> dict[str, Any]:
    """使用 Tavily API 执行网络搜索。

    这是网络搜索工具的核心函数，通过 Tavily API 搜索互联网内容，
    返回结构化的搜索结果，包括网页标题、URL、内容摘要和相关性评分。

    Args:
        query (str): 搜索查询词，支持自然语言描述
        max_results (int | str, optional): 最大返回结果数，范围 1-10。默认为 5
        include_answer (bool | str, optional): 是否包含 Tavily 的智能答案。默认为 True

    Returns:
        dict[str, Any]: 搜索结果字典，包含以下字段：
            - ok (bool): 操作是否成功
            - query (str): 原始搜索查询词
            - answer (str): Tavily 生成的智能答案（如果启用）
            - results (list): 搜索结果列表，每项包含 title、url、content、score
            - error (str): 仅在失败时存在，描述错误信息

    Note:
        - 需要在 .env 文件中配置 TAVILY_API_KEY 环境变量
        - 需要安装 tavily-python 依赖包：pip install tavily-python
        - max_results 支持字符串类型的数字输入，会自动转换为整数
        - 结果内容会被截断到 1200 字符，避免输出过长
        - 使用 "basic" 搜索深度，平衡速度和结果质量
    """
    # 加载 .env 文件中的环境变量
    load_dotenv()
    # 获取 Tavily API 密钥
    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        return {"ok": False, "error": "missing required .env setting: TAVILY_API_KEY"}

    # 延迟导入 tavily 库，避免在未安装时影响其他功能
    try:
        from tavily import TavilyClient
    except ImportError as exc:
        return {"ok": False, "error": f"tavily-python is not installed: {exc}"}

    # 验证并转换 max_results 参数
    try:
        max_value = int(max_results)
    except (TypeError, ValueError):
        max_value = 5
    # 限制结果数在 1-10 范围内
    max_value = max(1, min(max_value, 10))
    # 转换 include_answer 参数为布尔值
    answer_value = _coerce_bool(include_answer)

    # 执行 Tavily API 搜索
    try:
        client = TavilyClient(api_key=api_key)
        response = client.search(
            query=query,
            search_depth="basic",
            max_results=max_value,
            include_answer=answer_value,
        )
    except Exception as exc:
        return {"ok": False, "query": query, "error": f"{type(exc).__name__}: {exc}"}

    # 处理搜索结果，转换为统一格式
    results = []
    for item in response.get("results", []) or []:
        results.append(
            {
                "title": str(item.get("title", "")),
                "url": str(item.get("url", "")),
                "content": str(item.get("content", ""))[:1200],  # 截断内容到 1200 字符
                "score": item.get("score"),
            }
        )

    # 返回结构化的搜索结果
    return {
        "ok": True,
        "query": query,
        "answer": response.get("answer") or "",
        "results": results,
    }


def build_web_search_tool() -> StructuredTool:
    """构建网络搜索工具的 StructuredTool 实例。

    创建一个 LangChain StructuredTool 对象，封装 web_search 函数，
    使其可以被 LangChain 框架调用。

    Returns:
        StructuredTool: 网络搜索工具实例，包含名称、函数和描述信息

    Note:
        - 工具名称为 "WebSearchTool"，用于 LLM 识别和调用
        - 描述信息包含参数说明和返回值格式，帮助 LLM 理解工具功能
        - 该工具通常在只读模式下使用，用于获取外部信息
    """
    return StructuredTool.from_function(
        name="WebSearchTool",
        func=web_search,
        description=(
            "Search the web with Tavily. Args: query, optional max_results, optional include_answer. "
            "Returns answer and result sources with title, url, content, and score."
        ),
    )


def _coerce_bool(value: bool | str) -> bool:
    """将各种类型的值转换为布尔值。

    支持布尔值、字符串等多种输入类型，提供灵活的参数转换能力。
    用于处理来自 LLM 或用户输入的布尔参数。

    Args:
        value (bool | str): 要转换的值，支持布尔值和字符串类型

    Returns:
        bool: 转换后的布尔值

    Note:
        - 布尔值直接返回
        - 字符串 "false"、"0"、"no"、"off"（不区分大小写）返回 False
        - 其他所有字符串返回 True
        - 空字符串也会返回 True（因为不在排除列表中）
    """
    # 如果已经是布尔值，直接返回
    if isinstance(value, bool):
        return value
    # 字符串转换：检查是否在 false 值列表中
    return str(value).strip().lower() not in {"false", "0", "no", "off"}
