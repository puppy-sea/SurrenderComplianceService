"""条件边路由 — 转人工条件写死在代码里（功能 9，模型无权决定）

全局约束 2 的落点：哪些状态进 escalate 由本模块的纯函数决定，
意图节点/核验节点只产出状态字段，不直接选择路由。

路由表（plan Task 1）：
- intent →(退保) policy_check；intent →(非退保) escalate 或 done
- policy_check →(通过) reason_collect；policy_check →(失败) escalate
- reason_collect →(escalation_reason 置位) escalate；否则 done

统一 fail-closed 规则：任何节点置 ``escalation_reason`` → 一律 escalate，
优先级高于 intent 分类。
"""
from __future__ import annotations

from graph.domain import Intent
from graph.state import SurrenderState

# 高风险意图：直达转人工（功能 9 触发条件的意图侧子集——
# 命中投诉倾向 / 代理退保特征 / 黑产嫌疑 / 用户明确要求）
ESCALATION_INTENTS = frozenset({
    Intent.ESCALATE, Intent.COMPLAINT, Intent.BLACK_INDUSTRY, Intent.AGENT_SURRENDER,
})


def _must_escalate(state: SurrenderState) -> bool:
    """统一 fail-closed 守卫：escalation_reason 置位 → 一律 escalate。
    新增 fail-closed 条件只需改这里，不需要改三个 router。"""
    return bool(state.get("escalation_reason"))


def route_after_intent(state: SurrenderState) -> str:
    """intent 之后的路由：退保 → 核验；高风险类 → 转人工；其余 → done。

    escalation_reason 已置位时无视 intent 一律 escalate（fail-closed）。
    """
    if _must_escalate(state):
        return "escalate"
    intent = state.get("intent", "")
    if intent == "退保":
        return "policy_check"
    if intent in ESCALATION_INTENTS:
        return "escalate"
    return "done"


def route_after_policy_check(state: SurrenderState) -> str:
    """policy_check 之后的路由。

    - escalation_reason 置位（越权访问/保单状态异常）→ escalate
    - policy_verified → reason_collect
    - 其余（多保单 needs_selection，等用户选卡片）→ done 结束本轮
    """
    if _must_escalate(state):
        return "escalate"
    if state.get("policy_verified"):
        return "reason_collect"
    return "done"


def route_after_reason(state: SurrenderState) -> str:
    """reason_collect 之后的路由：采集完成 → fact_assembly；escalation_reason → escalate。"""
    if _must_escalate(state):
        return "escalate"
    return "fact_assembly"


def route_after_fact_assembly(state: SurrenderState) -> str:
    """fact_assembly 之后的路由：escalation → escalate；否则 → notice_generation。"""
    if _must_escalate(state):
        return "escalate"
    return "notice_generation"


def route_after_notice_generation(state: SurrenderState) -> str:
    """notice_generation 之后的路由：escalation → escalate；否则 → compliance_gate。"""
    if _must_escalate(state):
        return "escalate"
    return "compliance_gate"


def route_after_compliance_gate(state: SurrenderState) -> str:
    """compliance_gate 之后的路由：合规且无 escalation → confirm；否则 → escalate。

    Phase 4: 合规 → ⑦ confirm（不再是 done）。"""
    if _must_escalate(state):
        return "escalate"
    if state.get("compliance_pass"):
        return "confirm"
    return "escalate"


def route_after_confirm(state: SurrenderState) -> str:
    """confirm 之后的路由：确认 → send_link；取消/未确认 → done。

    confirm=None 走 done（用户取消不继续发链接）。"""
    if state.get("user_confirmed") is True:
        return "send_link"
    return "done"


def route_after_send_link(state: SurrenderState) -> str:
    """send_link 之后的路由：一律 → done（无论成功或需跟进）。"""
    return "done"
