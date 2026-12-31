"""build_graph — LangGraph 接线（骨架 + 真节点）

条件边是真实现（见 graph/edges/__init__.py）。② 保单核验是纯代码节点，
无条件接线；gateway 未注入时 LLM 节点（①③）用占位函数（Task 1 骨架
行为），注入后换真实现。至此 ①②③ 全部落地。本文件的接线形状保持不变。

checkpoint 策略：build_graph 返回未编译的 StateGraph，由调用方决定
compile(checkpointer=...)——本阶段测试直接 compile()，多轮会话用
MemorySaver（Redis checkpoint 已知不做）。
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from graph.edges import route_after_intent, route_after_policy_check, route_after_reason
from graph.nodes import (
    make_intent_node,
    make_reason_collect_node,
    placeholder_done,
    placeholder_escalate,
    placeholder_intent,
    placeholder_reason_collect,
)
from graph.nodes.policy_check import policy_check_node
from graph.state import SurrenderState


def build_graph(gateway=None, collector=None) -> StateGraph:
    """组装退保链路：START → intent → policy_check → reason_collect → done。

    Args:
        gateway: LLM Gateway；None 时 LLM 节点退占位（骨架模式）。
        collector: JsonlCollector；节点 span 落盘用，None 不落盘。

    条件边（转人工条件写死在 graph/edges）：
    - intent → 退保: policy_check / 高风险: escalate / 其余: done
    - policy_check → 通过: reason_collect / 失败: escalate / 等选择: done
    - reason_collect → escalation_reason: escalate / 完成: done
    """
    graph = StateGraph(SurrenderState)

    if gateway is not None:
        intent_callable = make_intent_node(gateway, collector)
        reason_callable = make_reason_collect_node(gateway, collector)
    else:
        intent_callable = placeholder_intent
        reason_callable = placeholder_reason_collect

    graph.add_node("intent", intent_callable)
    graph.add_node("policy_check", policy_check_node)
    graph.add_node("reason_collect", reason_callable)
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
