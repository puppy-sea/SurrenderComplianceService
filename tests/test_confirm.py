"""Task 1: Confirm node — TDD tests

Node ⑦ in the surrender pipeline. After compliance gate passes and notice
is shown, the confirm node generates a fixed prompt and parses the user's
confirmation/cancellation response.

Key behaviors:
- Fixed prompt text with no 诱导追问 (no coaxing language)
- User reply parsed as confirm/cancel → user_confirmed=True/False
- confirm_text records user's original words synchronously (write before return)
- Span annotation: user.confirm
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from graph.nodes.confirm import CONFIRM_PROMPT, confirm_node
from graph.state import SurrenderState


class TestConfirmPrompt:
    """Confirm prompt: fixed text, no coercion/inducement."""

    def test_fixed_prompt_is_set(self):
        """CONFIRM_PROMPT is a non-empty string constant."""
        assert isinstance(CONFIRM_PROMPT, str)
        assert len(CONFIRM_PROMPT) > 0

    def test_prompt_asks_for_confirmation(self):
        """Prompt asks user to confirm they understand consequences."""
        assert "确认" in CONFIRM_PROMPT or "confirm" in CONFIRM_PROMPT.lower()

    def test_no_inducement_phrases_in_prompt(self):
        """Prompt must NOT contain coercive/inducement phrases."""
        forbidden = ["真的要退吗", "建议再想想", "不建议", "劝你", "建议您再考虑",
                     "真的要", "别退", "不建议退保", "请您三思"]
        for phrase in forbidden:
            assert phrase not in CONFIRM_PROMPT, f"诱导追问: '{phrase}' found in prompt"

    def test_prompt_includes_consequences_reference(self):
        """Prompt references that consequences have been shown above."""
        assert "后果" in CONFIRM_PROMPT or "以上" in CONFIRM_PROMPT


class TestConfirmNode:
    """confirm_node: parse user reply, record synchronously."""

    @pytest.mark.asyncio
    async def test_user_confirms_sets_flag_and_records_text(self):
        """User confirms → user_confirmed=True, confirm_text set to user_input."""
        state: SurrenderState = {
            "session_id": "s1",
            "notice_text": "退保后保障终止，现金价值为 5000 元。",
            "compliance_pass": True,
            "user_input": "我确认要退保",
        }

        result = await confirm_node(state)

        assert result["user_confirmed"] is True
        assert result["confirm_text"] == "我确认要退保"

    @pytest.mark.asyncio
    async def test_user_cancels_sets_flag_false(self):
        """User cancels → user_confirmed=False, confirm_text still recorded."""
        state: SurrenderState = {
            "session_id": "s1",
            "notice_text": "退保后保障终止。",
            "compliance_pass": True,
            "user_input": "算了不退了",
        }

        result = await confirm_node(state)

        assert result["user_confirmed"] is False
        assert "confirm_text" in result

    @pytest.mark.asyncio
    async def test_user_says_no_sets_flag_false(self):
        """User explicitly says 'no' → user_confirmed=False."""
        state: SurrenderState = {
            "session_id": "s1",
            "user_input": "不要了",
        }

        result = await confirm_node(state)

        assert result["user_confirmed"] is False

    @pytest.mark.asyncio
    async def test_confirm_text_written_before_return(self):
        """confirm_text is written to the returned dict synchronously (not async)."""
        state: SurrenderState = {
            "session_id": "s1",
            "user_input": "确认退保",
        }

        result = await confirm_node(state)

        # confirm_text must be in the return dict (synchronous write)
        assert "confirm_text" in result
        assert result["confirm_text"] == "确认退保"

    @pytest.mark.asyncio
    async def test_span_annotation_user_confirm(self):
        """confirm_node creates a span named 'user.confirm'."""
        state: SurrenderState = {
            "session_id": "s1",
            "user_input": "确认退保",
        }

        # Use a mock span to verify span name
        mock_root = MagicMock()
        mock_span = MagicMock()
        mock_root.child.return_value.__enter__.return_value = mock_span

        with patch("graph.nodes.confirm.current_span", return_value=mock_root):
            await confirm_node(state)

        # Verify user.confirm span was created
        mock_root.child.assert_any_call("user.confirm")

    @pytest.mark.asyncio
    async def test_no_user_input_defaults_to_false(self):
        """Empty or missing user_input → user_confirmed=False."""
        state: SurrenderState = {
            "session_id": "s1",
        }

        result = await confirm_node(state)

        assert result["user_confirmed"] is False

    @pytest.mark.asyncio
    async def test_confirm_with_hesitation_still_positive(self):
        """User confirms with slight hesitation → still positive confirmation."""
        state: SurrenderState = {
            "session_id": "s1",
            "user_input": "嗯...确认退保吧",
        }

        result = await confirm_node(state)

        # Contains "确认" and doesn't negate → confirmed
        assert result["user_confirmed"] is True
        assert result["confirm_text"] == "嗯...确认退保吧"

    @pytest.mark.asyncio
    async def test_confirm_variants_positive(self):
        """Various positive confirmation phrases are recognized."""
        positive_inputs = [
            "确认",
            "好的，确认退保",
            "是的，退保",
            "行，退吧",
            "可以，退保",
            "确定退保",
            "嗯，退",
            "退",
        ]
        for user_input in positive_inputs:
            state: SurrenderState = {
                "session_id": "s1",
                "user_input": user_input,
            }
            result = await confirm_node(state)
            assert result["user_confirmed"] is True, f"Failed for: '{user_input}'"

    @pytest.mark.asyncio
    async def test_cancel_variants_negative(self):
        """Various cancellation phrases are recognized."""
        negative_inputs = [
            "不退了",
            "算了",
            "取消",
            "不要退保",
            "先不退了",
            "不",
            "我再想想",
            "暂时不退了",
        ]
        for user_input in negative_inputs:
            state: SurrenderState = {
                "session_id": "s1",
                "user_input": user_input,
            }
            result = await confirm_node(state)
            assert result["user_confirmed"] is False, f"Failed for: '{user_input}'"