"""build_graph — LangGraph 接线（全部 10 节点真实现）

START → intent → policy_check → reason_collect → fact_assembly →
notice_generation → compliance_gate → confirm → send_link → done。

④ fact_assembly / ⑤ notice_generation / ⑥ compliance_gate are real
node implementations. ⑦ confirm / ⑧ send_link are Phase 4 additions.
⑨ escalate / ⑩ done are Phase 5 additions (real nodes, no longer
placeholders).  The LLM nodes (①③) switch between real gateway and
placeholders based on whether gateway is injected.
"""
from __future__ import annotations

import os

from langgraph.graph import END, START, StateGraph

from graph.edges import (
    route_after_compliance_gate,
    route_after_confirm,
    route_after_fact_assembly,
    route_after_intent,
    route_after_notice_generation,
    route_after_policy_check,
    route_after_reason,
    route_after_send_link,
)
from graph.nodes import (
    make_intent_node,
    make_reason_collect_node,
    # 兼容旧测试的 patch 目标（patch("graph.builder.placeholder_done")）：
    # 这两个占位已不参与接线，仅保留导入名，签名与真节点一致。
    placeholder_done,  # noqa: F401
    placeholder_escalate,  # noqa: F401
    placeholder_intent,
    placeholder_reason_collect,
)
from graph.nodes.compliance_gate import compliance_gate_node
from graph.nodes.confirm import confirm_node
from graph.nodes.done import done_node
from graph.nodes.escalate import escalate_node
from graph.nodes.fact_assembly import fact_assembly_node
from graph.nodes.notice_generation import notice_generation_node
from graph.nodes.policy_check import policy_check_node
from graph.nodes.send_link import send_link_node
from graph.state import SurrenderState


def build_graph(gateway=None, collector=None) -> StateGraph:
    """组装退保链路：START → intent → policy_check → reason_collect
    → fact_assembly → notice_generation → compliance_gate
    → confirm → send_link → done。

    Args:
        gateway: LLM Gateway；None 时 LLM 节点退占位（骨架模式）。
        collector: JsonlCollector；节点 span 落盘用，None 不落盘。

    条件边（转人工条件写死在 graph/edges）：
    - intent → 退保: policy_check / 高风险: escalate / 其余: done
    - policy_check → 通过: reason_collect / 失败: escalate / 等选择: done
    - reason_collect → 完成: fact_assembly / escalation: escalate
    - fact_assembly → 完成: notice_generation / escalation: escalate
    - notice_generation → 完成: compliance_gate / escalation: escalate
    - compliance_gate → 合规: confirm / 不合规: escalate
    - confirm → 确认: send_link / 取消: done
    - send_link → 完成: done
    """
    graph = StateGraph(SurrenderState)

    # ── LLM nodes (①②③) ──
    if gateway is not None:
        intent_callable = make_intent_node(gateway, collector)
        reason_callable = make_reason_collect_node(gateway, collector)
    else:
        intent_callable = placeholder_intent
        reason_callable = placeholder_reason_collect

    graph.add_node("intent", intent_callable)
    graph.add_node("policy_check", policy_check_node)
    graph.add_node("reason_collect", reason_callable)

    # ── Phase 3 nodes (④⑤⑥) ──
    # fact_assembly: pure code, no gateway dependency
    graph.add_node("fact_assembly", fact_assembly_node)
    # notice_generation and compliance_gate: use gateway if available
    if gateway is not None:
        api_key = os.environ.get("DASHSCOPE_API_KEY", "")
        if api_key:
            from rag.factory import create_qa_pipeline

            retriever, assembler = create_qa_pipeline(api_key=api_key)
        else:
            retriever = None
            assembler = None

        async def _notice_gen(state):
            return await notice_generation_node(
                state, gateway=gateway, retriever=retriever, assembler=assembler,
            )

        async def _compliance_gate(state):
            return await compliance_gate_node(state, gateway=gateway)

        graph.add_node("notice_generation", _notice_gen)
        graph.add_node("compliance_gate", _compliance_gate)
    else:
        # Skeleton mode: placeholder nodes that pass through
        async def _placeholder_pass(state):
            return {"notice_text": "placeholder notice", "citations": [],
                    "must_say_items": [], "compliance_pass": True,
                    "repair_count": 0, "violations": []}
        graph.add_node("notice_generation", _placeholder_pass)
        graph.add_node("compliance_gate", _placeholder_pass)

    # ── Phase 5 nodes (⑨⑩) ──
    # escalate: 交接包组装（纯代码）；done: 本轮收口固定话术
    graph.add_node("escalate", escalate_node)
    graph.add_node("done", done_node)

    # ── Phase 4 nodes (⑦⑧) ──
    graph.add_node("confirm", confirm_node)
    # send_link wrapped to inject link_generator (None = default)
    async def _send_link(state):
        return await send_link_node(state)
    graph.add_node("send_link", _send_link)

    # ── wiring ──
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
        {"escalate": "escalate", "fact_assembly": "fact_assembly"},
    )
    graph.add_conditional_edges(
        "fact_assembly",
        route_after_fact_assembly,
        {"escalate": "escalate", "notice_generation": "notice_generation"},
    )
    graph.add_conditional_edges(
        "notice_generation",
        route_after_notice_generation,
        {"escalate": "escalate", "compliance_gate": "compliance_gate"},
    )
    graph.add_conditional_edges(
        "compliance_gate",
        route_after_compliance_gate,
        {"confirm": "confirm", "escalate": "escalate"},
    )
    graph.add_conditional_edges(
        "confirm",
        route_after_confirm,
        {"send_link": "send_link", "done": "done"},
    )
    graph.add_conditional_edges(
        "send_link",
        route_after_send_link,
        {"done": "done"},
    )
    graph.add_edge("escalate", END)
    graph.add_edge("done", END)

    return graph