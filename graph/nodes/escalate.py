"""escalate_node — Node ⑨ 转人工（交接包组装，纯代码不走 LLM）

规格（架构文档 §2-功能9 / plan 2027-01-02-phase5-escalate-resume Task 1）：
- 转人工条件写死在 graph/edges（escalation_reason 守卫 → escalate），
  本节点只负责把"用户前面说过/办过的"整理成交接包，不让转过去的人从零重问
- 交接包五部分（缺一不可）：
  1. session_summary  会话摘要（messages 拼接；空则用 state 事实兜底）
  2. confirmed_facts  {policy_no, policy_verified, cancel_reason, insurance_type}
  3. completed_steps  已完成步骤（从 state 存在字段推导，未到达的不列）
  4. block_point      = escalation_reason（为空用默认值，不崩）
  5. emotion_tag / risk_tags  情绪与风险标签（规则写死在代码层）
- 不调 LLM：交接包是给人工坐席的事实清单，不允许模型润色/编造
- span：escalate.handoff
"""
from __future__ import annotations

from contextlib import nullcontext

from graph.domain import Intent
from graph.edges import ESCALATION_INTENTS
from graph.state import SurrenderState
from middleware.span import current_span

# 转人工固定话术（不承诺具体等待时长——SLA 数字需与客服侧确认）
ESCALATION_REPLY = "已为您转接人工客服，请稍候，人工客服会查看您前面的办理进度。"

# 情绪标签规则（代码层）：这些意图 → 投诉倾向；其余 → 正常
# 从 edges.ESCALATION_INTENTS 派生（去掉"转人工"这个意图本身）——单一来源
_COMPLAINT_INTENTS = frozenset(ESCALATION_INTENTS) - {Intent.ESCALATE}

# 风险标签规则（代码层）：意图 → 标签
_RISK_TAGS_BY_INTENT = {
    Intent.AGENT_SURRENDER: "代理退保特征",
    Intent.BLACK_INDUSTRY: "黑产嫌疑",
}

# escalation_reason 缺失时的默认卡点描述（不崩）
DEFAULT_BLOCK_POINT = "未指定转人工原因"

# (步骤名, state 判据) —— 按办理顺序；只列真正已完成的步骤
# 判据都是"结果字段已落 state"，而非流程位置，故失败/未到达的步骤不会混入
_COMPLETED_STEP_RULES: tuple[tuple[str, tuple[str, object]], ...] = (
    ("保单核验", ("policy_verified", True)),
    ("退保原因采集", ("cancel_reason", None)),      # 非空即完成
    ("退保事实组装", ("facts", None)),               # 非 None 即完成
    ("退保告知", ("notice_text", None)),             # 非空即完成
    ("合规审核", ("compliance_pass", True)),
    ("用户确认", ("user_confirmed", True)),
    ("退保链接发送", ("link_url", None)),            # 非空即完成
)


def _message_text(message) -> str:
    """取一条 message 的可读文本；卡片/None content 返回空串。"""
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    return content.strip() if isinstance(content, str) else ""


def _build_session_summary(state: SurrenderState) -> str:
    """会话摘要：优先拼接 messages；无文本消息时用 state 事实兜底（永不为空）。"""
    lines: list[str] = []
    for message in state.get("messages") or []:
        text = _message_text(message)
        if not text:
            continue
        role = "用户" if message.get("role") == "user" else "客服"
        lines.append(f"{role}：{text}")
    if lines:
        return "\n".join(lines)

    # 兜底：messages 为空/不可读时，用已确认事实拼一句摘要
    parts = []
    policy_no = state.get("policy_no") or ""
    if policy_no:
        parts.append(f"保单 {policy_no}")
    intent = state.get("intent") or ""
    if intent:
        parts.append(f"意图 {intent}")
    insurance_type = state.get("insurance_type") or ""
    if insurance_type:
        parts.append(f"险种 {insurance_type}")
    cancel_reason = state.get("cancel_reason") or ""
    if cancel_reason:
        parts.append(f"退保原因 {cancel_reason}")
    return "，".join(parts) if parts else "暂无会话记录"


def _build_confirmed_facts(state: SurrenderState) -> dict:
    """已确认事实四字段（缺失字段给默认值，键始终齐全）。"""
    return {
        "policy_no": state.get("policy_no") or "",
        "policy_verified": bool(state.get("policy_verified")),
        "cancel_reason": state.get("cancel_reason") or "",
        "insurance_type": state.get("insurance_type") or "",
    }


def _build_completed_steps(state: SurrenderState) -> list[str]:
    """从 state 已有结果字段推导已完成步骤。"""
    steps: list[str] = []
    for label, (field, expected) in _COMPLETED_STEP_RULES:
        value = state.get(field)
        if expected is None:
            done = bool(value)
        else:
            done = value is expected
        if done:
            steps.append(label)
    return steps


def _emotion_tag(intent) -> str:
    """情绪标记：投诉/黑产/代理退保 → 投诉倾向；其余 → 正常。"""
    return "投诉倾向" if intent in _COMPLAINT_INTENTS else "正常"


def _risk_tags(intent) -> list[str]:
    """命中过的风险标签：代理退保 → 代理退保特征；黑产 → 黑产嫌疑。"""
    tag = _RISK_TAGS_BY_INTENT.get(intent)
    return [tag] if tag else []


def _block_point(state: SurrenderState) -> str:
    """当前卡点：优先 escalation_reason；缺失时从合规失败推导（不崩）。"""
    reason = state.get("escalation_reason")
    if reason:
        return reason
    if state.get("compliance_pass") is False:
        violations = state.get("violations") or []
        if violations:
            return f"合规检查未通过：{'；'.join(str(v) for v in violations)}"
        return "合规重写 2 次仍不过"
    return DEFAULT_BLOCK_POINT


def build_handoff_package(state: SurrenderState) -> dict:
    """组装交接包（escalation_reason 为空也能组装，纯函数）。"""
    intent = state.get("intent")
    return {
        "session_summary": _build_session_summary(state),
        "confirmed_facts": _build_confirmed_facts(state),
        "completed_steps": _build_completed_steps(state),
        "block_point": _block_point(state),
        "emotion_tag": _emotion_tag(intent),
        "risk_tags": _risk_tags(intent),
    }


async def escalate_node(state: SurrenderState) -> dict:
    """Node ⑨: 组装交接包并返回转人工话术（不调 LLM）。"""
    parent = current_span()
    span_ctx = parent.child("escalate.handoff") if parent is not None else nullcontext()

    with span_ctx as span:
        package = build_handoff_package(state)
        if span is not None:
            span.attr(
                block_point=package["block_point"],
                emotion_tag=package["emotion_tag"],
                risk_tags=package["risk_tags"],
                completed_step_count=len(package["completed_steps"]),
            )

    return {
        "handoff_package": package,
        "messages": [{"role": "assistant", "content": ESCALATION_REPLY,
                      "kind": "escalation_reply"}],
    }
