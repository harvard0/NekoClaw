"""搜索代理模块。

本模块实现了 NekoClaw 系统中的搜索代理（searchAgent），负责根据 planner 的指令
执行网络搜索任务。主要功能包括：
1. 执行网络搜索，获取相关信息和源 URL
2. 解析搜索结果，提取答案和来源
3. 生成搜索摘要，整合多次搜索的结果
4. 支持多轮搜索循环，最多执行 4 轮搜索

设计特点：
- 基于 LangChain 的工具调用机制，使用 web_search_tool 执行搜索
- 支持流式输出，通过 writer 回调发送实时事件
- 自动去重搜索结果，避免重复的源 URL
- 包含搜索结果的解析和标准化处理
"""

from __future__ import annotations

import json
from typing import Any, Callable

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from nekoclaw.graph.state import NekoGraphState
from nekoclaw.prompts.stage3 import SEARCH_AGENT_PROMPT
from nekoclaw.providers.openai_provider import create_model
from nekoclaw.tools.web_search_tool import build_web_search_tool


Writer = Callable[[dict[str, Any]], None]


def run_search_agent(
    state: NekoGraphState,
    instruction: str,
    *,
    writer: Writer | None = None,
    max_loops: int = 4,
) -> dict[str, Any]:
    """运行搜索代理。

    根据 planner 的指令执行网络搜索任务，支持多轮搜索循环。代理会：
    1. 构建包含任务和指令的搜索查询
    2. 执行最多 max_loops 轮网络搜索
    3. 实时通过 writer 发送搜索工具调用和结果事件
    4. 收集和整合搜索结果，生成摘要

    Args:
        state: 图状态对象，包含任务信息、研究笔记等
        instruction: planner 提供的搜索指令
        writer: 事件写入回调函数，用于流式输出，默认为空操作
        max_loops: 最大搜索循环次数，默认为 4

    Returns:
        dict: 包含以下键值：
            - ok (bool): 执行是否成功
            - summary (str): 搜索结果摘要
            - queries (list): 执行的搜索查询列表
            - sources (list): 去重后的来源信息列表
            - messages (list): 产生的所有消息
            - tool_events (list): 工具调用事件列表

    Note:
        - 代理使用 web_search_tool 执行网络搜索
        - 每次搜索都会通过 writer 发送实时事件
        - 搜索结果会自动去重，避免重复的源 URL
        - 摘要优先使用 AI 的最后输出，如果没有则使用所有答案的组合
    """
    writer = writer or (lambda _: None)
    model = create_model()
    # 绑定网络搜索工具
    search_agent = model.bind_tools([build_web_search_tool()])
    # 构建初始消息序列
    messages = [
        SystemMessage(content=SEARCH_AGENT_PROMPT),
        HumanMessage(
            content=(
                f"Task: {state['task']}\n\n"
                f"Planner instruction:\n{instruction}\n\n"
                f"Existing research notes:\n{state.get('research_notes', '')}\n\n"
                "Search as needed and finish with a concise research summary plus source URLs."
            )
        ),
    ]

    # 初始化搜索结果容器
    produced_messages: list[Any] = []
    queries: list[str] = []
    sources: list[dict[str, Any]] = []
    answers: list[str] = []
    tool_events: list[dict[str, Any]] = []

    # 搜索循环：最多执行 max_loops 轮搜索
    for _ in range(max_loops):
        response = search_agent.invoke(messages)
        produced_messages.append(response)
        messages.append(response)
        tool_calls = getattr(response, "tool_calls", None) or []
        if not tool_calls:
            break
        # 执行每个搜索工具调用
        for call in tool_calls:
            args = call.get("args") or {}
            query = str(args.get("query", ""))
            
            # 记录搜索查询
            if query:
                queries.append(query)
            writer({"type": "tool_call", "node": "searchAgent", "name": call.get("name"), "args": args})
            
            # 执行搜索工具调用
            tool_result = _execute_search_tool(call)
            
            # 记录工具调用事件
            event = _tool_result_event(tool_result)
            tool_events.append(event)
            writer(event)
            
            # 解析搜索结果，提取答案和来源
            parsed = _parse_tool_content(tool_result.content)
            if isinstance(parsed, dict):
                if parsed.get("answer"):
                    answers.append(str(parsed["answer"]))
                for item in parsed.get("results", []) or []:
                    if isinstance(item, dict):
                        sources.append(item)
                writer(
                    {
                        "type": "search_results",
                        "query": parsed.get("query", query),
                        "answer": parsed.get("answer", ""),
                        "sources": parsed.get("results", []),
                    }
                )
            produced_messages.append(tool_result)
            messages.append(tool_result)

    # 生成摘要：优先使用 AI 的最后输出，如果没有则使用所有答案的组合
    summary = _last_ai_content(produced_messages) or "\n".join(answers)
    result = {
        "ok": True,
        "summary": summary,
        "queries": queries,
        "sources": _dedupe_sources(sources),
        "messages": produced_messages,
        "tool_events": tool_events,
    }
    # 发送搜索摘要事件
    writer(
        {
            "type": "search_summary",
            "summary": result["summary"],
            "queries": result["queries"],
            "sources": result["sources"],
        }
    )
    return result


def _execute_search_tool(call: dict[str, Any]) -> ToolMessage:
    """执行搜索工具调用。

    根据工具调用信息执行网络搜索，并返回标准化的工具消息。

    Args:
        call: 工具调用信息字典，包含 name、args、id 等字段

    Returns:
        ToolMessage: 工具执行结果消息，包含 JSON 格式的结果内容

    Note:
        - 如果工具名称不匹配，返回错误信息
        - 工具执行异常会被捕获并返回错误信息
        - 结果以 JSON 格式存储在 ToolMessage 中
    """
    tool = build_web_search_tool()
    name = call.get("name", "")
    args = call.get("args") or {}
    # 验证工具名称是否匹配
    if name != tool.name:
        result = {"ok": False, "error": f"unknown tool: {name}"}
    else:
        try:
            # 执行网络搜索
            result = tool.invoke(args)
        except Exception as exc:
            # 捕获并记录工具执行异常
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return ToolMessage(
        content=json.dumps(result, ensure_ascii=False),
        name=name,
        tool_call_id=call.get("id") or f"{name}-call",
    )


def _tool_result_event(tool_message: ToolMessage) -> dict[str, Any]:
    """生成搜索工具结果事件。

    将搜索工具执行结果转换为标准的事件格式，用于流式输出。

    Args:
        tool_message: 工具执行结果消息

    Returns:
        dict: 包含以下键值的事件字典：
            - type (str): 事件类型，固定为 "tool_result"
            - node (str): 节点名称，固定为 "searchAgent"
            - name (str): 工具名称
            - result: 解析后的工具结果（可能是字典或原始内容）

    Note:
        - 使用 _parse_tool_content 解析 JSON 格式的结果
    """
    parsed = _parse_tool_content(tool_message.content)
    return {"type": "tool_result", "node": "searchAgent", "name": tool_message.name, "result": parsed}


def _parse_tool_content(content: Any) -> Any:
    """解析工具内容。

    尝试将工具内容解析为 JSON 格式，如果解析失败则返回原始内容。

    Args:
        content: 工具内容，通常是 JSON 字符串

    Returns:
        Any: 解析后的 JSON 对象（字典或列表），如果解析失败则返回原始内容

    Note:
        - 用于处理工具执行结果的 JSON 解析
        - 如果内容不是有效的 JSON，返回原始内容
    """
    try:
        return json.loads(str(content))
    except json.JSONDecodeError:
        return content


def _dedupe_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """去重搜索来源。

    根据 URL 去重搜索结果来源，避免重复的源 URL。

    Args:
        sources: 搜索来源列表，每个来源是一个包含 url 字段的字典

    Returns:
        list: 去重后的搜索来源列表

    Note:
        - 使用 set 跟踪已见的 URL，确保高效去重
        - 保留第一个出现的来源，跳过后续重复的
    """
    seen: set[str] = set()
    deduped = []
    for source in sources:
        url = str(source.get("url", ""))
        if not url or url in seen:
            continue
        seen.add(url)
        deduped.append(source)
    return deduped


def _last_ai_content(messages: list[Any]) -> str:
    """提取消息列表中最后一个 AI 消息的内容。

    从消息列表末尾向前查找，返回最后一个非工具消息的内容。

    Args:
        messages: 消息列表

    Returns:
        str: 最后一个 AI 消息的内容，如果没有找到则返回空字符串

    Note:
        - 跳过 ToolMessage 类型的消息，只关注 AI 的文本输出
        - 从列表末尾开始查找，确保返回最新的消息
    """
    for message in reversed(messages):
        if isinstance(message, ToolMessage):
            continue
        content = getattr(message, "content", "")
        if content:
            return str(content)
    return ""
