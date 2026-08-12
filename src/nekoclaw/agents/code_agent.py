"""代码执行代理模块。

本模块实现了 NekoClaw 系统中的代码执行代理（codeAgent），负责根据 planner 的指令
执行具体的代码操作。主要功能包括：
1. 执行代码相关的工具调用（文件读写、命令执行等）
2. 管理待办事项（todo）状态
3. 维护分层记忆系统，为代理提供上下文信息
4. 支持多轮工具调用循环，最多执行 10 轮工具调用

设计特点：
- 基于 LangChain 的工具调用机制，支持动态绑定工具
- 集成分层记忆系统，自动构建和格式化记忆上下文
- 支持流式输出，通过 writer 回调发送实时事件
- 包含工具调用结果的解析和标准化处理
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool

from nekoclaw.core.state import RuntimeState
from nekoclaw.graph.memory import build_layered_memory, format_layered_memory_for_prompt, memory_event
from nekoclaw.graph.state import NekoGraphState
from nekoclaw.prompts.stage3 import CODE_AGENT_PROMPT
from nekoclaw.skills.injector import build_skill_load_tool, inject_skills_into_state_prompt
from nekoclaw.mcp.tools import build_mcp_catalog, build_mcp_tools
from nekoclaw.providers.openai_provider import create_model
from nekoclaw.tools import build_tools

logger = logging.getLogger(__name__)
from nekoclaw.tools.todo_tool import persist_todos, update_todo


Writer = Callable[[dict[str, Any]], None]


def run_code_agent(
    state: NekoGraphState,
    instruction: str,
    *,
    writer: Writer | None = None,
    max_loops: int = 10,
) -> dict[str, Any]:
    """运行代码执行代理。

    根据 planner 的指令执行代码操作，支持多轮工具调用循环。代理会：
    1. 构建分层记忆上下文
    2. 绑定可用的代码工具（文件操作、命令执行等）
    3. 执行最多 max_loops 轮工具调用
    4. 实时通过 writer 发送工具调用和结果事件
    5. 管理待办事项状态

    Args:
        state: 图状态对象，包含任务信息、待办事项、运行时状态等
        instruction: planner 提供的执行指令
        writer: 事件写入回调函数，用于流式输出，默认为空操作
        max_loops: 最大工具调用循环次数，默认为 10

    Returns:
        dict: 包含以下键值：
            - ok (bool): 执行是否成功
            - summary (str): 代理的最终输出摘要
            - todos (list): 更新后的待办事项列表
            - messages (list): 产生的所有消息
            - tool_events (list): 工具调用事件列表

    Note:
        - 代理使用分层记忆系统来获取上下文信息
        - 每次工具调用都会通过 writer 发送实时事件
        - 如果达到最大循环次数，会添加停止消息
    """
    runtime = state["runtime"]
    todos = [dict(todo) for todo in state.get("todos", [])]
    writer = writer or (lambda _: None)
    # 构建分层记忆，为代理提供上下文信息
    memory = build_layered_memory({**state, "todos": todos}, node="codeAgent")
    writer(memory_event(memory, node="codeAgent"))
    model = create_model()
    # 预构建所有工具（绑定到模型 + 用于执行），避免每次调用重复构建
    skill_tool = build_skill_load_tool(state)
    mcp_tools = build_mcp_tools(runtime.mcp_manager) if runtime.mcp_manager else []
    code_agent = model.bind_tools(build_tools(runtime) + mcp_tools + [_build_todo_update_tool(todos), skill_tool])
    # Build tools_dict with conflict detection
    all_tools = build_tools(runtime) + mcp_tools
    tools_dict: dict[str, Any] = {}
    for tool in all_tools:
        if tool.name in tools_dict:
            logger.warning("tool name conflict: %r already registered, overwriting", tool.name)
        tools_dict[tool.name] = tool
    tools_dict["SkillLoadTool"] = skill_tool

    writer(
        {
            "type": "plan_snapshot",
            "node": "codeAgent",
            "plan_summary": state.get("plan_summary", ""),
            "todos": todos,
            "verification_commands": state.get("verification_commands", []),
        }
    )

    # 注入匹配的 Skill 指令到系统提示词
    code_agent_prompt = inject_skills_into_state_prompt(state, CODE_AGENT_PROMPT)

    # 追加 MCP 工具目录到系统提示词
    mcp_catalog = build_mcp_catalog(mcp_tools)
    if mcp_catalog:
        code_agent_prompt = code_agent_prompt + mcp_catalog

    messages = [
        SystemMessage(content=code_agent_prompt),
        HumanMessage(content=_code_agent_input(state, instruction, memory)),
    ]
    produced_messages: list[Any] = []
    tool_events: list[dict[str, Any]] = []

    # 工具调用循环：最多执行 max_loops 轮
    for _ in range(max_loops):
        response = code_agent.invoke(messages)
        produced_messages.append(response)
        messages.append(response)
        tool_calls = getattr(response, "tool_calls", None) or []
        if not tool_calls:
            break
        # 执行每个工具调用
        for call in tool_calls:
            writer(
                {
                    "type": "tool_call",
                    "node": "codeAgent",
                    "name": call.get("name"),
                    "args": call.get("args", {}),
                }
            )
            tool_result, todos = _execute_code_agent_tool(runtime, todos, call, state=state, tools_dict=tools_dict)
            event = _tool_result_event(tool_result, node="codeAgent")
            tool_events.append(event)
            writer(event)
            # 如果是 TodoUpdateTool，需要持久化待办事项
            if call.get("name") == "TodoUpdateTool":
                persist_todos(
                    runtime,
                    todos,
                    state.get("acceptance_criteria", []),
                    state.get("verification_commands", []),
                    state.get("plan_summary", ""),
                )
                writer(
                    {
                        "type": "todo_update",
                        "node": "codeAgent",
                        "plan_summary": state.get("plan_summary", ""),
                        "todos": todos,
                        "verification_commands": state.get("verification_commands", []),
                    }
                )
            produced_messages.append(tool_result)
            messages.append(tool_result)
    else:
        # 达到最大循环次数，添加停止消息
        produced_messages.append(
            AIMessage(content="codeAgent stopped after the maximum tool loop count; verifier will inspect current files.")
        )

    summary = _last_ai_content(produced_messages)
    return {
        "ok": True,
        "summary": summary,
        "todos": todos or state.get("todos", []),
        "messages": produced_messages,
        "tool_events": tool_events,
    }


def _execute_code_agent_tool(
    runtime: RuntimeState,
    todos: list[dict[str, str]],
    call: dict[str, Any],
    state: NekoGraphState | None = None,
    tools_dict: dict[str, Any] | None = None,
):
    """执行代码代理的单个工具调用。

    Args:
        runtime: 运行时状态对象
        todos: 当前的待办事项列表
        call: 工具调用信息字典，包含 name、args、id
        state: 图状态（向后兼容）
        tools_dict: 预构建的工具映射表。为 None 时动态构建（向后兼容）。

    Returns:
        tuple: 
            - ToolMessage: 工具执行结果消息
            - list: 更新后的待办事项列表
    """
    name = call.get("name", "")
    args = call.get("args") or {}
    if name == "TodoUpdateTool":
        result = update_todo(todos, args.get("todo_id", ""), args.get("status", ""), args.get("note", ""))
        if result.get("ok"):
            todos = result["todos"]
    else:
        if tools_dict is None:
            tools_dict = {tool.name: tool for tool in build_tools(runtime)}
            if state is not None:
                tools_dict["SkillLoadTool"] = build_skill_load_tool(state)
        tool = tools_dict.get(name)
        if tool is None:
            result = {"ok": False, "error": f"unknown tool: {name}"}
        else:
            try:
                result = tool.invoke(args)
            except Exception as exc:
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    tool_call_id = call.get("id") or f"{name}-call"
    return ToolMessage(content=json.dumps(result, ensure_ascii=False), name=name, tool_call_id=tool_call_id), todos


def _tool_result_event(tool_message: ToolMessage, *, node: str) -> dict[str, Any]:
    """生成工具结果事件。

    将工具执行结果转换为标准的事件格式，用于流式输出。

    Args:
        tool_message: 工具执行结果消息
        node: 节点名称，用于标识事件来源

    Returns:
        dict: 包含以下键值的事件字典：
            - type (str): 事件类型，固定为 "tool_result"
            - node (str): 节点名称
            - name (str): 工具名称
            - result: 解析后的工具结果（可能是字典或原始内容）

    Note:
        - 尝试解析 JSON 格式的结果，如果解析失败则返回原始内容
    """
    try:
        parsed = json.loads(str(tool_message.content))
    except json.JSONDecodeError:
        parsed = tool_message.content
    return {"type": "tool_result", "node": node, "name": tool_message.name, "result": parsed}


def _build_todo_update_tool(todos: list[dict[str, str]]) -> StructuredTool:
    """构建待办事项更新工具。

    创建一个用于更新待办事项状态的工具，供代理在执行过程中调用。

    Args:
        todos: 当前的待办事项列表

    Returns:
        StructuredTool: 待办事项更新工具实例

    Note:
        - 工具使用闭包捕获 todos 列表，确保状态同步
        - 工具名称为 "TodoUpdateTool"
        - 支持的参数：todo_id, status, note（可选）
    """
    return StructuredTool.from_function(
        name="TodoUpdateTool",
        func=lambda todo_id, status, note="": update_todo(todos, todo_id, status, note),
        description="Update one existing todo status. Args: todo_id, status, optional note.",
    )


def _code_agent_input(state: NekoGraphState, instruction: str, memory: dict[str, Any]) -> str:
    """构建代码代理的输入消息。

    将任务信息、指令和记忆上下文组合成代理的输入消息。

    Args:
        state: 图状态对象，包含任务和会话上下文
        instruction: planner 提供的执行指令
        memory: 分层记忆字典

    Returns:
        str: 组合后的输入消息，包含以下部分：
            - 任务描述
            - 执行指令
            - 会话上下文（如果存在）
            - 分层记忆快照

    Note:
        - 会话上下文是可选的，仅在多轮会话中提供
        - 记忆快照使用 format_layered_memory_for_prompt 格式化
    """
    parts = [
        f"Task: {state['task']}",
        f"Planner instruction:\n{instruction}",
    ]
    if state.get("session_context"):
        parts.append("Session context for this multi-turn coding session:\n" + str(state.get("session_context", "")))
    parts.append("Layered memory snapshot:\n" + format_layered_memory_for_prompt(memory))
    return "\n\n".join(parts)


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
