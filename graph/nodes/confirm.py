"""confirm_node — Node ⑦ in the surrender pipeline.

After compliance gate (⑥) passes and the notice is shown, this node presents
a one-time confirmation prompt and parses the user's reply.

Design (plan §2-功能7):
- Fixed prompt text — no 诱导追问 (no coaxing/coercive language)
- User's original reply is synchronously written to confirm_text before return
- Span annotation: user.confirm
"""
from __future__ import annotations

import logging

from graph.state import SurrenderState
from middleware.span import current_span

logger = logging.getLogger(__name__)

# Fixed confirmation prompt — per plan, no 诱导追问 / coaxing language
# (§2-功能7: one-shot confirmation, not secondary pressure)
CONFIRM_PROMPT = "以上是退保的全部后果，您确认要办理退保吗？"

# Positive confirmation keywords — user is confirming
_CONFIRM_KEYWORDS = (
    "确认", "好的", "是的", "行", "可以", "确定", "嗯",
    "退", "退保", "退吧",
)

# Negative / cancellation keywords — user is backing out
_CANCEL_KEYWORDS = (
    "不退了", "算了", "取消", "不要", "不",
    "先不", "暂时不", "再想想", "不退了",
)


async def confirm_node(state: SurrenderState) -> dict:
    """Node ⑦: One-time confirmation with synchronous recording.

    Parses user_input to determine if the user confirms or cancels.
    The user's original words are recorded to confirm_text synchronously
    before the function returns (per §第三十五条 audit trail requirement).

    Args:
        state: Current surrender pipeline state. Expected fields:
            - user_input: user's reply to the confirmation prompt
            - notice_text: (optional) the notice shown before confirmation

    Returns:
        dict with:
            - user_confirmed: True if user confirmed, False otherwise
            - confirm_text: user's original reply text (synchronous write)
    """
    parent = current_span()
    if parent is not None:
        confirm_span = parent.child("user.confirm")
    else:
        confirm_span = _NoopSpan()

    with confirm_span:
        user_input = (state.get("user_input") or "").strip()
        user_confirmed = _parse_confirmation(user_input)

        result = {
            "user_confirmed": user_confirmed,
            "confirm_text": user_input,  # synchronous write, per §第三十五条
        }

    return result


def _parse_confirmation(text: str) -> bool:
    """Parse user input to determine confirmation intent.

    Strategy: scan for cancellation keywords first (fail-closed), then
    check for positive confirmation keywords.

    Args:
        text: User input text (already stripped).

    Returns:
        True if user confirms, False if user cancels or is ambiguous.
    """
    if not text:
        return False

    # Check cancellation first — explicit "no" or "cancel" overrides
    # any accidental keyword overlap
    for kw in _CANCEL_KEYWORDS:
        if kw in text:
            return False

    # Check positive confirmation keywords
    for kw in _CONFIRM_KEYWORDS:
        if kw in text:
            return True

    # Ambiguous / no keyword match → conservatively treat as not confirmed
    return False


class _NoopSpan:
    """No-op span context manager when there's no active trace."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def child(self, name):
        return _NoopSpan()