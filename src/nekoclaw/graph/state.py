"""NekoAgent 图状态定义模块。

本模块定义了 LangGraph 有状态图（StateGraph）运行时所需的全部数据结构。
核心类 NekoGraphState 是贯穿整个 Agent 工作流的中央状态容器，
各辅助 TypedDict 用于结构化存储子系统数据（待办、验证、记忆等）。
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph import add_messages

from nekoclaw.core.state import RuntimeState


class TodoItem(TypedDict):
    """单个待办事项条目，用于任务分解与进度追踪。"""

    id: str
    content: str
    status: str
    note: str


class VerificationResult(TypedDict):
    """验证命令的执行结果，包含标准输出/错误和退出码。"""

    command: str
    ok: bool
    exit_code: int | None
    stdout: str
    stderr: str


class SourceItem(TypedDict, total=False):
    """检索/搜索返回的单条来源信息，score 为相关性评分。"""

    title: str
    url: str
    content: str
    score: float


class AgentHandoff(TypedDict, total=False):
    """多智能体协作时的交接记录，追踪任务在 Agent 之间的流转。"""

    from_agent: str
    to_agent: str
    instruction: str
    result: str


class VerificationCheck(TypedDict, total=False):
    """单项验证检查的结构化结果（如测试通过/失败及详情）。"""

    name: str
    passed: bool
    detail: str


class CompressionEvent(TypedDict, total=False):
    """上下文压缩事件，记录每次消息窗口裁剪前后的 token 变化。"""

    before_tokens: int
    after_tokens: int
    removed_messages: int
    summary: str
    next_node: str


class LayeredMemory(TypedDict, total=False):
    """分层记忆结构：规则层、工作记忆层、历史摘要存储层。"""

    rules: dict[str, Any]
    working_memory: dict[str, Any]
    history_summary_store: dict[str, Any]


class NekoGraphState(TypedDict, total=False):
    """LangGraph 工作流的中央状态容器。

    所有字段均为可选（total=False），各节点按需读写。
    状态按职责分为以下几组：
      - 任务与计划
      - 消息历史
      - 验证与重试
      - 意图路由
      - 会话管理
      - 研究与来源
      - 多智能体协作
      - 上下文管理与压缩
      - 记忆与元数据
    """

    # ── 任务与计划 ────────────────────────────────────────────
    task: str                           # 用户原始任务描述
    plan_summary: str                   # 任务分解后的计划摘要
    todos: list[TodoItem]               # 待办事项列表，驱动任务进度
    acceptance_criteria: list[str]      # 验收标准，用于最终判定是否通过
    final_answer: str                   # 任务完成后返回给用户的最终回答
    result_summary: str                 # 精简结果摘要（状态 + 核心结果），用于 TUI 状态栏

    # ── 运行时 & 消息历史 ─────────────────────────────────────
    runtime: RuntimeState               # 底层运行时上下文
    messages: Annotated[list[BaseMessage], add_messages]
                                        # 对话消息历史，由 add_messages reducer 自动追加

    # ── 验证与重试 ────────────────────────────────────────────
    verification_commands: list[str]    # 需要执行的验证命令列表
    verification_results: list[VerificationResult]
                                        # 每条验证命令的执行结果
    verification_checks: list[VerificationCheck]
                                        # 结构化的验证检查结果
    passed: bool                        # 当前任务是否通过验证
    attempts: int                       # 已尝试次数
    max_attempts: int                   # 最大允许尝试次数

    # ── 意图路由 ──────────────────────────────────────────────
    intent_route: str                   # 路由决策
    intent_reason: str                  # 路由决策理由
    intent_confidence: float            # 路由置信度（0~1）
    chat_response: str                  # 当意图为闲聊时的直接回复

    # ── 会话管理 ──────────────────────────────────────────────
    session_id: str                     # 当前会话唯一标识
    session_turn: int                   # 当前会话轮次
    session_context: str                # 会话级上下文摘要
    last_actor_summary: str             # 上一个执行节点的摘要

    # ── 研究与来源 ────────────────────────────────────────────
    research_notes: str                 # 研究阶段的笔记/中间结果
    sources: list[SourceItem]           # 检索到的参考来源

    # ── 多智能体协作 ──────────────────────────────────────────
    agent_handoffs: list[AgentHandoff]  # Agent 间的任务交接记录
    code_agent_summary: str             # 代码 Agent 的执行摘要
    verifier_summary: str               # 验证 Agent 的执行摘要

    # ── 上下文管理与压缩 ──────────────────────────────────────
    context_summary: str                # 当前上下文的压缩摘要
    context_token_count: int            # 当前上下文 token 数
    context_token_limit: int            # 上下文 token 上限
    context_should_compress: bool       # 是否需要执行上下文压缩
    context_next_node: str              # 压缩完成后跳转的下一节点
    compression_events: list[CompressionEvent]
                                        # 历史压缩事件记录

    # ── 记忆与元数据 ──────────────────────────────────────────
    memory_snapshot: LayeredMemory      # 分层记忆快照
    history_summary: str                # 长期历史摘要
    last_error: str                     # 最近一次错误信息
    metadata: dict[str, Any]            # 任意扩展元数据
