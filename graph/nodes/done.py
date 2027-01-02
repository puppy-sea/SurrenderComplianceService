"""done_node — ⑩ 本轮收口（固定结束话术，不调 LLM、不抛异常）

规格（plan 2027-01-02-phase5-escalate-resume Task 2）：
- 按 state 是否有 link_url / needs_followup / escalation_reason 生成固定话术
- 默认分支不追加消息：等用户选卡 / 追问答复 / 用户取消等路径上游已给过
  话术（卡片消息、追问问题、确认记录），done 只静默收口
- 分支优先级：escalation_reason > link_url > needs_followup > 默认
- 话术约束：不代用户提交 / 不承诺已办结；跟进话术不写死具体 SLA 分钟数
  （架构文档功能8 工程细节：SLA 数字需与客服侧确认）
"""
from __future__ import annotations

from graph.edges import _must_escalate
from graph.state import SurrenderState

# 固定结束话术（三选一）
DONE_LINK_SENT_TEXT = "退保链接已发送，请在有效期内打开链接完成后续操作，如有疑问可随时联系。"
DONE_FOLLOWUP_TEXT = "您的退保申请已登记，客服人员将在工作时间内联系您并协助处理。"
DONE_ESCALATION_TEXT = "您的诉求已转交人工客服跟进，请稍候。"


def _closing_text(state: SurrenderState) -> str | None:
    """按 state 选择收口话术；都不命中返回 None（静默收口）。"""
    if _must_escalate(state):
        return DONE_ESCALATION_TEXT
    if state.get("link_url"):
        return DONE_LINK_SENT_TEXT
    if state.get("needs_followup"):
        return DONE_FOLLOWUP_TEXT
    return None


async def done_node(state: SurrenderState) -> dict:
    """Node ⑩: 本轮收口话术（无命中分支返回 {}，不改 state）。"""
    text = _closing_text(state)
    if text is None:
        return {}
    return {"messages": [{"role": "assistant", "content": text, "kind": "done"}]}
