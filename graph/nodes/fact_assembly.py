"""fact_assembly_node — Node ④ in the surrender pipeline.

Runs three mock tools in parallel (asyncio.gather), each with individual
degradation on failure. Span annotations: tool.calc_sv / tool.get_docs /
tool.policy_terms (injected by @trace_span on each tool).
"""
from __future__ import annotations

import asyncio
import logging

from graph.state import SurrenderState
from tools.calc_sv import calc_surrender_value
from tools.get_docs import get_required_docs
from tools.policy_terms import policy_terms

logger = logging.getLogger(__name__)

# Fallback / degradation values when a tool fails
_DEGRADED_CALC_SV: dict = {
    "应退": "以核保为准",
    "已交": "以核保为准",
    "差额": "以核保为准",
    "阶段": "期后",
}

_DEGRADED_DOCS: list[str] = [
    "投保人有效身份证件",
    "保险合同原件",
    "银行卡或存折",
    "退保申请书",
]

_DEGRADED_TERMS: str = (
    "通用退保条款：退保按保险合同约定执行。"
    "犹豫期内全额退款，犹豫期后按现金价值或未满期保费计算退还。"
    "具体以合同为准。"
)


async def fact_assembly_node(state: SurrenderState) -> dict:
    """Node ④: Assemble policy facts by running three mock tools in parallel.

    Each tool handles its own failure gracefully:
    - calc_sv fails → "以核保为准" / 转人工
    - get_docs fails → 标准兜底清单
    - policy_terms fails → 通用模板

    Args:
        state: Current surrender pipeline state.

    Returns:
        dict with at minimum {"facts": {...}} containing assembled facts.
    """
    policy_no = state.get("policy_no", "unknown")
    in_cooling_off = state.get("in_cooling_off", False)
    cancel_type = "cooling_off" if in_cooling_off else "normal"

    # Infer insurance type from state (set by policy_check), default to "重疾"
    insurance_type = state.get("insurance_type", "重疾")

    # ── parallel gather with individual try/except ──
    sv_task = _try_calc_sv(policy_no, cancel_type)
    docs_task = _try_get_docs(insurance_type, cancel_type)
    terms_task = _try_policy_terms(insurance_type)

    sv_result, docs_result, terms_result = await asyncio.gather(
        sv_task, docs_task, terms_task,
    )

    # ── assemble facts ──
    facts = {
        "surrender_value": sv_result.get("应退", "以核保为准"),
        "total_premium": sv_result.get("已交", "以核保为准"),
        "差额": sv_result.get("差额", "以核保为准"),
        "stage": "犹豫期" if in_cooling_off else "期后",
        "required_docs": docs_result,
        "policy_terms": terms_result,
    }

    return {"facts": facts}


# ── internal helpers ─────────────────────────────────────────────────────────


async def _try_calc_sv(policy_no: str, cancel_type: str) -> dict:
    try:
        return await calc_surrender_value(policy_no, cancel_type)
    except Exception as exc:
        logger.warning("fact_assembly: calc_sv failed, degrading: %r", exc)
        return _DEGRADED_CALC_SV


async def _try_get_docs(insurance_type: str, cancel_type: str) -> list[str]:
    try:
        return await get_required_docs(insurance_type, cancel_type)
    except Exception as exc:
        logger.warning("fact_assembly: get_docs failed, degrading: %r", exc)
        return _DEGRADED_DOCS


async def _try_policy_terms(insurance_type: str) -> str:
    try:
        return await policy_terms(f"{insurance_type}险标准版", "v1.0")
    except Exception as exc:
        logger.warning("fact_assembly: policy_terms failed, degrading: %r", exc)
        return _DEGRADED_TERMS