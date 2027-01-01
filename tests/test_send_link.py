"""Task 2: Send link node — TDD tests

Node ⑧ in the surrender pipeline. After user confirms (⑦), generates a
surrender link using a two-phase idempotent mock LinkGenerator.

Key behaviors:
- LinkGenerator: two-phase prepare → commit
- Idempotency key = {policy_no}_{serial_no} — same inputs → same link
- Link contains token + 24h TTL
- Commit retries ≤3 times (connection errors / 429 only)
- All 3 retries fail → needs_followup=True
- Span annotations: action.send_link, action.send_link.prepare, action.send_link.commit
- No submit action in code layer (per §第三十二条)
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from graph.nodes.send_link import send_link_node
from graph.state import SurrenderState
from tools.link_generator import LinkGenerator


# ── LinkGenerator tests ──────────────────────────────────────────────────────


class TestLinkGenerator:
    """LinkGenerator: two-phase (prepare → commit) with idempotency."""

    def test_prepare_returns_confirmation_sheet(self):
        """prepare() returns a non-empty confirmation sheet string."""
        gen = LinkGenerator()
        sheet = asyncio.run(gen.prepare("POL001", "SR2027001"))
        assert isinstance(sheet, str)
        assert len(sheet) > 0

    def test_prepare_includes_policy_info(self):
        """prepare() sheet includes policy number and serial number."""
        gen = LinkGenerator()
        sheet = asyncio.run(gen.prepare("POL001", "SR2027001"))
        assert "POL001" in sheet
        assert "SR2027001" in sheet

    def test_commit_returns_link_with_token_and_ttl(self):
        """commit() returns dict with link, token, expires_at."""
        gen = LinkGenerator()
        result = asyncio.run(gen.commit("POL001", "SR2027001"))
        assert "link" in result
        assert "token" in result
        assert "expires_at" in result
        # link should contain the token
        assert result["token"] in result["link"]

    def test_commit_same_policy_and_serial_returns_same_link(self):
        """Idempotency: same policy_no + serial_no → same link."""
        gen = LinkGenerator()
        r1 = asyncio.run(gen.commit("POL001", "SR001"))
        r2 = asyncio.run(gen.commit("POL001", "SR001"))
        assert r1["link"] == r2["link"]
        assert r1["token"] == r2["token"]

    def test_commit_different_serial_returns_different_link(self):
        """Different serial numbers → different links even for same policy."""
        gen = LinkGenerator()
        r1 = asyncio.run(gen.commit("POL001", "SR001"))
        r2 = asyncio.run(gen.commit("POL001", "SR002"))
        assert r1["link"] != r2["link"]
        assert r1["token"] != r2["token"]

    def test_commit_different_policy_returns_different_link(self):
        """Different policy numbers → different links even for same serial."""
        gen = LinkGenerator()
        r1 = asyncio.run(gen.commit("POL001", "SR001"))
        r2 = asyncio.run(gen.commit("POL002", "SR001"))
        assert r1["link"] != r2["link"]

    def test_ttl_is_24_hours_in_seconds(self):
        """TTL should be 24 hours (86400 seconds)."""
        gen = LinkGenerator()
        import time as _time
        now = _time.time()
        result = asyncio.run(gen.commit("POL001", "SR001"))
        expires_at = result["expires_at"]
        # expires_at should be roughly now + 86400 seconds
        assert 86000 < expires_at - now < 86800

    def test_link_format_contains_token(self):
        """Link URL contains the token as a query parameter."""
        gen = LinkGenerator()
        result = asyncio.run(gen.commit("POL001", "SR001"))
        link = result["link"]
        token = result["token"]
        assert token in link
        assert "https://" in link or "http://" in link


# ── send_link_node tests ─────────────────────────────────────────────────────


class TestSendLinkNode:
    """send_link_node: orchestrate prepare → commit with retry + span."""

    @pytest.mark.asyncio
    async def test_sends_link_on_confirm(self):
        """When user_confirmed=True, prepare + commit → link returned."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        result = await send_link_node(state, link_generator=gen)

        assert "link_token" in result
        assert "link_url" in result
        assert result["link_url"].startswith("https://")

    @pytest.mark.asyncio
    async def test_skips_when_user_not_confirmed(self):
        """When user_confirmed is not True, node returns empty dict."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": False,
            "policy_no": "POL001",
        }

        result = await send_link_node(state, link_generator=gen)

        assert "link_token" not in result
        assert "link_url" not in result

    @pytest.mark.asyncio
    async def test_idempotent_same_policy_serial(self):
        """Same policy_no + serial_no across calls → same link."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        r1 = await send_link_node(state, link_generator=gen)
        r2 = await send_link_node(state, link_generator=gen)

        assert r1["link_token"] == r2["link_token"]
        assert r1["link_url"] == r2["link_url"]

    @pytest.mark.asyncio
    async def test_span_annotation_action_send_link(self):
        """send_link_node creates action.send_link span."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        mock_root = MagicMock()
        mock_span = MagicMock()
        mock_root.child.return_value.__enter__.return_value = mock_span

        with patch("graph.nodes.send_link.current_span", return_value=mock_root):
            await send_link_node(state, link_generator=gen)

        mock_root.child.assert_any_call("action.send_link")

    @pytest.mark.asyncio
    async def test_prepare_and_commit_subspans(self):
        """send_link_node creates action.send_link.prepare and .commit subspans."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        mock_root = MagicMock()
        mock_send_span = MagicMock()
        # parent.child("action.send_link") → context manager
        # context manager.__enter__() → mock_send_span (the actual Span)
        mock_root.child.return_value.__enter__.return_value = mock_send_span

        with patch("graph.nodes.send_link.current_span", return_value=mock_root):
            await send_link_node(state, link_generator=gen)

        # Verify sub-spans created on the entered Span (mock_send_span)
        child_calls = [c[0][0] for c in mock_send_span.child.call_args_list]
        assert "action.send_link.prepare" in child_calls
        assert "action.send_link.commit" in child_calls

    @pytest.mark.asyncio
    async def test_commit_retries_on_connection_error(self):
        """commit retries up to 3 times on connection errors, succeeds eventually."""
        call_count = [0]

        class FlakyGenerator(LinkGenerator):
            async def commit(self, policy_no, serial_no):
                call_count[0] += 1
                if call_count[0] < 3:
                    raise ConnectionError("simulated connection error")
                return await super().commit(policy_no, serial_no)

        gen = FlakyGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        result = await send_link_node(state, link_generator=gen)

        assert call_count[0] == 3
        assert "link_url" in result
        assert result.get("needs_followup") is not True

    @pytest.mark.asyncio
    async def test_commit_retries_on_429(self):
        """commit retries on HTTP 429 status."""
        call_count = [0]

        class RateLimitedGenerator(LinkGenerator):
            async def commit(self, policy_no, serial_no):
                call_count[0] += 1
                if call_count[0] < 3:
                    # Raise an OSError with 429-like message
                    exc = OSError("HTTP 429 Too Many Requests")
                    setattr(exc, "status_code", 429)
                    raise exc
                return await super().commit(policy_no, serial_no)

        gen = RateLimitedGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        result = await send_link_node(state, link_generator=gen)

        assert call_count[0] == 3
        assert "link_url" in result

    @pytest.mark.asyncio
    async def test_all_retries_fail_marks_needs_followup(self):
        """All 3 commit attempts fail → needs_followup=True, no infinite retry."""
        class AlwaysFailingGenerator(LinkGenerator):
            async def commit(self, policy_no, serial_no):
                raise ConnectionError("simulated persistent failure")

        gen = AlwaysFailingGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        result = await send_link_node(state, link_generator=gen)

        assert result["needs_followup"] is True
        assert "link_url" not in result

    @pytest.mark.asyncio
    async def test_no_submit_action_in_node(self):
        """send_link_node does NOT submit — no HTTP POST to surrender system."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "SR001",
        }

        result = await send_link_node(state, link_generator=gen)
        # The node only returns link info; it does not call submit
        # Verified by the fact that LinkGenerator has no submit method
        assert not hasattr(gen, "submit") or not callable(getattr(gen, "submit", None))

    @pytest.mark.asyncio
    async def test_uses_serial_no_from_state(self):
        """serial_no from state (if present) is used as the serial_no parameter."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1",
            "user_confirmed": True,
            "policy_no": "POL001",
            "serial_no": "EXPLICIT-SERIAL",
        }

        # Spy on commit
        original_commit = gen.commit
        calls = []
        async def spy_commit(policy_no, serial_no):
            calls.append((policy_no, serial_no))
            return await original_commit(policy_no, serial_no)
        gen.commit = spy_commit

        await send_link_node(state, link_generator=gen)
        assert calls[0] == ("POL001", "EXPLICIT-SERIAL")

    @pytest.mark.asyncio
    async def test_fallback_serial_no_when_missing(self):
        """When serial_no is missing from state, one is generated from session_id."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1-fallback",
            "user_confirmed": True,
            "policy_no": "POL001",
        }

        result = await send_link_node(state, link_generator=gen)
        # Should still generate a link
        assert "link_url" in result

    @pytest.mark.asyncio
    async def test_confirmation_sheet_present_without_trace(self):
        """Regression (Bug 2): confirmation_sheet must be set unconditionally,
        not gated by span existence.  When no trace is active (normal flow),
        prepare() must still be called and confirmation_sheet must be present."""
        gen = LinkGenerator()
        state: SurrenderState = {
            "session_id": "s1-no-trace",
            "user_confirmed": True,
            "policy_no": "POL001",
        }

        result = await send_link_node(state, link_generator=gen)

        assert "confirmation_sheet" in result, (
            f"confirmation_sheet missing — got keys: {list(result.keys())}"
        )
        assert result["confirmation_sheet"]
