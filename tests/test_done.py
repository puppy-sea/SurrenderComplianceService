"""Phase 5 Task 2: ⑩ done 节点（本轮收口话术） TDD

规格（docs/superpowers/plans/2027-01-02-phase5-escalate-resume.md Task 2）：
- async def done_node(state) -> dict：按 state 是否有
  link_url / needs_followup / escalation_reason 生成固定结束话术
- done 不抛异常、返回合理结束状态
- 默认分支（等用户选卡/追问答复/用户取消等本轮已由上游给过话术）不追加消息
  ——旧测试对 messages 做精确相等断言，零破坏
"""
from __future__ import annotations

import pytest

from graph.nodes.done import (
    DONE_ESCALATION_TEXT,
    DONE_FOLLOWUP_TEXT,
    DONE_LINK_SENT_TEXT,
    done_node,
)


def _content(result: dict) -> str:
    messages = result.get("messages") or []
    assert len(messages) == 1
    message = messages[0]
    assert message["role"] == "assistant"
    return message["content"]


class TestDoneBranches:
    @pytest.mark.asyncio
    async def test_link_url_present_sends_link_closing_text(self):
        """成功链路：state 有 link_url → 告知退保链接已发送（固定话术）。"""
        result = await done_node({
            "session_id": "s1",
            "policy_no": "POL202401001234",
            "link_url": "https://example.com/surrender?token=abc",
            "link_token": "abc",
            "needs_followup": False,
        })

        assert _content(result) == DONE_LINK_SENT_TEXT
        assert "链接" in DONE_LINK_SENT_TEXT
        assert "https://" not in DONE_LINK_SENT_TEXT  # 话术里不回显 URL

    @pytest.mark.asyncio
    async def test_needs_followup_uses_followup_text(self):
        """⑧ 三次重试全失败：needs_followup=True → 登记跟进话术（不承诺具体 SLA）。"""
        result = await done_node({
            "session_id": "s1",
            "policy_no": "POL202401001234",
            "needs_followup": True,
            "user_confirmed": True,
        })

        assert _content(result) == DONE_FOLLOWUP_TEXT
        assert "30 分钟" not in DONE_FOLLOWUP_TEXT
        assert "30分钟" not in DONE_FOLLOWUP_TEXT

    @pytest.mark.asyncio
    async def test_escalation_reason_uses_escalation_text(self):
        """state 有 escalation_reason → 转人工收口话术。"""
        result = await done_node({
            "session_id": "s1",
            "escalation_reason": "越权访问",
        })

        assert _content(result) == DONE_ESCALATION_TEXT
        assert "人工" in DONE_ESCALATION_TEXT

    @pytest.mark.asyncio
    async def test_escalation_takes_precedence_over_link(self):
        """escalation_reason 置位优先于其它分支（fail-closed 口径一致）。"""
        result = await done_node({
            "session_id": "s1",
            "escalation_reason": "合规闸门拦截",
            "link_url": "https://example.com/surrender?token=abc",
            "needs_followup": True,
        })

        assert _content(result) == DONE_ESCALATION_TEXT

    @pytest.mark.asyncio
    async def test_link_url_takes_precedence_over_needs_followup(self):
        """有 link_url 同时 needs_followup 误置 → 以已发出的链接为准。"""
        result = await done_node({
            "session_id": "s1",
            "link_url": "https://example.com/surrender?token=abc",
            "needs_followup": True,
        })

        assert _content(result) == DONE_LINK_SENT_TEXT

    @pytest.mark.asyncio
    async def test_default_branch_returns_no_extra_message(self):
        """默认分支（上游已给过追问/卡片/取消话术）→ 不追加 message，不覆盖上游消息。"""
        for state in (
            {"session_id": "s1"},
            {"session_id": "s1", "user_confirmed": False, "confirm_text": "不退了"},
            {"session_id": "s1", "needs_selection": True},
            {"session_id": "s1", "followup_count": 1, "intent": None},
        ):
            result = await done_node(state)
            assert result.get("messages", []) == []

    @pytest.mark.asyncio
    async def test_never_raises_on_missing_or_weird_state(self):
        """done 不抛异常：空 state / 缺字段 / 异常类型值都能收口。"""
        for state in ({}, {"link_url": None}, {"needs_followup": "yes"},
                      {"escalation_reason": ""}):
            result = await done_node(state)
            assert isinstance(result, dict)


class TestDoneTextsAreFixed:
    def test_texts_are_non_empty_constants(self):
        """三条固定话术非空且互不相同（分支可区分）。"""
        texts = {DONE_LINK_SENT_TEXT, DONE_FOLLOWUP_TEXT, DONE_ESCALATION_TEXT}
        assert len(texts) == 3
        assert all(isinstance(t, str) and t for t in texts)

    def test_link_text_does_not_claim_submission(self):
        """话术不代用户提交/不承诺已办结（只到"链接已发送"）。"""
        for forbidden in ("已提交", "已办结", "退保成功", "已退保"):
            assert forbidden not in DONE_LINK_SENT_TEXT

    def test_followup_text_promises_no_specific_sla_number(self):
        """跟进话术不写死具体 SLA 分钟数（架构文档功能8 工程细节）。"""
        assert not any(ch.isdigit() for ch in DONE_FOLLOWUP_TEXT)
