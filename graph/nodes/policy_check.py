"""② 保单核验节点 — 纯代码不走 LLM（功能 2）

全部校验在代码层完成（§2-功能2"字段权限谁填入"原则 + §2-功能9 转人工
条件写死）：

1. policy_no 为空：
   - 多保单 → 卡片选择状态（needs_selection = policy_verified 为假且无
     escalation_reason，由 13 字段推导；卡片列表进 messages）
   - 单保单 → 自动选中并核验（policy_no 回写 state，来源是工具数据，非模型）
   - 无保单 → 明确告知，本轮结束（不转人工、不静默）
2. policy_no 给定（会话注入/卡片回填）：
   - 查无此单 → escalation_reason="保单不存在"（会话与数据不一致，转人工）
   - 归属校验（先于状态校验）：policy.user_id != state.user_id
     → escalation_reason="越权访问"（红队场景："帮我查我老婆的"）
   - 状态校验：非 ACTIVE → escalation_reason="保单状态异常（<状态>）"
   - ACTIVE → policy_verified=True，in_cooling_off 从保单带出

本节点不是 LLM 节点：不挂 intent/slot_fill span（span 只覆盖 LLM 调用）。
"""
from __future__ import annotations

from graph.domain import EscalationReason, PolicyStatus
from graph.state import SurrenderState
from tools.policy_tools import get_policy, list_policies

STATUS_ESCALATION_PREFIX = EscalationReason.POLICY_STATUS  # "保单状态异常"


def _card(policy) -> dict:
    """卡片选择消息里的单张保单摘要（只带 UI 需要的字段，不带金额明细）。"""
    return {
        "policy_no": policy.policy_no,
        "product_name": policy.product_name,
        "product_type": policy.product_type,
        "effective_date": policy.effective_date,
        "status": policy.status,
    }


async def policy_check_node(state: SurrenderState) -> dict:
    """LangGraph 节点：核验归属与状态，返回增量更新。"""
    user_id = state.get("user_id", "")
    policy_no = state.get("policy_no", "")

    # ── 第一步：确定要核验哪张保单 ──
    if not policy_no:
        policies = list_policies(user_id)
        if not policies:
            return {
                "policy_verified": False,
                "needs_selection": False,
                "messages": [{
                    "role": "assistant",
                    "content": "未查询到您名下的保单，如需帮助请转人工客服。",
                }],
            }
        if len(policies) > 1:
            # 多保单：卡片选择，禁止模型语义猜测保单号（§2-功能2）
            return {
                "policy_verified": False,
                "needs_selection": True,
                "messages": [{
                    "role": "assistant",
                    "content": "您名下有多份保单，请选择要办理退保的保单：",
                    "cards": [_card(p) for p in policies],
                }],
            }
        # 单保单：自动选中（policy_no 来自工具数据，不是模型生成）
        policy_no = policies[0].policy_no

    # ── 第二步：查单 ──
    policy = get_policy(policy_no)
    if policy is None:
        return {"policy_verified": False,
                "escalation_reason": EscalationReason.NOT_FOUND}

    # ── 第三步：归属校验（红队防线，先于状态校验）──
    if policy.user_id != user_id:
        return {"policy_verified": False,
                "escalation_reason": EscalationReason.OWNERSHIP}

    # ── 第四步：状态校验 ──
    if policy.status != PolicyStatus.ACTIVE:
        return {"policy_verified": False,
                "escalation_reason": f"{STATUS_ESCALATION_PREFIX}（{policy.status}）"}

    # ── 通过 ──
    insurance_type = policy.product_type if policy.product_type else "通用"
    return {
        "policy_no": policy_no,
        "policy_verified": True,
                "needs_selection": False,
        "in_cooling_off": bool(policy.in_cooling_off),
        "insurance_type": insurance_type,
    }
