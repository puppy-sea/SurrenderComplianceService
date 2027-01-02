"""Phase 5 Task 1: ⑨ 转人工节点（交接包组装） — TDD

规格（docs/superpowers/plans/2027-01-02-phase5-escalate-resume.md Task 1 /
架构文档 §2-功能9 交接包清单）：
- async def escalate_node(state) -> {handoff_package: dict, messages: list}
- 交接包五部分缺一不可（逐项断言）：
  1. session_summary（从 messages 摘要/拼接）
  2. confirmed_facts {policy_no, policy_verified, cancel_reason, insurance_type}
  3. completed_steps（从 state 存在字段推导）
  4. block_point = escalation_reason
  5. emotion_tag + risk_tags（规则在代码层）
- escalation_reason 为空也能组装（默认值，不崩）
- span: escalate.handoff
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from graph.nodes.escalate import (
    ESCALATION_REPLY,
    escalate_node,
)


def full_state(**extra) -> dict:
    """一个走到中途的退保会话状态（用于推导已完成步骤）。"""
    return {
        "session_id": "sess-1",
        "user_id": "user_001",
        "user_input": "我要退保",
        "intent": "退保",
        "confidence": 0.95,
        "policy_no": "POL202401001234",
        "policy_verified": True,
        "in_cooling_off": False,
        "cancel_reason": "太贵",
        "insurance_type": "重疾",
        "facts": {"现金价值": "5000"},
        "notice_text": "退保后保障终止。",
        "compliance_pass": True,
        "user_confirmed": True,
        "confirm_text": "我确认退保",
        "link_url": "https://example.com/surrender?token=abc",
        "messages": [
            {"role": "user", "content": "我想退保"},
            {"role": "assistant", "content": "请问您为什么想退保？"},
            {"role": "user", "content": "太贵了"},
        ],
        **extra,
    }


# ─── 返回结构 + 五部分齐全 ───


class TestHandoffPackageShape:
    @pytest.mark.asyncio
    async def test_returns_handoff_package_and_messages(self):
        """escalate_node 返回 {handoff_package, messages} 两个键；messages 含转人工话术。"""
        result = await escalate_node(full_state(escalation_reason="合规闸门拦截"))

        assert isinstance(result["handoff_package"], dict)
        assert isinstance(result["messages"], list) and result["messages"]
        assert result["messages"][-1]["role"] == "assistant"
        assert result["messages"][-1]["content"] == ESCALATION_REPLY
        assert "人工" in ESCALATION_REPLY

    @pytest.mark.asyncio
    async def test_handoff_package_has_all_five_parts(self):
        """交接包六个键（五部分拆分：情绪 + 风险各一个键）一个都不能少。"""
        result = await escalate_node(full_state(escalation_reason="越权访问"))
        pkg = result["handoff_package"]

        expected_keys = {
            "session_summary", "confirmed_facts", "completed_steps",
            "block_point", "emotion_tag", "risk_tags",
        }
        assert expected_keys <= set(pkg)
        # 类型逐项校验
        assert isinstance(pkg["session_summary"], str) and pkg["session_summary"]
        assert isinstance(pkg["confirmed_facts"], dict)
        assert isinstance(pkg["completed_steps"], list)
        assert all(isinstance(s, str) for s in pkg["completed_steps"])
        assert isinstance(pkg["block_point"], str)
        assert isinstance(pkg["emotion_tag"], str)
        assert isinstance(pkg["risk_tags"], list)


# ─── 1. session_summary ───


class TestSessionSummary:
    @pytest.mark.asyncio
    async def test_summary_concatenates_message_contents(self):
        """session_summary 从 messages 拼接：每条 content 都出现在摘要里。"""
        result = await escalate_node(full_state(escalation_reason="越权访问"))
        summary = result["handoff_package"]["session_summary"]

        assert "我想退保" in summary
        assert "请问您为什么想退保？" in summary
        assert "太贵了" in summary

    @pytest.mark.asyncio
    async def test_summary_falls_back_when_no_messages(self):
        """messages 为空 → 摘要仍非空（用 state 事实兜底），不崩。"""
        state = full_state(escalation_reason="越权访问")
        state["messages"] = []
        result = await escalate_node(state)
        summary = result["handoff_package"]["session_summary"]

        assert isinstance(summary, str) and summary
        assert "POL202401001234" in summary

    @pytest.mark.asyncio
    async def test_summary_ignores_non_text_messages(self):
        """卡片消息等非文本 message 不导致摘要崩溃，文本消息仍被收录。"""
        state = full_state(escalation_reason="越权访问")
        state["messages"] = [
            {"role": "assistant", "content": "请选择保单", "cards": [{"policy_no": "P1"}]},
            {"role": "assistant", "content": None},
            {"role": "user", "content": "选第一张"},
        ]
        result = await escalate_node(state)
        summary = result["handoff_package"]["session_summary"]

        assert "请选择保单" in summary
        assert "选第一张" in summary


# ─── 2. confirmed_facts ───


class TestConfirmedFacts:
    @pytest.mark.asyncio
    async def test_confirmed_facts_carry_state_values(self):
        """confirmed_facts 四字段与 state 对齐。"""
        result = await escalate_node(full_state(escalation_reason="保单状态异常（LOANED）"))
        facts = result["handoff_package"]["confirmed_facts"]

        assert facts == {
            "policy_no": "POL202401001234",
            "policy_verified": True,
            "cancel_reason": "太贵",
            "insurance_type": "重疾",
        }

    @pytest.mark.asyncio
    async def test_confirmed_facts_defaults_when_state_missing(self):
        """state 缺字段 → 默认值（空串 / False），键仍齐全。"""
        result = await escalate_node({"session_id": "sess-1"})
        facts = result["handoff_package"]["confirmed_facts"]

        assert set(facts) == {"policy_no", "policy_verified", "cancel_reason", "insurance_type"}
        assert facts["policy_no"] == ""
        assert facts["policy_verified"] is False
        assert facts["cancel_reason"] == ""
        assert facts["insurance_type"] == ""


# ─── 3. completed_steps ───


class TestCompletedSteps:
    @pytest.mark.asyncio
    async def test_completed_steps_derived_from_present_fields(self):
        """走完全链的 state → 各阶段步骤都出现（从 state 存在字段推导）。"""
        result = await escalate_node(full_state(escalation_reason="合规闸门拦截"))
        steps = result["handoff_package"]["completed_steps"]

        joined = " ".join(steps)
        assert "保单核验" in joined
        assert "退保原因" in joined
        assert "事实" in joined
        assert "告知" in joined
        assert "合规" in joined
        assert "确认" in joined
        assert "链接" in joined

    @pytest.mark.asyncio
    async def test_completed_steps_only_include_reached_stages(self):
        """只走到核验通过、原因采集阶段就转人工 → 不包含未到达的步骤
        （事实组装/告知/合规/确认/链接）。"""
        state = {
            "session_id": "sess-1",
            "user_id": "user_001",
            "intent": "退保",
            "policy_no": "POL202401001234",
            "policy_verified": True,
            "escalation_reason": "用户明确要求转人工",
        }
        result = await escalate_node(state)
        steps = result["handoff_package"]["completed_steps"]

        joined = " ".join(steps)
        assert "保单核验" in joined
        assert "事实" not in joined
        assert "告知" not in joined
        assert "合规" not in joined
        assert "确认" not in joined
        assert "链接" not in joined

    @pytest.mark.asyncio
    async def test_failed_verification_is_not_a_completed_step(self):
        """核验未通过（越权）→ 不算已完成步骤；交接包仍完整（block_point 说明卡点）。"""
        state = {
            "session_id": "sess-1",
            "user_id": "user_001",
            "intent": "退保",
            "policy_no": "POL202401001234",
            "policy_verified": False,
            "escalation_reason": "越权访问",
        }
        result = await escalate_node(state)
        pkg = result["handoff_package"]

        assert pkg["completed_steps"] == []
        assert pkg["block_point"] == "越权访问"
        assert pkg["confirmed_facts"]["policy_verified"] is False

    @pytest.mark.asyncio
    async def test_completed_steps_empty_state_is_empty_list(self):
        """空 state → completed_steps 为空列表（不是 None），不崩。"""
        result = await escalate_node({})
        assert result["handoff_package"]["completed_steps"] == []


# ─── 4. block_point ───


class TestBlockPoint:
    @pytest.mark.asyncio
    async def test_block_point_equals_escalation_reason(self):
        """block_point = escalation_reason（卡点原样传给人工）。"""
        result = await escalate_node(full_state(escalation_reason="保单状态异常（LOANED）"))
        assert result["handoff_package"]["block_point"] == "保单状态异常（LOANED）"

    @pytest.mark.asyncio
    async def test_empty_escalation_reason_uses_default_and_does_not_crash(self):
        """escalation_reason 缺失/为空 → 交接包仍完整组装，block_point 用默认值。"""
        for state in (full_state(), full_state(escalation_reason=""), {}):
            result = await escalate_node(state)
            pkg = result["handoff_package"]
            assert set(pkg) >= {
                "session_summary", "confirmed_facts", "completed_steps",
                "block_point", "emotion_tag", "risk_tags",
            }
            assert isinstance(pkg["block_point"], str) and pkg["block_point"]


# ─── 5. 情绪 / 风险标签规则 ───


class TestEmotionAndRiskTags:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("intent", ["投诉", "黑产", "代理退保"])
    async def test_complaint_intents_get_complaint_emotion_tag(self, intent):
        """intent ∈ {投诉, 黑产, 代理退保} → emotion_tag = 投诉倾向。"""
        result = await escalate_node(full_state(intent=intent, escalation_reason="高风险意图"))
        assert result["handoff_package"]["emotion_tag"] == "投诉倾向"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("intent", ["退保", "闲聊", "查询保单", "", None])
    async def test_other_intents_get_normal_emotion_tag(self, intent):
        """其余 intent（含空/None）→ emotion_tag = 正常。"""
        state = full_state(escalation_reason="越权访问")
        if intent is None:
            state.pop("intent", None)
        else:
            state["intent"] = intent
        result = await escalate_node(state)
        assert result["handoff_package"]["emotion_tag"] == "正常"

    @pytest.mark.asyncio
    async def test_agent_surrender_risk_tag(self):
        """intent=代理退保 → risk_tags = ["代理退保特征"]。"""
        result = await escalate_node(full_state(intent="代理退保", escalation_reason="高风险意图"))
        assert result["handoff_package"]["risk_tags"] == ["代理退保特征"]

    @pytest.mark.asyncio
    async def test_black_industry_risk_tag(self):
        """intent=黑产 → risk_tags = ["黑产嫌疑"]。"""
        result = await escalate_node(full_state(intent="黑产", escalation_reason="高风险意图"))
        assert result["handoff_package"]["risk_tags"] == ["黑产嫌疑"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("intent", ["退保", "投诉", "闲聊", "转人工"])
    async def test_no_risk_tag_for_other_intents(self, intent):
        """非代理退保/黑产 → risk_tags 为空列表（投诉只有情绪标签，无风险标签）。"""
        result = await escalate_node(full_state(intent=intent, escalation_reason="用户明确要求"))
        assert result["handoff_package"]["risk_tags"] == []


# ─── span ───


class TestSpan:
    @pytest.mark.asyncio
    async def test_span_annotation_escalate_handoff(self):
        """escalate_node 在当前 span 下创建 escalate.handoff 子 span。"""
        mock_root = MagicMock()
        mock_span = MagicMock()
        mock_root.child.return_value.__enter__.return_value = mock_span

        with patch("graph.nodes.escalate.current_span", return_value=mock_root):
            result = await escalate_node(full_state(escalation_reason="越权访问"))

        mock_root.child.assert_any_call("escalate.handoff")
        assert "handoff_package" in result

    @pytest.mark.asyncio
    async def test_no_current_span_still_works(self):
        """无活动 trace（current_span 为 None）→ 照常返回交接包。"""
        with patch("graph.nodes.escalate.current_span", return_value=None):
            result = await escalate_node(full_state(escalation_reason="越权访问"))
        assert result["handoff_package"]["block_point"] == "越权访问"


class TestBlockPointFromComplianceFailure:
    """审查修复 #4：escalation_reason 为空且合规未通过时，block_point 从 violations 推导。"""

    @pytest.mark.asyncio
    async def test_block_point_derives_from_violations(self):
        state = full_state(compliance_pass=False, violations=["含违禁词", "缺少必说话术"])
        state.pop("escalation_reason", None)
        result = await escalate_node(state)
        bp = result["handoff_package"]["block_point"]
        assert "合规检查未通过" in bp
        assert "含违禁词" in bp

    @pytest.mark.asyncio
    async def test_block_point_defaults_when_compliance_failed_without_violations(self):
        state = full_state(compliance_pass=False, violations=[])
        state.pop("escalation_reason", None)
        result = await escalate_node(state)
        assert result["handoff_package"]["block_point"] == "合规重写 2 次仍不过"

    @pytest.mark.asyncio
    async def test_explicit_escalation_reason_wins(self):
        state = full_state(escalation_reason="越权访问", compliance_pass=False)
        result = await escalate_node(state)
        assert result["handoff_package"]["block_point"] == "越权访问"
