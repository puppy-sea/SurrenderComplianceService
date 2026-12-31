"""build_graph — LangGraph 骨架接线（Task 1）

骨架阶段节点全部是占位函数（见 graph/nodes/__init__.py），条件边是
真实现（见 graph/edges/__init__.py）。后续任务逐个把占位换成真节点，
本文件的接线保持不变。

checkpoint 策略：build_graph 返回未编译的 StateGraph，由调用方决定
compile(checkpointer=...)——本阶段测试直接 compile()，多轮会话用
MemorySaver（Redis checkpoint 已知不做）。
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from graph.edges import route_after_intent, route_after_policy_check, route_after_reason
from graph.nodes import (
    placeholder_done,
    placeholder_escalate,
    placeholder_intent,
    placeholder_policy_check,
    placeholder_reason_collect,
)
from graph.state import SurrenderState


def build_graph() -> StateGraph:
    """组装退保链路骨架：START → intent → policy_check → reason_collect → done。

    条件边（转人工条件写死在 graph/edges）：
    - intent → 退保: policy_check / 高风险: escalate / 其余: done
    - policy_check → 通过: reason_collect / 失败: escalate / 等选择: done
    - reason_collect → escalation_reason: escalate / 完成: done
    """
    graph = StateGraph(SurrenderState)

    graph.add_node("intent", placeholder_intent)
    graph.add_node("policy_check", placeholder_policy_check)
    graph.add_node("reason_collect", placeholder_reason_collect)
    graph.add_node("escalate", placeholder_escalate)
    graph.add_node("done", placeholder_done)

    graph.add_edge(START, "intent")
    graph.add_conditional_edges(
        "intent",
        route_after_intent,
        {"policy_check": "policy_check", "escalate": "escalate", "done": "done"},
    )
    graph.add_conditional_edges(
        "policy_check",
        route_after_policy_check,
        {"reason_collect": "reason_collect", "escalate": "escalate", "done": "done"},
    )
    graph.add_conditional_edges(
        "reason_collect",
        route_after_reason,
        {"escalate": "escalate", "done": "done"},
    )
    graph.add_edge("escalate", END)
    graph.add_edge("done", END)

    return graph
