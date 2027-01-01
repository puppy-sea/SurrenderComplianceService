"""build_graph — LangGraph 接线（骨架 + 真节点 + Phase 3 nodes）

START → intent → policy_check → reason_collect → fact_assembly →
notice_generation → compliance_gate → done/escalate.

④ fact_assembly / ⑤ notice_generation / ⑥ compliance_gate are real
node implementations. The LLM nodes (①③) switch between real gateway and
placeholders based on whether gateway is injected.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from langgraph.graph import END, START, StateGraph

from graph.edges import (
    route_after_compliance_gate,
    route_after_fact_assembly,
    route_after_intent,
    route_after_notice_generation,
    route_after_policy_check,
    route_after_reason,
)
from graph.nodes import (
    make_intent_node,
    make_reason_collect_node,
    placeholder_done,
    placeholder_escalate,
    placeholder_intent,
    placeholder_reason_collect,
)
from graph.nodes.compliance_gate import compliance_gate_node
from graph.nodes.fact_assembly import fact_assembly_node
from graph.nodes.notice_generation import notice_generation_node
from graph.nodes.policy_check import policy_check_node
from graph.state import SurrenderState


def build_graph(gateway=None, collector=None) -> StateGraph:
    """组装退保链路：START → intent → policy_check → reason_collect
    → fact_assembly → notice_generation → compliance_gate → done。

    Args:
        gateway: LLM Gateway；None 时 LLM 节点退占位（骨架模式）。
        collector: JsonlCollector；节点 span 落盘用，None 不落盘。

    条件边（转人工条件写死在 graph/edges）：
    - intent → 退保: policy_check / 高风险: escalate / 其余: done
    - policy_check → 通过: reason_collect / 失败: escalate / 等选择: done
    - reason_collect → 完成: fact_assembly / escalation: escalate
    - fact_assembly → 完成: notice_generation / escalation: escalate
    - notice_generation → 完成: compliance_gate / escalation: escalate
    - compliance_gate → 合规: done / 不合规: escalate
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
            from rag.embeder import EmbeddingClient
            from rag.qa import QAAssembler
            from rag.retrievers import HybridRetriever
            from rag.store import VectorStore

            store = VectorStore()
            embeder = EmbeddingClient(api_key=api_key)
            data_path = Path(__file__).parent.parent / "data" / "compliance_scripts.json"
            scripts = json.loads(data_path.read_text(encoding="utf-8"))
            fallback = next((s for s in scripts if s.get("stage") == "fallback"), scripts[0])
            fallback_doc = {
                "text": fallback.get("content", ""),
                "citation_id": fallback.get("citation", "script_fallback_001"),
            }
            retriever = HybridRetriever(store=store, docs=[
                {"text": s["content"], "citation_id": s["citation"],
                 "category": s.get("category", ""), "stage": s.get("stage", ""),
                 "insurance_type": s.get("insurance_type", ""),
                 "version": s.get("version", "v1.0")}
                for s in scripts
            ], embeder=embeder)
            assembler = QAAssembler(fallback_script=fallback_doc)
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

    graph.add_node("escalate", placeholder_escalate)
    graph.add_node("done", placeholder_done)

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
        {"escalate": "escalate", "done": "done"},
    )
    graph.add_edge("escalate", END)
    graph.add_edge("done", END)

    return graph