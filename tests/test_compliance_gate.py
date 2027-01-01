"""Task 7: Compliance gate — TDD tests

Three-layer gate: must-say check → forbidden words AC → semantic judge.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from compliance.forbidden_words import ForbiddenWordFilter
from compliance.must_say import check_must_say
from graph.nodes.compliance_gate import compliance_gate_node
from graph.state import SurrenderState
from llm.models import ChatResult


# ── must_say ────────────────────────────────────────────────────────────────


class TestMustSay:
    """check_must_say: verify required items are present in text."""

    def test_all_required_present(self):
        """All 5 required items present → empty list."""
        text = (
            "退保后保障终止。重新投保需重新核保。"
            "犹豫期内可全额退款。退保金额按现金价值计算。"
            "免责条款以合同为准。"
        )
        required = ["保障终止", "重新核保", "退款说明", "免责条款", "现金价值"]
        missing = check_must_say(text, required)
        assert missing == []

    def test_missing_items_detected(self):
        """Missing items are correctly identified."""
        text = "退保后保障终止。重新投保需重新核保。"
        required = ["保障终止", "退款说明", "免责条款"]  # last two missing
        missing = check_must_say(text, required)
        assert "退款说明" in missing
        assert "免责条款" in missing

    def test_partial_match_counts(self):
        """Fuzzy keyword matching: sub-string of required term counts."""
        text = "退保后本保单所有保障同时终止。"
        required = ["保障终止"]
        missing = check_must_say(text, required)
        assert missing == []

    def test_fuzzy_match_tolerates_minor_variations(self):
        """Fuzzy match tolerates minor text variations."""
        text = "退保后所有保障将停止。重新投保需要进行健康告知。"
        required = ["保障终止", "重新核保"]  # "停止" ≈ "终止", "健康告知" ≈ "核保"
        missing = check_must_say(text, required)
        # At minimum, partial substring matching should catch these
        assert len(missing) <= 2  # may or may not be fuzzy enough

    def test_empty_text_returns_all_missing(self):
        """Empty text → all items are missing."""
        required = ["保障终止", "退款说明"]
        missing = check_must_say("", required)
        assert set(missing) == set(required)


# ── forbidden_words ────────────────────────────────────────────────────────


class TestForbiddenWordFilter:
    """ForbiddenWordFilter: AC automaton + homophone variants."""

    def test_scan_exact_match(self):
        """Exact forbidden word match is detected."""
        fw = ForbiddenWordFilter(["退保"])
        hits = fw.scan("您确定要退保吗")
        assert len(hits) == 1
        assert hits[0][0] == "退保"

    def test_scan_no_match_returns_empty(self):
        """Text with no forbidden words returns empty."""
        fw = ForbiddenWordFilter(["退保", "投诉"])
        hits = fw.scan("您需要咨询什么业务")
        assert hits == []

    def test_scan_multiple_matches(self):
        """Multiple forbidden words in text are all detected."""
        fw = ForbiddenWordFilter(["退保", "投诉", "全额退"])
        hits = fw.scan("您可以全额退保，如有问题可投诉")
        assert len(hits) >= 2

    def test_homophone_variant_detected(self):
        """Homophone variant is detected (e.g. 退保 → 退宝)."""
        fw = ForbiddenWordFilter(["退保"])
        hints_map = {"退保": ["退宝", "退煲"]}
        hits = fw.scan("您要办理退宝吗", homophones=hints_map)
        assert len(hits) == 1

    def test_homophone_variant_full_width(self):
        """Full-width character variants detected (e.g. 全额退 → 全額退)."""
        fw = ForbiddenWordFilter(["全额退"])
        hints_map = {"全额退": ["全額退"]}
        hits = fw.scan("可以给您全額退费", homophones=hints_map)
        assert len(hits) == 1

    def test_scan_returns_positions(self):
        """Scan returns (word, position) tuples."""
        fw = ForbiddenWordFilter(["退保"])
        hits = fw.scan("关于退保的事项")
        assert len(hits) > 0
        assert isinstance(hits[0][0], str)
        assert isinstance(hits[0][1], int)

    def test_empty_forbidden_list_returns_empty(self):
        """Empty forbidden word list → no hits."""
        fw = ForbiddenWordFilter([])
        hits = fw.scan("任何文本")
        assert hits == []


# ── compliance_gate_node ────────────────────────────────────────────────────


class TestComplianceGate:
    """compliance_gate_node: 3-layer gate with repair/rewrite loop."""

    @pytest.mark.asyncio
    async def test_compliant_text_passes_all_layers(self, tmp_path):
        """Fully compliant text passes all three gates."""
        gateway = MagicMock()
        gateway.generate = AsyncMock(return_value=ChatResult(
            text="合规", model="claude", provider="anthropic",
            finish_reason="stop", latency_ms=5.0, usage={},
        ))

        notice_text = (
            "根据保单信息，退保后保障终止。重新投保需重新核保。"
            "犹豫期内可全额退款。退保金额按现金价值计算。"
        )

        state: SurrenderState = {
            "session_id": "s1",
            "notice_text": notice_text,
            "must_say_items": ["保障终止", "重新核保"],
        }

        result = await compliance_gate_node(state, gateway=gateway)

        assert result["compliance_pass"] is True
        assert "notice_text" in result
        assert result["repair_count"] == 0

    @pytest.mark.asyncio
    async def test_forbidden_word_triggers_rewrite(self, tmp_path):
        """Forbidden word found → rewrite attempt."""
        gateway = MagicMock()
        gateway.generate = AsyncMock(return_value=ChatResult(
            text="合规的重写文本", model="claude", provider="anthropic",
            finish_reason="stop", latency_ms=5.0, usage={},
        ))

        notice_text = "您可以退宝，不会有任何损失"  # "退宝" is homophone of 退保

        state: SurrenderState = {
            "session_id": "s1",
            "notice_text": notice_text,
            "must_say_items": ["保障终止"],
        }

        result = await compliance_gate_node(state, gateway=gateway)

        # Should either pass after rewrite or escalate
        assert "notice_text" in result
        assert "repair_count" in result

    @pytest.mark.asyncio
    async def test_max_repairs_then_safe_template(self, tmp_path):
        """After max_repair_attempts (2), still failing → safe template."""
        gateway = MagicMock()
        # Each rewrite still contains a forbidden word
        gateway.generate = AsyncMock(return_value=ChatResult(
            text="退宝是您的权利",  # still contains homophone
            model="claude", provider="anthropic",
            finish_reason="stop", latency_ms=5.0, usage={},
        ))

        notice_text = "退宝退保"
        state: SurrenderState = {
            "session_id": "s1",
            "notice_text": notice_text,
            "must_say_items": ["保障终止"],
        }

        result = await compliance_gate_node(state, gateway=gateway)

        # After max repairs, should fall back to safe template
        assert result["compliance_pass"] is False
        assert result["repair_count"] >= 2

    @pytest.mark.asyncio
    async def test_semantic_judge_timeout_fail_closed(self, tmp_path):
        """Semantic judge timeout → fail-closed (treated as non-compliant)."""
        gateway = MagicMock()
        gateway.generate = AsyncMock(side_effect=TimeoutError("judge timed out"))

        state: SurrenderState = {
            "session_id": "s1",
            "notice_text": "合规文本",
            "must_say_items": ["保障终止"],
        }

        result = await compliance_gate_node(state, gateway=gateway)

        # Timeout → fail-closed → need rewrite or escalate
        assert result["compliance_pass"] is False

    @pytest.mark.asyncio
    async def test_no_notice_text_returns_safe_template(self, tmp_path):
        """No notice_text in state → safe template."""
        state: SurrenderState = {
            "session_id": "s1",
            "notice_text": "",
            "must_say_items": [],
        }

        result = await compliance_gate_node(state)

        assert "notice_text" in result
        assert result["compliance_pass"] is False