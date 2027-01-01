"""get_required_docs — mock tool for document checklist.

Returns a list of required document names. Supports ``_fail=True`` for testing
degradation paths.
"""
from __future__ import annotations

from middleware.span import trace_span

# Standard doc checklist by insurance type
_DOC_MAP: dict[str, list[str]] = {
    "重疾": [
        "投保人有效身份证件（原件+复印件）",
        "保险合同原件",
        "银行卡或存折（用于接收退款）",
        "退保申请书",
        "健康告知承诺书（如适用）",
    ],
    "医疗": [
        "投保人有效身份证件",
        "保险合同原件",
        "银行卡信息",
        "退保申请书",
    ],
    "意外": [
        "投保人有效身份证件",
        "保险合同或电子保单",
        "银行卡信息",
        "退保申请书",
    ],
    "寿险": [
        "投保人有效身份证件",
        "保险合同原件",
        "银行卡或存折",
        "退保申请书",
        "受益人变更确认书（如适用）",
    ],
    "年金": [
        "投保人有效身份证件",
        "保险合同原件",
        "银行卡或存折",
        "退保申请书",
        "养老金账户变更申请（如适用）",
    ],
}

_DEFAULT_DOCS: list[str] = [
    "投保人有效身份证件",
    "保险合同原件",
    "银行卡或存折",
    "退保申请书",
]


@trace_span("tool.get_docs")
async def get_required_docs(insurance_type: str, cancel_type: str,
                            _fail: bool = False) -> list[str]:
    """Get the list of required documents for surrender.

    Args:
        insurance_type: One of 重疾/医疗/意外/寿险/年金.
        cancel_type: "cooling_off" or "normal" (not currently used).
        _fail: If True, raises TimeoutError (for testing degradation paths).

    Returns:
        List of required document names.
    """
    if _fail:
        raise TimeoutError("get_docs: request timed out (simulated failure)")

    return _DOC_MAP.get(insurance_type, _DEFAULT_DOCS)