"""
NekoClaw Agent 核心入口模块

本模块是 NekoClaw Agent 的顶层编排模块，提供两种运行模式：
1. 纯工作流模式（stream_agent_events）：直接执行 Agent 工作流，不管理会话上下文
2. 会话模式（stream_session_events）：在工作流基础上增加多轮会话管理

两种模式均以 generator 方式返回事件流，调用方可逐个消费事件进行 UI 渲染或日志记录。

执行流程：
    1. 入口意图识别（build_entry_workflow）：判断用户意图是简单对话还是复杂任务
    2. 对话路由（route="chat"）：直接返回 LLM 回复，不进入工作流
    3. 工作流路由（route="workflow"）：进入完整的 Agent 工作流循环

事件流中包含以下事件类型：
- workspace: 工作目录信息
- custom_event: 自定义事件（工具调用、检查点、会话生命周期等）
- graph_event: LangGraph 图状态更新事件
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Generator, Iterator

from dotenv import load_dotenv
from langgraph.graph import add_messages

from nekoclaw.core.checkpoint import CheckpointManager, load_resume_inputs, normalize_checkpoint_mode
from nekoclaw.core.paths import default_workspace
from nekoclaw.mcp.client import MCPManager
from nekoclaw.mcp.config import find_mcp_config_path, load_mcp_config
from nekoclaw.skills.registry import SkillRegistry
from nekoclaw.core.session import (
    append_assistant_turn,
    append_user_turn,
    build_session_context,
    load_or_create_session,
    save_session,
    session_started_event,
    session_turn_saved_event,
    session_turn_started_event,
)
from nekoclaw.core.state import RuntimeState
from nekoclaw.core.trace import TraceRecorder, normalize_trace_mode
from nekoclaw.graph.workflow import build_complex_workflow, build_entry_workflow


def create_runtime(
    workspace: Path | None = None,
    *,
    approval_mode: str = "inline",
    approval_handler=None,
    checkpoint_mode: str | None = None,
    resume_from: Path | None = None,
    trace_mode: str | None = None,
    skip_mcp: bool = False,
) -> RuntimeState:
    """创建 Agent 运行时状态对象。

    加载环境变量（.env 文件），解析各项配置参数，构建 RuntimeState 实例。
    配置参数支持三种来源（优先级从高到低）：
    1. 函数参数显式传入
    2. 环境变量
    3. 硬编码默认值

    Args:
        workspace: 工作目录路径，为 None 时使用 resume_from 或 default_workspace()。
        approval_mode: 审批模式，"inline" 表示在执行过程中内联审批。
        approval_handler: 审批处理回调函数，用于处理需要人工确认的审批请求。
        checkpoint_mode: 检查点模式（如 "light"、"strict"），为 None 时从环境变量读取。
        resume_from: 从检查点恢复的路径，为 None 表示全新运行。
        trace_mode: 追踪模式（"on" 或 "off"），为 None 时从环境变量读取。
        skip_mcp: 为 True 时跳过 MCP 客户端初始化（用于测试加速）。

    Returns:
        初始化完成的 RuntimeState 实例，包含所有运行时配置。
    """
    # 加载 .env 文件中的环境变量
    load_dotenv()
    # 工作目录选择优先级：显式指定 > 恢复路径 > 默认目录
    selected = workspace or resume_from or default_workspace()
    selected.mkdir(parents=True, exist_ok=True)

    # 初始化 Skill 注册表，从 .agents/skills/ 目录加载扩展 Skill
    skill_registry = SkillRegistry()
    skill_registry.load(workspace=selected)

    # 初始化 MCP 客户端管理器，从 .agents/mcp.json 加载配置
    # 路径解析与 Skill 一致：workspace → cwd → 向上查找
    mcp_manager: MCPManager | None = None
    if not skip_mcp:
        mcp_config_path = find_mcp_config_path(workspace=selected)
        mcp_configs = load_mcp_config(mcp_config_path) if mcp_config_path else []
        mcp_manager = MCPManager.from_config(mcp_configs)
        if mcp_configs:
            mcp_manager.start()

    return RuntimeState(
        workspace=selected,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        bash_default_timeout_seconds=_env_int("BASH_DEFAULT_TIMEOUT_SECONDS", 120),
        bash_max_timeout_seconds=_env_int("BASH_MAX_TIMEOUT_SECONDS", 600),
        bash_max_output_chars=_env_int("BASH_MAX_OUTPUT_CHARS", 6000),
        bash_env_file=_env_path("BASH_ENV_FILE"),
        checkpoint_mode=normalize_checkpoint_mode(os.getenv("CHECKPOINT_MODE") or checkpoint_mode),
        resume_from=resume_from,
        trace_mode=normalize_trace_mode(trace_mode or os.getenv("TRACE_MODE", "on")),
        skill_registry=skill_registry,
        mcp_manager=mcp_manager,
    )


def stream_agent_events(
    task: str | None = None,
    *,
    workspace: Path | None = None,
    max_attempts: int = 3,
    approval_mode: str = "inline",
    approval_handler=None,
    checkpoint_mode: str | None = None,
    resume_workspace: Path | None = None,
    skip_mcp: bool = False,
    trace_mode: str | None = None,
) -> Iterator[dict[str, Any]]:
    """以事件流方式执行 Agent 工作流（纯工作流模式，不管理会话）。

    这是最基础的执行入口，按以下流程运行：
    1. 如果非恢复运行，先执行入口意图识别（build_entry_workflow），
       判断用户意图是简单对话（chat）还是需要完整工作流（workflow）
    2. 如果是 chat 路由，直接返回（回复已包含在 entry 事件流中）
    3. 如果是 workflow 路由，进入完整的 Agent 工作流循环：
       - 创建运行时状态
       - 构建复杂工作流图
       - 流式执行并 yield 每个事件
       - 记录 checkpoint 和 trace

    Args:
        task: 用户输入的任务描述文本。
        workspace: 工作目录路径，为 None 时使用默认目录。
        max_attempts: 工作流最大重试次数，默认 3。
        approval_mode: 审批模式，默认 "inline"。
        approval_handler: 审批处理回调函数。
        checkpoint_mode: 检查点模式，为 None 时从环境变量读取。
        resume_workspace: 从检查点恢复的工作目录，为 None 表示全新运行。
        trace_mode: 追踪模式，为 None 时从环境变量读取。

    Yields:
        事件字典，包含以下类型：
        - {"type": "workspace", "path": str}: 工作目录信息
        - {"type": "custom_event", "event": dict}: 自定义事件
        - {"type": "graph_event", "event": dict}: 图状态更新事件
    """
    resume_path = resume_workspace.expanduser() if resume_workspace is not None else None
    workspace = workspace.expanduser() if workspace is not None else None

    # ── 非恢复运行时，先执行入口意图识别 ──
    if resume_path is None:
        route, _ = yield from _run_entry_workflow(task)
        if route == "chat":
            return

    # ── 复杂工作流执行 ──
    selected_workspace = resume_path or workspace
    yield {"type": "workspace", "path": str(selected_workspace)}
    yield from _stream_complex_workflow(
        task=task,
        workspace=selected_workspace,
        max_attempts=max_attempts,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        checkpoint_mode=checkpoint_mode,
        resume_workspace=resume_workspace,
        trace_mode=trace_mode,
        skip_mcp=skip_mcp,
    )



def stream_session_events(
    task: str | None = None,
    *,
    session_workspace: Path | None = None,
    max_attempts: int = 3,
    approval_mode: str = "inline",
    approval_handler=None,
    checkpoint_mode: str | None = None,
    resume_workspace: Path | None = None,
    trace_mode: str | None = None,
    skip_mcp: bool = False,
) -> Iterator[dict[str, Any]]:
    """以事件流方式执行带会话管理的 Agent 工作流。

    在 stream_agent_events 基础上增加了完整的会话生命周期管理：
    1. 加载或创建会话
    2. 记录用户输入（append_user_turn）
    3. 构建会话上下文（build_session_context）
    4. 执行入口意图识别
    5. 根据路由执行 chat 或 workflow
    6. 记录助手回复（append_assistant_turn）
    7. 持久化会话（save_session）

    Args:
        task: 用户输入的任务描述文本。
        session_workspace: 会话工作目录，为 None 时使用默认目录。
        max_attempts: 工作流最大重试次数，默认 3。
        approval_mode: 审批模式，默认 "inline"。
        approval_handler: 审批处理回调函数。
        checkpoint_mode: 检查点模式，为 None 时从环境变量读取。
        resume_workspace: 从检查点恢复的工作目录，为 None 表示全新运行。
        trace_mode: 追踪模式，为 None 时从环境变量读取。

    Yields:
        事件字典，包含以下类型：
        - {"type": "workspace", "path": str}: 工作目录信息
        - {"type": "custom_event", "event": dict}: 自定义事件（含会话生命周期事件）
        - {"type": "graph_event", "event": dict}: 图状态更新事件
    """
    # 确定工作目录：恢复路径 > 会话目录 > 默认目录
    workspace = (resume_workspace or session_workspace or default_workspace()).expanduser()
    workspace.mkdir(parents=True, exist_ok=True)
    session = load_or_create_session(workspace)
    resumed = resume_workspace is not None
    yield {"type": "custom_event", "event": session_started_event(workspace, session, resumed=resumed)}
    yield {"type": "workspace", "path": str(workspace)}

    # 无任务时仅返回会话启动事件（用于 UI 初始化会话状态）
    if not task:
        return

    # ── 记录用户输入并构建上下文 ──
    turn = append_user_turn(session, task)
    save_session(workspace, session)
    yield {"type": "custom_event", "event": session_turn_started_event(workspace, session, turn=turn, task=task)}
    # 构建包含历史轮次和文件清单的上下文，供 Agent 参考
    session_context = build_session_context(workspace, session)

    # ── 入口意图识别 ──
    entry_state: dict[str, Any] = {
        "task": task or "",
        "messages": [],
        "session_id": session.get("session_id", ""),
        "session_turn": turn,
        "session_context": session_context,
    }
    route, entry_state = yield from _run_entry_workflow(task, entry_state)

    # ── 对话路由：直接回复，不进入复杂工作流 ──
    if route == "chat":
        response = str(entry_state.get("chat_response") or entry_state.get("final_answer") or "")
        append_assistant_turn(session, turn=turn, route="chat", content=response, summary=response)
        save_session(workspace, session)
        yield {"type": "custom_event", "event": session_turn_saved_event(workspace, session, turn=turn, route="chat")}
        return

    # ── 工作流路由：进入完整的 Agent 工作流 ──
    workflow_events = _stream_complex_workflow(
        task=task,
        workspace=workspace,
        max_attempts=max_attempts,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        checkpoint_mode=checkpoint_mode,
        resume_workspace=resume_workspace,
        trace_mode=trace_mode,
        session=session,
        turn=turn,
        session_context=session_context,
        skip_mcp=skip_mcp,
    )
    # 收集最终回复并记录到会话中
    final_answer = ""
    for event in workflow_events:
        final_answer = _final_answer_from_event(event) or final_answer
        yield event

    # ── 保存助手回复到会话 ──
    append_assistant_turn(session, turn=turn, route="workflow", content=final_answer, summary=final_answer)
    save_session(workspace, session)
    yield {"type": "custom_event", "event": session_turn_saved_event(workspace, session, turn=turn, route="workflow")}


def _run_entry_workflow(task: str | None, entry_state: dict[str, Any] | None = None) -> Generator[tuple[str, dict[str, Any]], None, None]:
    """执行入口意图识别工作流，判断路由方向。

    流式执行 build_entry_workflow，yield 所有事件，
    最终返回 (route, entry_state) 元组。

    Args:
        task: 用户输入的任务描述文本。
        entry_state: 预构建的入口状态字典，为 None 时自动创建。

    Yields:
        事件字典，格式与 stream_agent_events 一致。

    Returns:
        (route, entry_state) 元组，route 为 "chat" 或 "workflow"。
    """
    route = "workflow"
    if entry_state is None:
        entry_state = {"task": task or "", "messages": []}
    for mode, event in build_entry_workflow().stream(entry_state, stream_mode=["updates", "custom"]):
        if mode == "custom":
            yield {"type": "custom_event", "event": event}
            if isinstance(event, dict) and event.get("type") == "intent_decision":
                route = str(event.get("route") or "workflow")
        else:
            _merge_graph_update(entry_state, event)
            yield {"type": "graph_event", "event": event}
    return route, entry_state


def _stream_complex_workflow(
    *,
    task: str | None,
    workspace: Path,
    max_attempts: int,
    approval_mode: str,
    approval_handler,
    checkpoint_mode: str | None,
    resume_workspace: Path | None,
    trace_mode: str | None,
    session: dict[str, Any] | None = None,
    turn: int | None = None,
    session_context: str = "",
    skip_mcp: bool = False,
) -> Iterator[dict[str, Any]]:
    """内部函数：流式执行复杂 Agent 工作流。

    此函数封装了工作流的核心执行逻辑，包括运行时创建、检查点恢复、
    事件流迭代、checkpoint 保存和 trace 记录。
    被 stream_session_events 调用。

    会话相关参数（session、turn、session_context）会注入到工作流输入中，
    使 Agent 在执行任务时能够感知会话上下文。

    Args:
        task: 任务描述文本。
        workspace: 工作目录路径。
        max_attempts: 最大重试次数。
        approval_mode: 审批模式。
        approval_handler: 审批处理回调。
        checkpoint_mode: 检查点模式。
        resume_workspace: 恢复运行的工作目录，为 None 表示全新运行。
        trace_mode: 追踪模式。
        session: 当前会话字典，为 None 时不注入会话信息。
        turn: 当前轮次序号，为 None 时不注入。
        session_context: 会话上下文 JSON 字符串，为空时不注入。

    Yields:
        事件字典，包含 custom_event 和 graph_event 两种类型。
    """
    resume_path = resume_workspace.expanduser() if resume_workspace is not None else None
    state = create_runtime(
        workspace,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        checkpoint_mode=checkpoint_mode,
        resume_from=resume_path,
        trace_mode=trace_mode,
        skip_mcp=skip_mcp,
    )
    workflow = build_complex_workflow()

    # ── 检查点恢复或全新初始化 ──
    resumed = False
    resume_event: dict[str, Any] | None = None
    if resume_path is not None:
        inputs, resume_event = load_resume_inputs(state, task=task, max_attempts=max_attempts)
        resumed = True
        yield {"type": "custom_event", "event": resume_event}
    else:
        inputs = {
            "task": task or "",
            "runtime": state,
            "messages": [],
            "attempts": 0,
            "max_attempts": max_attempts,
        }

    # ── 注入会话信息到工作流输入 ──
    if session is not None:
        inputs["session_id"] = session.get("session_id", "")
    if turn is not None:
        inputs["session_turn"] = turn
    if session_context:
        inputs["session_context"] = session_context
    # 同时注入到 metadata 中，确保下游节点可以访问
    metadata = dict(inputs.get("metadata", {}))
    if session is not None:
        metadata["session_id"] = session.get("session_id", "")
    if turn is not None:
        metadata["session_turn"] = turn
    if metadata:
        inputs["metadata"] = metadata

    # ── 初始化追踪和检查点管理器 ──
    current_state: dict[str, Any] = dict(inputs)
    manager = CheckpointManager(state, task=str(current_state.get("task", "")))
    trace = TraceRecorder(state, task=str(current_state.get("task", "")))
    trace.start(current_state, resumed=resumed, resume_event=resume_event)
    if resume_event is not None:
        trace.record_custom_event(resume_event)
    started_checkpoint = manager.save(current_state, status="started", latest_node="start")
    if started_checkpoint:
        trace.record_custom_event(started_checkpoint)
    latest_node = "start"

    # ── 流式执行工作流 ──
    try:
        try:
            for mode, event in workflow.stream(inputs, stream_mode=["updates", "custom"]):
                if mode == "custom":
                    trace.record_custom_event(event)
                    # 工具执行失败或需要审批时保存检查点
                    if _custom_event_needs_checkpoint(event):
                        saved = manager.save(current_state, status="running", latest_node=latest_node, event={"mode": mode, "payload": event})
                        if saved:
                            trace.record_custom_event(saved)
                    yield {"type": "custom_event", "event": event}
                else:
                    latest_node = _latest_graph_node(event) or latest_node
                    _merge_graph_update(current_state, event)
                    trace.record_graph_update(event)
                    saved = manager.save(current_state, status="running", latest_node=latest_node, event={"mode": mode, "payload": event})
                    if saved:
                        trace.record_custom_event(saved)
                    yield {"type": "graph_event", "event": event}
        except KeyboardInterrupt:
            # 用户中断：保存中断状态检查点
            saved = manager.save(current_state, status="interrupted", latest_node=latest_node)
            if saved:
                trace.record_custom_event(saved)
                yield {"type": "custom_event", "event": saved}
            trace_event = trace.end(status="interrupted", latest_node=latest_node, final_state=current_state)
            if trace_event:
                yield {"type": "custom_event", "event": trace_event}
            return

        # ── 正常结束 ──
        saved = manager.save(current_state, status="finished", latest_node=latest_node)
        if saved:
            trace.record_custom_event(saved)
            yield {"type": "custom_event", "event": saved}
        trace_event = trace.end(status="finished", latest_node=latest_node, final_state=current_state)
        if trace_event:
            yield {"type": "custom_event", "event": trace_event}
    finally:
        # 确保 MCP 服务器进程在工作流结束后被清理
        if state.mcp_manager is not None:
            state.mcp_manager.shutdown()


def _env_int(name: str, default: int) -> int:
    """从环境变量读取整数值。

    支持容错处理：环境变量不存在、为空或非数字时返回默认值。
    非正整数也会回退到默认值。

    Args:
        name: 环境变量名称。
        default: 默认值。

    Returns:
        解析后的正整数值，无效时返回 default。
    """
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    # 非正整数回退到默认值
    return value if value > 0 else default


def _env_path(name: str) -> Path | None:
    """从环境变量读取文件路径。

    环境变量为空或仅包含空白字符时返回 None。

    Args:
        name: 环境变量名称。

    Returns:
        解析后的 Path 对象（支持 ~ 展开），为空时返回 None。
    """
    raw = os.getenv(name, "").strip()
    return Path(raw).expanduser() if raw else None


def _latest_graph_node(event: Any) -> str | None:
    """从图更新事件中提取最后执行的节点名称。

    LangGraph 的更新事件以节点名称为 key，最后的 key 即为最新执行的节点。
    使用 reversed() 获取字典的最后一个 key（Python 3.7+ 保证字典有序）。

    Args:
        event: LangGraph 图更新事件。

    Returns:
        最后执行的节点名称，事件无效时返回 None。
    """
    # 防御性编程，适应多个节点更新事件
    if isinstance(event, dict) and event:
        return str(next(reversed(event)))
    return None


def _merge_graph_update(state: dict[str, Any], event: Any) -> None:
    """将图更新事件合并到当前状态中。

    LangGraph 的更新事件格式为 {node_name: {key: value, ...}}，
    此函数遍历所有节点的更新并合并到 state 中。
    特殊处理 "messages" 字段：使用 LangGraph 的 add_messages 工具进行消息去重合并。

    Args:
        state: 当前状态字典，会被原地修改。
        event: 图更新事件，可能包含多个节点的状态更新。
    """
    if not isinstance(event, dict):
        return
    for update in event.values():
        if not isinstance(update, dict):
            continue
        for key, value in update.items():
            if key == "messages":
                # 使用 add_messages 进行消息合并（处理 Message 对象的去重和追加）
                state["messages"] = list(add_messages(state.get("messages", []), value))
            else:
                state[key] = value


def _custom_event_needs_checkpoint(event: Any) -> bool:
    """判断自定义事件是否需要触发检查点保存。

    以下情况需要额外保存检查点：
    - 工具执行失败（ok=False）
    - 需要人工审批（requires_approval=True）

    这些情况下保存检查点，使得后续可以从该点恢复执行，
    而不需要从头开始重新运行整个工作流。

    Args:
        event: 自定义事件字典。

    Returns:
        需要保存检查点时返回 True，否则返回 False。
    """
    if not isinstance(event, dict):
        return False
    # 仅 tool_result 类型的事件需要判断
    if event.get("type") != "tool_result":
        return False
    result = event.get("result")
    if not isinstance(result, dict):
        return False
    # 工具执行失败或需要审批
    return result.get("ok") is False or bool(result.get("requires_approval"))


def _final_answer_from_event(event: dict[str, Any]) -> str:
    """从图事件中提取最终回复文本。

    只处理 type="graph_event" 且包含 "final" 节点更新的事件。
    最终回复存储在 final.final_answer 字段中。

    Args:
        event: 包含 {"type": "graph_event", "event": {...}} 结构的事件字典。

    Returns:
        最终回复文本，未找到时返回空字符串。
    """
    if event.get("type") != "graph_event":
        return ""
    payload = event.get("event")
    if not isinstance(payload, dict):
        return ""
    update = payload.get("final")
    if not isinstance(update, dict):
        return ""
    return str(update.get("final_answer") or "")
