"""图节点注册表 — 骨架占位 + 已落地的真节点

替换进度：
- Task 2: intent 真实现 → graph/nodes/intent.py 的 make_intent_node（工厂注入 Gateway）
- Task 3: policy_check 真实现 → graph/nodes/policy_check.py（纯代码，无条件接线）
- Task 4: reason_collect 真实现 → graph/nodes/reason_collect.py（工厂注入 Gateway）
- Phase 4: confirm + send_link 真实现 → graph/nodes/confirm.py + graph/nodes/send_link.py
- Phase 5: escalate 真实现 → graph/nodes/escalate.py（交接包组装）

done 的真实现属于 Phase 5 Task 2（graph/nodes/done.py），在此之前保持占位。
占位函数签名与真实现一致（async，收 SurrenderState 返回增量 dict），
保证 builder 接线在替换前后不变。
"""
from __future__ import annotations

from graph.nodes.confirm import confirm_node
from graph.nodes.escalate import escalate_node
from graph.nodes.intent import keyword_fallback, make_intent_node
from graph.nodes.policy_check import policy_check_node
from graph.nodes.reason_collect import make_reason_collect_node
from graph.nodes.send_link import send_link_node
from graph.state import SurrenderState


async def placeholder_intent(state: SurrenderState) -> dict:
    """占位：不分类、不打 LLM。gateway 未注入时 builder 用它（Task 1 骨架行为）。"""
    return {}


async def placeholder_reason_collect(state: SurrenderState) -> dict:
    """占位：不采集原因。gateway 未注入时 builder 用它（Task 1 骨架行为）。"""
    return {}


async def placeholder_escalate(state: SurrenderState) -> dict:
    """占位：不组装交接包。Phase 3 实现。"""
    return {}


async def placeholder_done(state: SurrenderState) -> dict:
    """占位：本轮收口。Phase 3 实现完成话术。"""
    return {}


__all__ = [
    "make_intent_node",
    "make_reason_collect_node",
    "keyword_fallback",
    "policy_check_node",
    "escalate_node",
    "placeholder_intent",
    "placeholder_reason_collect",
    "placeholder_escalate",
    "placeholder_done",
]


