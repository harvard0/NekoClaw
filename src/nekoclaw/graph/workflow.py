"""工作流构建模块。

本模块负责构建 LangGraph 有状态图（StateGraph）的工作流，定义了 NekoClaw 系统的两种主要工作流：
1. 复杂工作流（complex workflow）：包含规划、上下文监控、压缩、验证等完整流程
2. 入口工作流（entry workflow）：负责意图路由，决定是进入聊天模式还是工作流模式

工作流采用有向图结构，通过节点（node）和边（edge）定义执行流程。
条件边（conditional edge）根据节点输出动态决定下一步执行路径。
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from nekoclaw.graph.nodes import (
    chat_responder_node,
    context_compressor_node,
    context_compressor_route,
    context_monitor_node,
    context_monitor_route,
    final_node,
    intent_route_fn,
    intent_router_node,
    planner_node,
    verifier_node,
)
from nekoclaw.graph.state import NekoGraphState


def build_workflow():
    """构建默认工作流。

    作为工厂函数，返回复杂工作流的编译实例。
    这是系统的主要入口点，用于创建完整的多智能体协作工作流。

    Returns:
        编译后的 LangGraph 图实例，可直接调用 invoke() 或 stream() 执行。

    Example:
        >>> workflow = build_workflow()
        >>> result = workflow.invoke({"task": "创建一个HTML页面"})
    """
    return build_complex_workflow()


def build_complex_workflow():
    """构建复杂工作流图。

    创建包含以下节点的完整工作流：
    - planner: 规划节点，负责任务分解和计划制定
    - context_monitor: 上下文监控节点，检测是否需要压缩
    - context_compressor: 上下文压缩节点，当 token 超限时压缩历史
    - verifier: 验证节点，检查任务完成情况
    - final: 终结节点，生成最终结果

    工作流执行流程：
    1. START -> planner: 开始后进入规划阶段
    2. planner -> context_monitor: 规划完成后检查上下文
    3. context_monitor -> (conditional): 根据监控结果决定下一步
       - 需要压缩 -> context_compressor
       - 验证通过/失败 -> verifier
       - 需要重新规划 -> planner
       - 完成 -> final
    4. context_compressor -> (conditional): 压缩后决定下一步
    5. verifier -> context_monitor: 验证后再次检查上下文
    6. final -> END: 终结

    Returns:
        编译后的 LangGraph 图实例，包含完整的多智能体协作流程。

    Note:
        条件边的路由逻辑由对应的 route 函数定义，这些函数根据节点输出
        动态决定下一步执行路径，实现了灵活的工作流控制。
    """
    graph = StateGraph(NekoGraphState)

    # 添加核心节点
    graph.add_node("planner", planner_node)           # 规划节点
    graph.add_node("context_monitor", context_monitor_node)  # 上下文监控节点
    graph.add_node("context_compressor", context_compressor_node)  # 上下文压缩节点
    graph.add_node("verifier", verifier_node)         # 验证节点
    graph.add_node("final", final_node)               # 终结节点

    # 定义边：START -> planner -> context_monitor
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "context_monitor")

    # context_monitor 的条件边：根据监控结果路由到不同节点
    graph.add_conditional_edges(
        "context_monitor",
        context_monitor_route,  # 路由函数，决定下一步
        {
            "context_compressor": "context_compressor",  # 需要压缩
            "verifier": "verifier",                       # 直接验证
            "planner": "planner",                         # 重新规划
            "final": "final"                              # 直接终结
        },
    )

    # context_compressor 的条件边：压缩后路由
    graph.add_conditional_edges(
        "context_compressor",
        context_compressor_route,  # 路由函数
        {
            "verifier": "verifier",   # 压缩后验证
            "planner": "planner",     # 压缩后重新规划
            "final": "final"          # 压缩后终结
        },
    )

    # verifier -> context_monitor: 验证后再次检查上下文（形成循环）
    graph.add_edge("verifier", "context_monitor")
    # final -> END: 终结节点连接到结束
    graph.add_edge("final", END)

    return graph.compile()


def build_entry_workflow():
    """构建入口工作流图。

    创建负责意图路由的入口工作流，包含以下节点：
    - intent_router: 意图路由节点，判断用户输入类型
    - chat_responder: 聊天响应节点，处理简单对话

    工作流执行流程：
    1. START -> intent_router: 开始后进行意图识别
    2. intent_router -> (conditional): 根据意图类型路由
       - 聊天意图 -> chat_responder
       - 工作流意图 -> END（外部处理）
    3. chat_responder -> END: 聊天响应后结束

    Returns:
        编译后的 LangGraph 图实例，用于处理用户输入的初步路由。

    Note:
        当意图被识别为工作流类型时，入口工作流会直接结束，
        由外部调用者决定是否启动复杂工作流处理。
        这种设计实现了工作流的模块化和可组合性。
    """
    graph = StateGraph(NekoGraphState)

    # 添加路由相关节点
    graph.add_node("intent_router", intent_router_node)   # 意图路由节点
    graph.add_node("chat_responder", chat_responder_node) # 聊天响应节点

    # 定义边：START -> intent_router
    graph.add_edge(START, "intent_router")

    # intent_router 的条件边：根据意图类型路由
    graph.add_conditional_edges(
        "intent_router",
        intent_route_fn,  # 路由函数，返回 "chat_responder" 或 "planner"
        {
            "chat_responder": "chat_responder",  # 聊天意图
            "planner": END                        # 工作流意图，由外部处理
        },
    )

    # chat_responder -> END: 聊天响应后结束
    graph.add_edge("chat_responder", END)

    return graph.compile()
