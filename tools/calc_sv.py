"""calc_surrender_value — mock tool for surrender value calculation.

Returns {应退, 已交, 差额, 阶段}. Supports ``_fail=True`` for testing degradation.
"""
from __future__ import annotations

from middleware.span import trace_span


@trace_span("tool.calc_sv")
async def calc_surrender_value(policy_id: str, cancel_type: str,
                               _fail: bool = False) -> dict:
    """Calculate surrender value for a given policy.

    Args:
        policy_id: Policy number (e.g. "P001").
        cancel_type: "cooling_off" (犹豫期) or "normal" (期后).
        _fail: If True, raises RuntimeError (for testing degradation paths).

    Returns:
        dict with keys: 应退 (refund amount), 已交 (total paid),
        差额 (difference), 阶段 (stage label).
    """
    if _fail:
        raise RuntimeError("calc_sv: service unavailable (simulated failure)")

    # Create deterministic but varied results based on policy_id
    # Use hash of policy_id for variety
    base = sum(ord(c) for c in policy_id) * 1000

    if cancel_type == "cooling_off":
        total = base + 5000
        return {
            "应退": total,
            "已交": total,
            "差额": 0,
            "阶段": "犹豫期",
        }
    else:
        total = base + 5000
        refund = int(total * 0.75)
        return {
            "应退": refund,
            "已交": total,
            "差额": total - refund,
            "阶段": "期后",
        }