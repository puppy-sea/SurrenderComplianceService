"""send_link_node — Node ⑧ in the surrender pipeline.

After user confirms (⑦), this node generates a surrender link via the
two-phase LinkGenerator (prepare → commit). Commit failures are retried
up to 3 times for transient errors (connection errors / 429). If all
retries fail, needs_followup is set to True.

Design (plan §2-功能8):
- Two-phase: prepare → commit with idempotency
- Commit retries ≤3 times (connection errors / 429 only)
- All fail → needs_followup=True (no infinite retry)
- No submit action in code layer (per §第三十二条)
- Span: action.send_link with sub-spans prepare/commit
"""
from __future__ import annotations

import asyncio
import logging

from graph.state import SurrenderState
from middleware.span import current_span
from tools.link_generator import LinkGenerator

logger = logging.getLogger(__name__)

# Maximum retry attempts for commit (per plan: ≤3)
MAX_COMMIT_RETRIES = 3

# Module-level singleton for idempotency across graph invocations
_default_link_generator: LinkGenerator | None = None


def _get_default_generator() -> LinkGenerator:
    """Return the module-level singleton LinkGenerator."""
    global _default_link_generator
    if _default_link_generator is None:
        _default_link_generator = LinkGenerator()
    return _default_link_generator

# Retryable error types / patterns
_RETRYABLE_STATUS_CODES = {429}


def _is_retryable(error: Exception) -> bool:
    """Check if an error is retryable (connection error or 429)."""
    if isinstance(error, ConnectionError):
        return True
    # Check for 429 HTTP status
    status = getattr(error, "status_code", None)
    if status in _RETRYABLE_STATUS_CODES:
        return True
    # Also check OSError with 429 message (common in test mocks)
    msg = str(error).lower()
    if "429" in msg or "too many requests" in msg:
        return True
    return False


async def send_link_node(
    state: SurrenderState,
    link_generator: LinkGenerator | None = None,
) -> dict:
    """Node ⑧: Generate and send the surrender link.

    Two-phase protocol:
    1. prepare → confirmation sheet for user
    2. commit → link generation with retry

    Args:
        state: Current surrender pipeline state.
        link_generator: LinkGenerator instance (injected, mock in tests).

    Returns:
        dict with link_token, link_url (if successful) or needs_followup (if failed).
    """
    parent = current_span()

    # Only proceed if user confirmed
    if not state.get("user_confirmed"):
        return {}

    policy_no = state.get("policy_no", "")
    serial_no = state.get("serial_no", state.get("session_id", "unknown"))

    if link_generator is None:
        link_generator = _get_default_generator()

    # ── Span: action.send_link ──
    if parent is not None:
        send_ctx = parent.child("action.send_link")
        with send_ctx as send_span:
            # Phase 1: prepare
            with send_span.child("action.send_link.prepare"):
                confirmation_sheet = await link_generator.prepare(policy_no, serial_no)

            # Phase 2: commit with retry
            with send_span.child("action.send_link.commit"):
                result = await _commit_with_retry(link_generator, policy_no, serial_no)
            # Surface the confirmation sheet to the user (messages appended by caller)
            result["confirmation_sheet"] = confirmation_sheet
    else:
        result = await _commit_with_retry(link_generator, policy_no, serial_no)

    return result


async def _commit_with_retry(
    gen: LinkGenerator,
    policy_no: str,
    serial_no: str,
) -> dict:
    """Commit with up to MAX_COMMIT_RETRIES retries for transient errors.

    Returns:
        dict with link_token, link_url on success, or needs_followup=True on failure.
    """
    last_error: Exception | None = None

    for attempt in range(1, MAX_COMMIT_RETRIES + 1):
        try:
            commit_result = await gen.commit(policy_no, serial_no)
            return {
                "link_token": commit_result["token"],
                "link_url": commit_result["link"],
                "needs_followup": False,
            }
        except Exception as exc:
            last_error = exc
            if not _is_retryable(exc):
                # Non-retryable error → fail immediately, mark for followup
                logger.warning(
                    "send_link: non-retryable error on attempt %d/%d: %s",
                    attempt, MAX_COMMIT_RETRIES, exc,
                )
                break

            logger.warning(
                "send_link: retryable error on attempt %d/%d: %s",
                attempt, MAX_COMMIT_RETRIES, exc,
            )

            if attempt < MAX_COMMIT_RETRIES:
                # Brief backoff before retry
                await asyncio.sleep(0.1 * attempt)

    # All retries exhausted or non-retryable error
    logger.error(
        "send_link: all %d attempts failed for %s/%s, last error: %s",
        MAX_COMMIT_RETRIES, policy_no, serial_no, last_error,
    )
    return {"needs_followup": True}