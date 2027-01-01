"""policy_terms — mock tool for policy terms/conditions lookup.

Returns a human-readable string of policy terms. Supports ``_fail=True``
for testing degradation paths.
"""
from __future__ import annotations

from middleware.span import trace_span

_TERMS_TEMPLATES: dict[str, str] = {
    "重疾险": (
        "重疾险退保条款：\n"
        "1. 犹豫期内（签收保单次日起15日）退保，全额退还已交保费，仅扣工本费（不超过10元）。\n"
        "2. 犹豫期后退保，按保单现金价值退还。现金价值前三年增长较慢，第五年起加速增长。\n"
        "3. 退保后重新投保需重新核保，年龄增长或健康状况变化可能导致加费、免责或拒保。\n"
        "4. 退保后所有重疾保障即时终止。"
    ),
    "医疗险": (
        "医疗险退保条款：\n"
        "1. 犹豫期内退保全额退还已交保费。\n"
        "2. 犹豫期后退保按未满期保费计算退还金额。\n"
        "3. 重新投保医疗险将重新计算等待期（通常30天）。\n"
        "4. 既往症可能在新保单中被列为免责条款。"
    ),
    "意外险": (
        "意外险退保条款：\n"
        "1. 犹豫期内退保全额退还已交保费。\n"
        "2. 犹豫期后退保按未满期天数比例退还保费。\n"
        "3. 退保后意外保障即时终止。"
    ),
    "寿险": (
        "寿险退保条款：\n"
        "1. 犹豫期内退保全额退还已交保费。\n"
        "2. 犹豫期后退保按保单现金价值退还。\n"
        "3. 现金价值逐年递增，长期持有可降低退保损失。\n"
        "4. 退保后身故保障即时终止。"
    ),
    "年金险": (
        "年金险退保条款：\n"
        "1. 犹豫期内退保全额退还已交保费。\n"
        "2. 犹豫期后退保按现金价值计算，可能产生退保费用。\n"
        "3. 提前退保将终止养老金积累。\n"
        "4. 具体退保费用以合同约定为准。"
    ),
}


@trace_span("tool.policy_terms")
async def policy_terms(product: str, version: str | None = None,
                       _fail: bool = False) -> str:
    """Look up policy terms/conditions for a given product.

    Args:
        product: Product name (e.g. "重疾险标准版").
        version: Policy version string (defaults to "v1.0" if None).
        _fail: If True, raises RuntimeError (for testing degradation paths).

    Returns:
        Formatted terms/conditions text.
    """
    if _fail:
        raise RuntimeError("policy_terms: service unavailable (simulated failure)")

    version = version or "v1.0"

    # Match insurance type from product name
    for key in ("重疾", "医疗", "意外", "寿险", "年金"):
        if key in product:
            return f"【{product} v{version}】\n{_TERMS_TEMPLATES.get(key + '险', _TERMS_TEMPLATES.get(key, ''))}"

    # Default
    return f"【{product} v{version}】\n通用退保条款：按保险合同约定执行。犹豫期内全额退款，犹豫期后按现金价值或未满期保费计算退还。具体以合同为准。"