"""图节点实现模块。

本模块实现了 NekoClaw 工作流中所有图节点（node）的业务逻辑。
每个节点负责工作流中的特定阶段，通过 LangGraph 的 StateGraph 机制协作完成任务。

主要节点：
- intent_router_node: 意图路由，判断用户输入是聊天还是工作流任务
- chat_responder_node: 轻量聊天响应，处理简单对话
- planner_node: 规划节点，任务分解和计划制定
- verifier_node: 验证节点，检查任务完成情况
- context_monitor_node: 上下文监控，检测 token 使用量
- context_compressor_node: 上下文压缩，当 token 超限时压缩历史
- final_node: 终结节点，生成最终结果

辅助函数：
- 工具执行：_execute_planner_tool, _execute_read_only_tool
- 上下文管理：estimate_context_tokens, _compress_context_with_model
- 数据处理：_extract_json, _normalize_checks, _dedupe_sources
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.config import get_stream_writer
from langgraph.graph.message import REMOVE_ALL_MESSAGES

from nekoclaw.agents.code_agent import run_code_agent
from nekoclaw.agents.search_agent import run_search_agent
from nekoclaw.mcp.tools import build_mcp_tools
from nekoclaw.skills.injector import build_skill_load_tool, inject_skills_into_state_prompt
from nekoclaw.graph.memory import (
    build_layered_memory,
    format_layered_memory_for_prompt,
    memory_event,
    persist_history_summary,
)
from nekoclaw.graph.state import NekoGraphState, TodoItem, VerificationCheck
from nekoclaw.prompts.stage3 import PLANNER_PROMPT, VERIFIER_PROMPT
from nekoclaw.prompts.stage4 import CONTEXT_COMPRESSION_PROMPT, FINAL_SUMMARY_PROMPT
from nekoclaw.providers.openai_provider import create_model
from nekoclaw.tools import build_read_only_tools
from nekoclaw.tools.todo_tool import persist_todos, write_todos

# 默认上下文 token 限制，可通过环境变量 CONTEXT_TOKEN_LIMIT 覆盖
DEFAULT_CONTEXT_TOKEN_LIMIT = 400000

# Aemeath 任务专用配置：用于测试的示例任务
# 当用户请求创建鸣潮爱弥斯角色页面时，使用这些预设配置
AEMEATH_TODOS = [
    "Research Aemeath and collect reliable source links.",
    "Create aemeath_profile.html with a polished character introduction.",
    "Include at least two source links in the HTML.",
    "Run non-interactive checks for the generated HTML file.",
]

AEMEATH_CRITERIA = [
    "aemeath_profile.html exists in the workspace.",
    "The page mentions 爱弥斯 and 鸣潮.",
    "The page introduces identity, traits, abilities, and story role.",
    "The page includes at least two source links.",
]

AEMEATH_COMMANDS = [
    "python -c \"from pathlib import Path; p=Path('aemeath_profile.html'); s=p.read_text(encoding='utf-8'); assert '爱弥斯' in s and '鸣潮' in s; assert s.lower().count('http') >= 2; print('aemeath html ok')\"",
]

# 默认待办事项模板：用于非特定任务的通用计划
DEFAULT_TODOS = [
    "Clarify the deliverable and acceptance criteria.",
    "Delegate specialist work needed for the task.",
    "Verify the generated result.",
]

# 意图路由提示词：指导 LLM 分类用户输入
# 路由类型：chat（聊天）或 workflow（工作流）
INTENT_ROUTER_PROMPT = """You are the intent router for NekoClaw.

Classify the user's latest input into exactly one route:

- chat: greetings, thanks, identity/help questions, ordinary conceptual Q&A, or conversational messages that do not need workspace access.
- workflow: any request that needs creating/editing/reading files, running commands, installing packages, searching the web, checking the current project, verifying a result, or producing a concrete deliverable.

When session context is provided, use it only to understand whether the latest
input is a continuation of prior coding work. A short follow-up like "继续",
"修一下", or "运行测试" should be workflow if it refers to prior workspace work.

Return only JSON with this shape:
{"route":"chat"|"workflow","reason":"brief reason","confidence":0.0}

If uncertain, choose workflow.
"""

# 聊天响应提示词：指导轻量聊天节点的行为
# 限制：不能声称访问了文件系统或执行了命令
CHAT_RESPONDER_PROMPT = """You are NekoClaw's lightweight chat node.

Answer the user directly and concisely. Do not claim that you read files,
searched the web, ran commands, edited files, or inspected the workspace.
If the user asks for work requiring tools or project context, say that it
should be handled by the workflow route.

If session context is provided, you may use the recent conversation summary to
answer conversational follow-ups, but do not invent workspace facts.
"""


def intent_router_node(state: NekoGraphState) -> dict[str, Any]:
    """意图路由节点：判断用户输入是聊天还是工作流任务。

    使用 LLM 分析用户输入，返回路由决策。当置信度低于 0.55 时，
    默认路由到工作流模式，确保任务不会被错误地当作聊天处理。

    Args:
        state: 当前图状态，包含 task（用户输入）和 session_context（会话上下文）。

    Returns:
        包含以下字段的字典：
        - intent_route: 路由结果，"chat" 或 "workflow"
        - intent_reason: 路由原因说明
        - intent_confidence: 路由置信度（0.0-1.0）

    Note:
        路由决策会通过 writer 发送流式事件，便于前端实时显示。
        置信度阈值 0.55 是经验值，平衡了准确性和召回率。
    """
    writer = _get_writer()
    route = "workflow"
    reason = "router fallback: default to workflow"
    confidence = 0.0
    try:
        response = create_model().invoke(
            [
                SystemMessage(content=INTENT_ROUTER_PROMPT),
                HumanMessage(content=_router_input(state)),
            ]
        )
        parsed = _extract_json(str(response.content)) or {}
        candidate = str(parsed.get("route", "")).strip().lower()
        parsed_confidence = _coerce_confidence(parsed.get("confidence"))
        # 置信度阈值检查：只有高置信度的路由结果才会被采纳
        if candidate in {"chat", "workflow"} and parsed_confidence >= 0.55:
            route = candidate
            confidence = parsed_confidence
            reason = str(parsed.get("reason") or "")
        else:
            reason = str(parsed.get("reason") or "router returned low-confidence or invalid route")
            confidence = parsed_confidence
    except Exception as exc:
        reason = f"router error: {type(exc).__name__}: {exc}"

    # 发送意图决策事件到流式输出
    event = {
        "type": "intent_decision",
        "route": route,
        "reason": reason,
        "confidence": confidence,
    }
    writer(event)
    return {
        "intent_route": route,
        "intent_reason": reason,
        "intent_confidence": confidence,
    }


def intent_route_fn(state: NekoGraphState) -> str:
    """意图路由函数：根据意图路由结果决定下一个节点。

    Args:
        state: 当前图状态，包含 intent_route 字段。

    Returns:
        下一个节点名称：
        - "chat_responder": 当意图为聊天时
        - "planner": 当意图为工作流时（由外部处理）
    """
    return "chat_responder" if state.get("intent_route") == "chat" else "planner"


def chat_responder_node(state: NekoGraphState) -> dict[str, Any]:
    """轻量聊天响应节点：处理简单的对话交互。

    使用 LLM 生成聊天回复，不访问文件系统或执行命令。
    适用于问候、帮助查询、概念性问答等场景。

    Args:
        state: 当前图状态，包含 task（用户输入）和 session_context（会话上下文）。

    Returns:
        包含以下字段的字典：
        - chat_response: 聊天回复文本
        - final_answer: 最终答案（与 chat_response 相同）

    Note:
        当 LLM 调用失败时，会返回友好的错误提示。
        空回复会被替换为默认的引导文本。
    """
    writer = _get_writer()
    try:
        response = create_model().invoke(
            [
                SystemMessage(content=CHAT_RESPONDER_PROMPT),
                HumanMessage(content=_chat_input(state)),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
    except Exception as exc:
        text = f"这是轻量聊天分支，但模型回复暂不可用：{type(exc).__name__}: {exc}"
    # 空回复处理：提供默认引导
    if not text:
        text = "我在。你可以继续提问，或者直接描述一个需要我完成的任务。"
    # 发送聊天响应事件到流式输出
    event = {
        "type": "chat_response",
        "mode": "lightweight",
        "reason": state.get("intent_reason", ""),
        "response": text,
    }
    writer(event)
    return {"chat_response": text, "final_answer": text}


def planner_node(state: NekoGraphState) -> dict[str, Any]:
    """规划节点：任务分解和计划制定。

    核心职责：
    1. 如果没有现有计划，创建默认计划
    2. 构建分层记忆，为 LLM 提供完整上下文
    3. 使用 LLM 和工具调用进行任务规划
    4. 支持调用搜索智能体和代码智能体执行子任务

    工具调用循环：
    - 最多执行 8 轮工具调用
    - 支持的工具：TodoWriteTool（更新计划）、CallSearchAgentTool（搜索）、CallCodeAgentTool（编码）
    - 每轮工具调用后，将结果反馈给 LLM 继续规划

    Args:
        state: 当前图状态，包含任务描述、现有计划、智能体状态等。

    Returns:
        包含以下字段的字典：
        - plan_summary: 计划摘要
        - todos: 更新后的待办事项列表
        - acceptance_criteria: 验收标准
        - verification_commands: 验证命令
        - research_notes: 研究笔记
        - sources: 来源列表
        - agent_handoffs: 智能体交接记录
        - code_agent_summary: 代码智能体摘要
        - last_actor_summary: 最后执行者摘要
        - messages: 产生的消息列表
        - memory_snapshot: 最终记忆快照
        - history_summary: 历史摘要
        - metadata: 元数据
        - context_next_node: 下一个节点（"verifier"）

    Note:
        计划状态会被持久化到工作区的 TODO.md 文件，
        支持跨会话的计划恢复。
    """
    writer = _get_writer()
    # 浅拷贝当前状态，避免直接修改输入参数
    working_state: NekoGraphState = {**state}

    # 如果没有现有计划，创建默认计划并持久化
    if not working_state.get("todos"):
        _apply_plan(working_state, _default_plan(working_state["task"]))
        persist_todos(
            working_state["runtime"],
            working_state.get("todos", []),
            working_state.get("acceptance_criteria", []),
            working_state.get("verification_commands", []),
            working_state.get("plan_summary", ""),
        )

    # 构建分层记忆并发送记忆事件
    memory = build_layered_memory(working_state, node="planner")
    writer(memory_event(memory, node="planner"))

    # 创建带工具的 LLM 模型
    model = create_model()
    planner_tools = _build_planner_tools(working_state, writer)
    planner = model.bind_tools(planner_tools)
    planner_tools_dict = {tool.name: tool for tool in planner_tools}

    # 注入匹配的 Skill 指令到系统提示词
    planner_prompt = inject_skills_into_state_prompt(working_state, PLANNER_PROMPT)

    # 注入 MCP 工具目录，让 planner 知道有哪些外部工具可用
    runtime = working_state.get("runtime")
    if runtime and runtime.mcp_manager:
        mcp_tools = build_mcp_tools(runtime.mcp_manager)
        if mcp_tools:
            mcp_catalog = "\n\n## Available MCP Tools\n"
            mcp_catalog += "These external tools are available to codeAgent via MCP:\n"
            for tool in mcp_tools:
                first_line = tool.description.split("\n")[0]
                mcp_catalog += f"- **{tool.name}**: {first_line}\n"
            planner_prompt = planner_prompt + mcp_catalog

    messages: list[Any] = [
        SystemMessage(content=planner_prompt),
        HumanMessage(content=_planner_input(working_state, memory)),
    ]
    produced_messages: list[Any] = []

    # 发送计划快照事件
    writer(
        {
            "type": "plan_snapshot",
            "node": "planner",
            "plan_summary": working_state.get("plan_summary", ""),
            "todos": working_state.get("todos", []),
            "verification_commands": working_state.get("verification_commands", []),
            "attempts": working_state.get("attempts", 0),
        }
    )

    # 工具调用循环：最多 8 轮
    for _ in range(8):
        response = planner.invoke(messages)
        produced_messages.append(response)
        messages.append(response)
        tool_calls = getattr(response, "tool_calls", None) or []
        # 如果没有工具调用，结束循环
        if not tool_calls:
            break
        # 执行所有工具调用
        for call in tool_calls:
            tool_message = _execute_planner_tool(working_state, writer, call, planner_tools_dict)
            produced_messages.append(tool_message)
            messages.append(tool_message)
    else:
        # 循环正常结束（达到最大次数）
        produced_messages.append(AIMessage(content="planner stopped after the maximum supervisor tool loop count."))

    # 构建元数据和最终记忆
    metadata = dict(working_state.get("metadata", {}))
    metadata["planner_raw"] = _last_ai_content(produced_messages)
    final_memory = build_layered_memory(working_state, node="planner")
    return {
        "plan_summary": working_state.get("plan_summary", ""),
        "todos": working_state.get("todos", []),
        "acceptance_criteria": working_state.get("acceptance_criteria", []),
        "verification_commands": working_state.get("verification_commands", []),
        "research_notes": working_state.get("research_notes", ""),
        "sources": working_state.get("sources", []),
        "agent_handoffs": working_state.get("agent_handoffs", []),
        "code_agent_summary": working_state.get("code_agent_summary", ""),
        "last_actor_summary": working_state.get("code_agent_summary", ""),
        "messages": produced_messages,
        "memory_snapshot": final_memory,
        "history_summary": final_memory.get("history_summary_store", {}).get("history_summary", ""),
        "metadata": metadata,
        "context_next_node": "verifier",  # 规划完成后进入验证阶段
    }


def verifier_node(state: NekoGraphState) -> dict[str, Any]:
    """验证节点：检查任务完成情况。

    核心职责：
    1. 构建分层记忆，为验证提供上下文
    2. 使用 LLM 和只读工具检查工作区状态
    3. 解析验证结果，更新待办事项状态
    4. 决定下一步：通过则终结，失败则重新规划

    验证流程：
    1. 构建记忆快照并发送事件
    2. 使用只读工具（文件读取、命令执行）检查工作区
    3. LLM 分析工具结果，返回结构化验证报告
    4. 更新待办事项状态和错误信息

    Args:
        state: 当前图状态，包含任务、计划、验证命令等。

    Returns:
        包含以下字段的字典：
        - messages: 产生的消息列表
        - verification_results: 验证命令执行结果
        - verification_checks: 结构化验证检查列表
        - verifier_summary: 验证摘要
        - passed: 验证是否通过
        - attempts: 已尝试次数
        - last_error: 最后错误信息（验证失败时）
        - todos: 更新后的待办事项列表
        - memory_snapshot: 记忆快照
        - history_summary: 历史摘要
        - context_next_node: 下一个节点（"final" 或 "planner"）

    Note:
        验证器使用只读工具，不会修改工作区。
        验证结果会被格式化为错误信息，供规划器参考。
    """
    writer = _get_writer()
    # 构建分层记忆并发送事件
    memory = build_layered_memory(state, node="verifier")
    writer(memory_event(memory, node="verifier"))
    writer(
        {
            "type": "plan_snapshot",
            "node": "verifier",
            "plan_summary": state.get("plan_summary", ""),
            "todos": state.get("todos", []),
            "verification_commands": state.get("verification_commands", []),
        }
    )

    # 创建带只读工具的 LLM 模型
    model = create_model()
    read_only_tools = build_read_only_tools(state["runtime"])
    verifier = model.bind_tools(read_only_tools)
    read_only_tools_dict = {tool.name: tool for tool in read_only_tools}
    messages: list[Any] = [
        SystemMessage(content=VERIFIER_PROMPT),
        HumanMessage(content=_verifier_input(state, memory)),
    ]
    produced_messages: list[Any] = []
    tool_events: list[dict[str, Any]] = []

    # 工具调用循环：最多 8 轮
    for _ in range(8):
        response = verifier.invoke(messages)
        produced_messages.append(response)
        messages.append(response)
        tool_calls = getattr(response, "tool_calls", None) or []
        # 如果没有工具调用，结束循环
        if not tool_calls:
            break
        # 执行所有只读工具调用
        for call in tool_calls:
            writer({"type": "tool_call", "node": "verifier", "name": call.get("name"), "args": call.get("args", {})})
            tool_message = _execute_read_only_tool(state, call, read_only_tools_dict)
            event = _tool_result_event(tool_message, node="verifier")
            tool_events.append(event)
            writer(event)
            produced_messages.append(tool_message)
            messages.append(tool_message)
    else:
        # 循环正常结束（达到最大次数），返回失败结果
        produced_messages.append(
            AIMessage(
                content=json.dumps(
                    {
                        "passed": False,
                        "reason": "Verifier stopped after the maximum tool loop count.",
                        "checks": [],
                        "recommended_next_instruction": "Inspect the workspace and complete the unfinished task.",
                    },
                    ensure_ascii=False,
                )
            )
        )

    # 解析验证结果 JSON
    parsed = _extract_json(_last_ai_content(produced_messages)) or {
        "passed": False,
        "reason": "Verifier did not return valid JSON.",
        "checks": [
            {
                "name": "verifier_json",
                "passed": False,
                "detail": _last_ai_content(produced_messages)[:800],
            }
        ],
        "recommended_next_instruction": "Return valid verifier JSON after inspecting the result.",
    }
    checks = _normalize_checks(parsed.get("checks"))
    passed = bool(parsed.get("passed"))
    reason = str(parsed.get("reason") or "")
    recommended = str(parsed.get("recommended_next_instruction") or "")
    attempts = state.get("attempts", 0) + 1
    todos = [dict(todo) for todo in state.get("todos", [])]

    # 如果验证通过，更新待办事项状态为已完成
    if passed:
        todos = [
            {
                **todo,
                "status": "completed" if todo.get("status") != "blocked" else todo.get("status", "blocked"),
                "note": todo.get("note") or "verified",
            }
            for todo in todos
        ]
        writer(
            {
                "type": "todo_update",
                "node": "verifier",
                "plan_summary": state.get("plan_summary", ""),
                "todos": todos,
                "verification_commands": state.get("verification_commands", []),
            }
        )
    # 验证失败时，格式化错误信息供规划器参考
    last_error = "" if passed else _format_verifier_error(reason, recommended, tool_events)

    return {
        "messages": produced_messages,
        "verification_results": _tool_events_to_verification_results(tool_events),
        "verification_checks": checks,
        "verifier_summary": reason,
        "passed": passed,
        "attempts": attempts,
        "last_error": last_error,
        "todos": todos,
        "memory_snapshot": memory,
        "history_summary": memory.get("history_summary_store", {}).get("history_summary", ""),
        "context_next_node": verifier_route({**state, "passed": passed, "attempts": attempts}),
    }


def context_monitor_node(state: NekoGraphState) -> dict[str, Any]:
    """上下文监控节点：检测 token 使用量，决定是否需要压缩。

    估算当前上下文的 token 数量，与限制进行比较，
    决定是否触发上下文压缩流程。

    Args:
        state: 当前图状态，包含消息历史和分层记忆。

    Returns:
        包含以下字段的字典：
        - context_token_count: 当前 token 数量
        - context_token_limit: token 限制
        - context_should_compress: 是否需要压缩
        - context_next_node: 下一个节点名称

    Note:
        token 估算使用模型的 tokenizer，失败时回退到字符数估算。
        压缩阈值为 token_limit，而非百分比，确保一致性。
    """
    writer = _get_writer()
    token_limit = get_context_token_limit()
    token_count = estimate_context_tokens(state)
    # 判断是否需要压缩：token 数量 >= 限制
    should_compress = token_count >= token_limit
    next_node = state.get("context_next_node") or "verifier"
    # 发送上下文监控事件
    event = {
        "type": "context_monitor",
        "token_count": token_count,
        "token_limit": token_limit,
        "should_compress": should_compress,
        "next_node": next_node,
        "message_count": len(state.get("messages", [])),
    }
    writer(event)
    return {
        "context_token_count": token_count,
        "context_token_limit": token_limit,
        "context_should_compress": should_compress,
        "context_next_node": next_node,
    }


def context_monitor_route(state: NekoGraphState) -> str:
    """上下文监控路由函数：根据监控结果决定下一步。

    Args:
        state: 当前图状态，包含 context_should_compress 和 context_next_node。

    Returns:
        下一个节点名称：
        - "context_compressor": 需要压缩时
        - context_next_node: 不需要压缩时（默认为 "verifier"）
    """
    if state.get("context_should_compress"):
        return "context_compressor"
    return state.get("context_next_node") or "verifier"


def context_compressor_node(state: NekoGraphState) -> dict[str, Any]:
    """上下文压缩节点：压缩消息历史，减少 token 使用。

    核心职责：
    1. 估算压缩前的 token 数量
    2. 使用 LLM 生成上下文摘要
    3. 替换消息历史为摘要消息
    4. 持久化历史摘要到文件
    5. 截断其他文本字段，进一步减少 token

    压缩策略：
    - 删除所有历史消息，替换为单条摘要消息
    - 摘要包含：任务、计划、验证状态、压缩事件等
    - 其他文本字段（研究笔记、错误信息等）也会被截断

    Args:
        state: 当前图状态，包含消息历史和分层记忆。

    Returns:
        包含以下字段的字典：
        - messages: 压缩后的消息列表（删除旧消息 + 新摘要）
        - context_summary: 上下文摘要
        - context_token_count: 压缩后的 token 数量
        - context_should_compress: 重置为 False
        - research_notes: 截断后的研究笔记
        - agent_handoffs: 裁剪后的交接记录
        - last_error: 截断后的错误信息
        - code_agent_summary: 截断后的代码智能体摘要
        - verifier_summary: 截断后的验证器摘要
        - memory_snapshot: 更新后的记忆快照
        - history_summary: 历史摘要
        - compression_events: 压缩事件历史

    Note:
        压缩是不可逆操作，原始消息会被永久删除。
        压缩事件会被记录，便于调试和审计。
    """
    writer = _get_writer()
    # 记录压缩前的状态
    before_tokens = state.get("context_token_count") or estimate_context_tokens(state)
    before_messages = list(state.get("messages", []))
    memory = build_layered_memory(state, node="context_compressor")
    writer(memory_event(memory, node="context_compressor"))

    # 使用 LLM 生成压缩摘要
    compressed = _compress_context_with_model(state)
    summary = _format_compressed_context(compressed, state)
    summary_message = AIMessage(content=summary)

    # 持久化历史摘要到文件
    persist_history_summary(state["runtime"], summary)

    # 构建压缩后的状态，截断其他文本字段
    post_state: NekoGraphState = {
        **state,
        "messages": [summary_message],
        "context_summary": summary,
        "history_summary": summary,
        "memory_snapshot": build_layered_memory(
            {**state, "context_summary": summary, "history_summary": summary},
            node="context_compressor",
        ),
        "research_notes": _short_text(state.get("research_notes", ""), 1200),
        "agent_handoffs": _trim_handoffs(state.get("agent_handoffs", [])),
        "last_error": _short_text(state.get("last_error", ""), 1600),
        "code_agent_summary": _short_text(state.get("code_agent_summary", ""), 1200),
        "verifier_summary": _short_text(state.get("verifier_summary", ""), 1200),
    } # type: ignore

    # 估算压缩后的 token 数量
    after_tokens = estimate_context_tokens(post_state)
    # 构建压缩事件记录
    compression_event = {
        "before_tokens": int(before_tokens),
        "after_tokens": int(after_tokens),
        "removed_messages": len(before_messages),
        "summary": _short_text(summary, 1200),
        "next_node": state.get("context_next_node", "verifier"),
    }
    events = list(state.get("compression_events", [])) + [compression_event]
    writer({"type": "context_compression", **compression_event})

    return {
        "messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), summary_message],  # 删除所有旧消息，添加摘要
        "context_summary": summary,
        "context_token_count": after_tokens,
        "context_should_compress": False,  # 重置压缩标志
        "research_notes": post_state.get("research_notes", ""),
        "agent_handoffs": post_state.get("agent_handoffs", []),
        "last_error": post_state.get("last_error", ""),
        "code_agent_summary": post_state.get("code_agent_summary", ""),
        "verifier_summary": post_state.get("verifier_summary", ""),
        "memory_snapshot": post_state.get("memory_snapshot", {}),
        "history_summary": summary,
        "compression_events": events,
    }


def context_compressor_route(state: NekoGraphState) -> str:
    """上下文压缩路由函数：压缩完成后进入下一个节点。

    Args:
        state: 当前图状态，包含 context_next_node。

    Returns:
        下一个节点名称（默认为 "verifier"）。
    """
    return state.get("context_next_node") or "verifier"


def verifier_route(state: NekoGraphState) -> str:
    """验证路由函数：根据验证结果决定下一步。

    Args:
        state: 当前图状态，包含 passed 和 attempts。

    Returns:
        下一个节点名称：
        - "final": 验证通过或达到最大尝试次数
        - "planner": 验证失败且未达到最大尝试次数
    """
    if state.get("passed"):
        return "final"
    # 达到最大尝试次数，强制终结
    if state.get("attempts", 0) >= state.get("max_attempts", 3):
        return "final"
    return "planner"


def final_node(state: NekoGraphState) -> dict[str, Any]:
    """终结节点：通过 LLM 生成自然语言结果总结。

    将工作流执行结果交给 LLM，生成自然语言总结。
    失败时回退到结构化报告，包括：
    - 状态（通过/失败）
    - 代码智能体摘要
    - 任务描述
    - 计划摘要
    - 待办事项
    - 验证检查结果
    - 研究来源
    - 压缩事件

    Args:
        state: 当前图状态，包含所有执行结果。

    Returns:
        包含 final_answer 和 result_summary 字段的字典。
    """
    writer = _get_writer()
    status = "PASSED" if state.get("passed") else "FAILED"
    task = state.get("task", "")
    plan_summary = state.get("plan_summary", "")
    code_summary = state.get("code_agent_summary") or state.get("last_actor_summary", "")
    verifier_summary = state.get("verifier_summary", "")
    # 格式化验证检查
    checks = "\n".join(
        f"- {check.get('name', 'check')}: {'PASS' if check.get('passed') else 'FAIL'} - {check.get('detail', '')}"
        for check in state.get("verification_checks", [])
    )
    # 格式化待办事项
    todos = "\n".join(
        f"- [{todo.get('status', '')}] {todo.get('content', '')}" for todo in state.get("todos", [])
    )
    # 格式化研究来源
    sources = "\n".join(
        f"- {s.get('title', '')}: {s.get('url', '')}" for s in state.get("sources", [])
    )
    # 构建 LLM 输入上下文
    context = (
        f"User task: {task}\n\n"
        f"Status: {status}\n\n"
        f"Plan: {plan_summary}\n\n"
        f"Todos:\n{todos}\n\n"
        f"Code agent summary:\n{code_summary}\n\n"
        f"Verifier summary:\n{verifier_summary}\n\n"
        f"Verification checks:\n{checks or '(none)'}\n\n"
        f"Research sources:\n{sources or '(none)'}"
    )
    # 调用 LLM 生成自然语言总结
    llm_summary = ""
    try:
        response = create_model().invoke([
            SystemMessage(content=FINAL_SUMMARY_PROMPT),
            HumanMessage(content=context),
        ])
        llm_summary = str(getattr(response, "content", "") or "").strip()
    except Exception as exc:
        writer({"type": "final_llm_error", "error": f"{type(exc).__name__}: {exc}"})
    # LLM 失败时回退到结构化报告
    if not llm_summary:
        compression_events = state.get("compression_events", [])
        compression_text = "(none)"
        if compression_events:
            latest = compression_events[-1]
            compression_text = (
                f"{len(compression_events)} compression(s); "
                f"latest {latest.get('before_tokens')} -> {latest.get('after_tokens')} tokens"
            )
        llm_summary = (
            f"[{status}] {code_summary or 'Workflow completed.'}\n\n"
            f"Plan: {plan_summary}\n\n"
            f"Todos:\n{todos}\n\n"
            f"Verifier: {verifier_summary}\nChecks:\n{checks or '(none)'}\n\n"
            f"Sources:\n{sources or '(none)'}\n\n"
            f"Compression: {compression_text}"
        )
    # 防止 LLM 输出自身带 [PASSED]/[FAILED] 前缀导致双前缀
    clean_summary = llm_summary.lstrip()
    for prefix in ("[PASSED]", "[FAILED]"):
        if clean_summary.startswith(prefix):
            clean_summary = clean_summary[len(prefix):].lstrip()
    final_answer = f"[{status}] {clean_summary}"
    result_summary = f"[{status}] {code_summary}" if code_summary else f"[{status}] Workflow completed."
    return {"final_answer": final_answer, "result_summary": result_summary}


def get_context_token_limit() -> int:
    """获取上下文 token 限制。

    从环境变量 CONTEXT_TOKEN_LIMIT 读取配置，
    如果未配置或配置无效，返回默认值。

    Returns:
        token 限制整数，默认为 400000。
    """
    load_dotenv()
    raw = os.getenv("CONTEXT_TOKEN_LIMIT", str(DEFAULT_CONTEXT_TOKEN_LIMIT))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_CONTEXT_TOKEN_LIMIT
    return value if value > 0 else DEFAULT_CONTEXT_TOKEN_LIMIT


def estimate_context_tokens(state: NekoGraphState) -> int:
    """估算当前上下文的 token 数量。

    使用模型的 tokenizer 精确计算，失败时回退到字符数估算。
    计算范围包括：消息历史 + 分层记忆快照。

    Args:
        state: 当前图状态，包含消息历史。

    Returns:
        估算的 token 数量，至少为 1。

    Note:
        回退估算使用 len(text) // 4，这是英文文本的粗略估算。
        对于中文文本，实际 token 数量可能更高。
    """
    messages = list(state.get("messages", []))
    # 构建分层记忆并转换为消息格式
    payload = build_layered_memory(state, node="context_monitor")
    payload_message = HumanMessage(content=json.dumps(payload, ensure_ascii=False, default=str))
    try:
        model = create_model()
        return int(model.get_num_tokens_from_messages(messages + [payload_message]))
    except Exception:
        # 回退到字符数估算
        text = "\n".join(_message_text(message) for message in messages)
        text += "\n" + payload_message.content
        return max(1, len(text) // 4)


def _build_planner_tools(state: NekoGraphState, writer) -> list[StructuredTool]:
    """构建规划器可用的工具列表。

    Args:
        state: 当前图状态。
        writer: 流式写入器，用于发送事件。

    Returns:
        工具列表，包含：
        - TodoWriteTool: 更新计划状态
        - CallSearchAgentTool: 调用搜索智能体
        - CallCodeAgentTool: 调用代码智能体
        - SkillLoadTool: 加载指定 Skill 的完整指令
    """
    return [
        StructuredTool.from_function(
            name="TodoWriteTool",
            func=lambda todos, acceptance_criteria, verification_commands, plan_summary="": _todo_write_tool(
                state, writer, todos, acceptance_criteria, verification_commands, plan_summary
            ),
            description=(
                "Publish or revise plan state. Args: todos, acceptance_criteria, "
                "verification_commands, optional plan_summary."
            ),
        ),
        StructuredTool.from_function(
            name="CallSearchAgentTool",
            func=lambda instruction: _call_search_agent_tool(state, writer, instruction),
            description="Delegate research work to searchAgent. Args: instruction.",
        ),
        StructuredTool.from_function(
            name="CallCodeAgentTool",
            func=lambda instruction: _call_code_agent_tool(state, writer, instruction),
            description="Delegate implementation work to codeAgent. Args: instruction.",
        ),
        build_skill_load_tool(state),
    ]


def _todo_write_tool(
    state: NekoGraphState,
    writer,
    todos: Any,
    acceptance_criteria: Any,
    verification_commands: Any,
    plan_summary: str = "",
) -> dict[str, Any]:
    """待办事项写入工具：更新计划状态。

    Args:
        state: 当前图状态。
        writer: 流式写入器。
        todos: 待办事项列表。
        acceptance_criteria: 验收标准。
        verification_commands: 验证命令。
        plan_summary: 计划摘要（可选）。

    Returns:
        包含操作结果的字典。
    """
    result = write_todos(todos, acceptance_criteria, verification_commands)
    if result.get("ok"):
        state["plan_summary"] = plan_summary or state.get("plan_summary") or "MultiAgent plan"
        state["todos"] = _todo_items(result["todos"], existing=state.get("todos", []))
        state["acceptance_criteria"] = result["acceptance_criteria"]
        state["verification_commands"] = result["verification_commands"]
        persist_todos(
            state["runtime"],
            state["todos"],
            state["acceptance_criteria"],
            state["verification_commands"],
            state.get("plan_summary", ""),
        )
        # writer(
        #     {
        #         "type": "plan_snapshot",
        #         "node": "planner",
        #         "plan_summary": state.get("plan_summary", ""),
        #         "todos": state.get("todos", []),
        #         "verification_commands": state.get("verification_commands", []),
        #         "acceptance_criteria": state.get("acceptance_criteria", []),
        #     }
        # )
    return {
        **result,
        "plan_summary": state.get("plan_summary", ""),
        "todo_items": state.get("todos", []),
    }


def _call_search_agent_tool(state: NekoGraphState, writer, instruction: str) -> dict[str, Any]:
    """调用搜索智能体工具：执行研究任务。

    Args:
        state: 当前图状态。
        writer: 流式写入器。
        instruction: 搜索指令。

    Returns:
        包含搜索结果的字典：
        - ok: 操作是否成功
        - summary: 搜索摘要
        - sources: 来源列表
        - queries: 执行的查询列表
    """
    # 发送交接事件
    writer({"type": "handoff", "from": "planner", "to": "searchAgent", "instruction": instruction})
    result = run_search_agent(state, instruction, writer=writer)
    # 合并来源列表并去重
    existing_sources = list(state.get("sources", []))
    state["research_notes"] = _join_notes(state.get("research_notes", ""), result.get("summary", ""))
    state["sources"] = _dedupe_sources(existing_sources + list(result.get("sources", [])))
    # 记录交接信息
    handoff = {
        "from_agent": "planner",
        "to_agent": "searchAgent",
        "instruction": instruction,
        "result": result.get("summary", ""),
    }
    state["agent_handoffs"] = list(state.get("agent_handoffs", [])) + [handoff]
    writer({"type": "handoff_result", "from": "searchAgent", "to": "planner", "result": result.get("summary", "")})
    return {
        "ok": True,
        "summary": result.get("summary", ""),
        "sources": state.get("sources", []),
        "queries": result.get("queries", []),
    }


def _call_code_agent_tool(state: NekoGraphState, writer, instruction: str) -> dict[str, Any]:
    """调用代码智能体工具：执行编码任务。

    Args:
        state: 当前图状态。
        writer: 流式写入器。
        instruction: 编码指令。

    Returns:
        包含执行结果的字典：
        - ok: 操作是否成功
        - summary: 执行摘要
        - todos: 更新后的待办事项
    """
    # 发送交接事件
    writer({"type": "handoff", "from": "planner", "to": "codeAgent", "instruction": instruction})
    result = run_code_agent(state, instruction, writer=writer)
    # 更新状态
    state["todos"] = result.get("todos", state.get("todos", []))
    state["code_agent_summary"] = result.get("summary", "")
    state["last_actor_summary"] = result.get("summary", "")
    # 记录交接信息
    handoff = {
        "from_agent": "planner",
        "to_agent": "codeAgent",
        "instruction": instruction,
        "result": result.get("summary", ""),
    }
    state["agent_handoffs"] = list(state.get("agent_handoffs", [])) + [handoff]
    writer({"type": "handoff_result", "from": "codeAgent", "to": "planner", "result": result.get("summary", "")})
    return {"ok": True, "summary": result.get("summary", ""), "todos": state.get("todos", [])}


def _execute_planner_tool(
    state: NekoGraphState,
    writer: Any,
    call: dict[str, Any],
    tools_dict: dict[str, Any] | None = None,
) -> ToolMessage:
    """执行规划器工具调用。

    Args:
        state: 当前图状态。
        writer: 流式写入器。
        call: 工具调用字典，包含 name、args、id。
        tools_dict: 预构建的工具映射表。为 None 时动态构建（向后兼容）。

    Returns:
        工具执行结果消息。
    """
    name = call.get("name", "")
    args = call.get("args") or {}
    writer({"type": "tool_call", "node": "planner", "name": name, "args": args})
    # 使用预构建的工具映射表
    if tools_dict is None:
        tools_dict = {tool.name: tool for tool in _build_planner_tools(state, writer)}
    tool = tools_dict.get(name)
    if tool is None:
        result = {"ok": False, "error": f"unknown tool: {name}"}
    else:
        try:
            result = tool.invoke(args)
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    # 构建工具消息
    tool_message = ToolMessage(
        content=json.dumps(result, ensure_ascii=False),
        name=name,
        tool_call_id=call.get("id") or f"{name}-call",
    )
    writer(_tool_result_event(tool_message, node="planner"))
    return tool_message


def _execute_read_only_tool(
    state: NekoGraphState,
    call: dict[str, Any],
    tools_dict: dict[str, Any] | None = None,
) -> ToolMessage:
    """执行只读工具调用。

    Args:
        state: 当前图状态。
        call: 工具调用字典，包含 name、args、id。
        tools_dict: 预构建的工具映射表。为 None 时动态构建（向后兼容）。

    Returns:
        工具执行结果消息。
    """
    name = call.get("name", "")
    args = call.get("args") or {}
    # 使用预构建的工具映射表
    if tools_dict is None:
        tools_dict = {tool.name: tool for tool in build_read_only_tools(state["runtime"])}
    tool = tools_dict.get(name)
    if tool is None:
        result = {"ok": False, "error": f"unknown tool: {name}"}
    else:
        try:
            result = tool.invoke(args)
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return ToolMessage(
        content=json.dumps(result, ensure_ascii=False),
        name=name,
        tool_call_id=call.get("id") or f"{name}-call",
    )


def _compress_context_with_model(state: NekoGraphState) -> dict[str, Any]:
    """使用 LLM 压缩上下文。

    Args:
        state: 当前图状态。

    Returns:
        压缩结果字典，包含 summary、active_goal、completed_work 等字段。
        如果 LLM 调用失败，返回回退压缩结果。
    """
    memory = build_layered_memory(state, node="context_compressor")
    payload = {
        "context_summary": state.get("context_summary", ""),
        "memory": memory,
        "messages": [_message_snapshot(message) for message in state.get("messages", [])],
    }
    messages = [
        SystemMessage(content=CONTEXT_COMPRESSION_PROMPT),
        HumanMessage(content=json.dumps(payload, ensure_ascii=False, default=str)),
    ]
    try:
        response = create_model().invoke(messages)
        parsed = _extract_json(str(response.content))
        if parsed:
            return parsed
    except Exception as exc:
        return _fallback_compression(state, error=f"{type(exc).__name__}: {exc}")
    return _fallback_compression(state, error="compressor model did not return valid JSON")


def _fallback_compression(state: NekoGraphState, *, error: str = "") -> dict[str, Any]:
    """回退压缩：当 LLM 压缩失败时使用。

    直接从状态中提取关键信息，不依赖 LLM。

    Args:
        state: 当前图状态。
        error: 错误信息（可选）。

    Returns:
        压缩结果字典。
    """
    return {
        "summary": _short_text(
            "\n\n".join(
                [
                    state.get("context_summary", ""),
                    state.get("research_notes", ""),
                    state.get("code_agent_summary", ""),
                    state.get("verifier_summary", ""),
                    state.get("last_error", ""),
                ]
            ),
            2400,
        ),
        "active_goal": state.get("task", ""),
        "completed_work": state.get("code_agent_summary", ""),
        "open_todos": [
            todo.get("content", "")
            for todo in state.get("todos", [])
            if todo.get("status") != "completed"
        ],
        "important_files": _important_files_from_state(state),
        "tool_findings": _short_text(state.get("last_error", ""), 1200),
        "sources": [{"title": source.get("title", ""), "url": source.get("url", "")} for source in state.get("sources", [])],
        "next_steps": state.get("context_next_node", ""),
        "risks": error,
    }


def _format_compressed_context(compressed: dict[str, Any], state: NekoGraphState) -> str:
    """格式化压缩后的上下文为 JSON 字符串。

    Args:
        compressed: 压缩结果字典。
        state: 当前图状态。

    Returns:
        格式化的 JSON 字符串。
    """
    payload = {
        "type": "neko_context_summary",
        "task": state.get("task", ""),
        "plan_summary": state.get("plan_summary", ""),
        "todos": state.get("todos", []),
        "acceptance_criteria": state.get("acceptance_criteria", []),
        "verification_commands": state.get("verification_commands", []),
        "attempts": state.get("attempts", 0),
        "passed": state.get("passed"),
        "compression": compressed,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def _context_payload(state: NekoGraphState) -> dict[str, Any]:
    """构建上下文载荷。

    Args:
        state: 当前图状态。

    Returns:
        分层记忆字典。
    """
    return build_layered_memory(state, node="graph")


def _message_snapshot(message: Any) -> dict[str, str]:
    """创建消息快照。

    Args:
        message: 消息对象。

    Returns:
        包含 type、name、content 的字典。
    """
    return {
        "type": type(message).__name__,
        "name": str(getattr(message, "name", "") or ""),
        "content": _short_text(_message_text(message), 2000),
    }


def _message_text(message: Any) -> str:
    """提取消息文本内容。

    Args:
        message: 消息对象。

    Returns:
        消息文本内容。
    """
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, default=str)


def _important_files_from_state(state: NekoGraphState) -> list[str]:
    """从状态中提取重要文件列表。

    从验证命令、代码智能体摘要、错误信息中提取文件路径。

    Args:
        state: 当前图状态。

    Returns:
        去重后的文件路径列表。
    """
    files: list[str] = []
    # 从验证命令中提取
    for command in state.get("verification_commands", []):
        files.extend(re.findall(r"[\w./\\-]+\.(?:py|html|css|js|json|md|txt)", command))
    # 从摘要和错误信息中提取
    for text in [state.get("code_agent_summary", ""), state.get("last_error", "")]:
        files.extend(re.findall(r"[\w./\\-]+\.(?:py|html|css|js|json|md|txt)", text))
    # 去重
    seen: set[str] = set()
    deduped = []
    for item in files:
        normalized = item.strip("\"'")
        if normalized and normalized not in seen:
            seen.add(normalized)
            deduped.append(normalized)
    return deduped


def _planner_input(state: NekoGraphState, memory: dict[str, Any]) -> str:
    """构建规划器输入文本。

    Args:
        state: 当前图状态。
        memory: 分层记忆字典。

    Returns:
        格式化的输入文本。
    """
    parts = [
        f"Task: {state['task']}",
        f"Attempt: {state.get('attempts', 0) + 1}",
    ]
    if state.get("session_context"):
        parts.append("Session context for this multi-turn coding session:\n" + str(state.get("session_context", "")))
    parts.append("Layered memory snapshot:\n" + format_layered_memory_for_prompt(memory))
    return "\n\n".join(parts)


def _verifier_input(state: NekoGraphState, memory: dict[str, Any]) -> str:
    """构建验证器输入文本。

    Args:
        state: 当前图状态。
        memory: 分层记忆字典。

    Returns:
        格式化的输入文本。
    """
    parts = [f"Task: {state['task']}"]
    if state.get("session_context"):
        parts.append("Session context for this multi-turn coding session:\n" + str(state.get("session_context", "")))
    parts.append("Layered memory snapshot:\n" + format_layered_memory_for_prompt(memory))
    parts.append("Inspect the workspace with tools and return only verifier JSON.")
    return "\n\n".join(parts)


def _router_input(state: NekoGraphState) -> str:
    """构建意图路由输入文本。

    Args:
        state: 当前图状态。

    Returns:
        格式化的输入文本。
    """
    parts = [f"User input:\n{state.get('task', '')}"]
    if state.get("session_context"):
        parts.append("Session context:\n" + str(state.get("session_context", "")))
    return "\n\n".join(parts)


def _chat_input(state: NekoGraphState) -> str:
    """构建聊天输入文本。

    Args:
        state: 当前图状态。

    Returns:
        格式化的输入文本。
    """
    parts = [f"User input:\n{state.get('task', '')}"]
    if state.get("session_context"):
        parts.append("Session context:\n" + str(state.get("session_context", "")))
    return "\n\n".join(parts)


def _default_plan(task: str) -> dict[str, Any]:
    """生成默认计划。

    Args:
        task: 任务描述。

    Returns:
        计划字典，包含 plan_summary、todos、acceptance_criteria、verification_commands。
    """
    # 检查是否为 Aemeath 任务
    if _is_aemeath_task(task):
        return {
            "plan_summary": "Research Aemeath from Wuthering Waves and build a sourced HTML character profile.",
            "todos": AEMEATH_TODOS,
            "acceptance_criteria": AEMEATH_CRITERIA,
            "verification_commands": AEMEATH_COMMANDS,
        }
    # 通用任务计划
    return {
        "plan_summary": "Coordinate specialist agents to complete and verify the requested deliverable.",
        "todos": DEFAULT_TODOS,
        "acceptance_criteria": ["The requested deliverable exists.", "The verifier model confirms completion."],
        "verification_commands": [],
    }


def _apply_plan(state: NekoGraphState, plan: dict[str, Any]) -> None:
    """应用计划到状态。

    Args:
        state: 当前图状态。
        plan: 计划字典。
    """
    state["plan_summary"] = str(plan.get("plan_summary", ""))
    state["todos"] = _todo_items([str(item) for item in plan.get("todos", [])], existing=state.get("todos", []))
    state["acceptance_criteria"] = [str(item) for item in plan.get("acceptance_criteria", [])]
    state["verification_commands"] = _verification_commands_for_task(state["task"], plan)


def _verification_commands_for_task(task: str, parsed: dict[str, Any]) -> list[str]:
    """获取任务的验证命令。

    Args:
        task: 任务描述。
        parsed: 计划字典。

    Returns:
        验证命令列表。
    """
    if _is_aemeath_task(task):
        return AEMEATH_COMMANDS
    return [str(item) for item in parsed.get("verification_commands") or []]


def _todo_items(todos: list[str], *, existing: list[dict[str, Any]] | None = None) -> list[TodoItem]:
    """将待办事项字符串列表转换为 TodoItem 列表。

    Args:
        todos: 待办事项字符串列表。
        existing: 现有待办事项列表（用于保留状态）。

    Returns:
        TodoItem 列表。
    """
    # [{value}] -> {value.content: {value}}
    existing_by_content = {todo.get("content", ""): todo for todo in existing or []}
    items: list[TodoItem] = []
    for idx, todo in enumerate(todos, start=1):
        previous = existing_by_content.get(todo, {})
        items.append(
            {
                "id": str(previous.get("id") or f"todo-{idx}"),
                "content": todo,
                "status": str(previous.get("status") or "pending"),
                "note": str(previous.get("note") or ""),
            }
        )
    return items


def _extract_json(text: str) -> dict[str, Any] | None:
    """从文本中提取 JSON 对象。

    支持从 markdown 代码块或普通文本中提取 JSON。

    Args:
        text: 包含 JSON 的文本。

    Returns:
        提取的 JSON 字典，失败返回 None。
    """
    # 尝试从代码块中提取
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    raw = fenced.group(1) if fenced else text
    # 查找 JSON 对象的起止位置
    start = raw.find("{")   # 从左往右找，返回第一个 "{" 的位置
    end = raw.rfind("}")     # 从右往左找，返回最后一个 "}" 的位置
    if start == -1 or end == -1 or end < start:
        return None
    try:
        parsed = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _coerce_confidence(value: Any) -> float:
    """将置信度值转换为浮点数。

    Args:
        value: 置信度值。

    Returns:
        0.0 到 1.0 之间的浮点数。
    """
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, confidence))


def _tool_result_event(tool_message: ToolMessage, *, node: str) -> dict[str, Any]:
    """创建工具结果事件。

    Args:
        tool_message: 工具消息。
        node: 节点名称。

    Returns:
        事件字典。
    """
    try:
        parsed = json.loads(str(tool_message.content))
    except json.JSONDecodeError:
        parsed = tool_message.content
    return {"type": "tool_result", "node": node, "name": tool_message.name, "result": parsed}


def _tool_events_to_verification_results(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """将工具事件转换为验证结果。

    Args:
        events: 工具事件列表。

    Returns:
        验证结果列表。
    """
    results = []
    for event in events:
        result = event.get("result", {})
        if not isinstance(result, dict):
            continue
        results.append(
            {
                "command": result.get("command") or event.get("name", ""),
                "ok": bool(result.get("ok")),
                "exit_code": result.get("exit_code"),
                "stdout": str(result.get("stdout", "")),
                "stderr": str(result.get("stderr") or result.get("error", "")),
            }
        )
    return results


def _normalize_checks(raw: Any) -> list[VerificationCheck]:
    """规范化验证检查列表。

    Args:
        raw: 原始检查数据。

    Returns:
        VerificationCheck 列表。
    """
    if not isinstance(raw, list):
        return []
    checks: list[VerificationCheck] = []
    for item in raw:
        if isinstance(item, dict):
            checks.append(
                {
                    "name": str(item.get("name") or "check"),
                    "passed": bool(item.get("passed")),
                    "detail": str(item.get("detail") or ""),
                }
            )
    return checks


def _format_verifier_error(reason: str, recommended: str, tool_events: list[dict[str, Any]]) -> str:
    """格式化验证器错误信息。

    Args:
        reason: 失败原因。
        recommended: 建议的下一步指令。
        tool_events: 工具事件列表。

    Returns:
        格式化的错误信息字符串。
    """
    event_text = json.dumps(tool_events[-3:], ensure_ascii=False, default=str)[:1600]
    return (
        f"Verifier failed: {reason}\n"
        f"Recommended next instruction: {recommended}\n"
        f"Recent verifier tool events:\n{event_text}"
    )


def _join_notes(existing: str, new: str) -> str:
    """合并笔记文本。

    Args:
        existing: 现有笔记。
        new: 新笔记。

    Returns:
        合并后的笔记。
    """
    if not existing:
        return new
    if not new:
        return existing
    return existing + "\n\n" + new


def _dedupe_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """去重来源列表。

    Args:
        sources: 来源列表。

    Returns:
        去重后的来源列表。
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


def _trim_handoffs(handoffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """裁剪智能体交接记录。

    Args:
        handoffs: 交接记录列表。

    Returns:
        裁剪后的交接记录列表（最近 6 条）。
    """
    trimmed = []
    for handoff in handoffs[-6:]:
        trimmed.append(
            {
                "from_agent": handoff.get("from_agent", ""),
                "to_agent": handoff.get("to_agent", ""),
                "instruction": _short_text(str(handoff.get("instruction", "")), 500),
                "result": _short_text(str(handoff.get("result", "")), 700),
            }
        )
    return trimmed


def _short_text(text: str, limit: int) -> str:
    """截断文本到指定长度。

    Args:
        text: 原始文本。
        limit: 最大字符数。

    Returns:
        截断后的文本。
    """
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _last_ai_content(messages: list[Any]) -> str:
    """提取消息列表中最后一条 AI 消息的内容。

    Args:
        messages: 消息列表。

    Returns:
        最后一条 AI 消息的内容，如果没有则返回空字符串。
    """
    for message in reversed(messages):
        if isinstance(message, ToolMessage):
            continue
        content = getattr(message, "content", "")
        if content:
            return str(content)
    return ""


def _todos_text(todos: list[dict[str, Any]]) -> str:
    """格式化待办事项列表为文本。

    Args:
        todos: 待办事项列表。

    Returns:
        格式化的文本。
    """
    return "\n".join(
        f"- {todo.get('id', '')} [{todo.get('status', '')}] {todo.get('content', '')} {todo.get('note', '')}".strip()
        for todo in todos
    )


def _list_text(items: list[str]) -> str:
    """格式化字符串列表为文本。

    Args:
        items: 字符串列表。

    Returns:
        格式化的文本。
    """
    return "\n".join(f"- {item}" for item in items)


def _is_aemeath_task(task: str) -> bool:
    """判断是否为 Aemeath 任务。

    Args:
        task: 任务描述。

    Returns:
        是否为 Aemeath 任务。
    """
    lowered = task.lower()
    return "爱弥斯" in task or "aemeath" in lowered or "wuthering waves" in lowered or "鸣潮" in task


def _get_writer():
    """获取流式写入器。

    Returns:
        流式写入器函数，如果不在流式上下文中则返回空操作函数。
    """
    try:
        return get_stream_writer()
    except RuntimeError:
        return lambda _: None
