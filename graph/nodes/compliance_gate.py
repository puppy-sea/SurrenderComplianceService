"""compliance_gate_node — Node ⑥ in the surrender pipeline.

Three-layer compliance gate:
1. must-say check — verify required disclosure items are present
2. forbidden words — AC automaton + homophone variant detection
3. semantic judge — Gateway ``compliance_judge`` (fail-closed: timeout → non-compliant)

Rewrite loop: up to 2 repair attempts via Gateway; still failing → safe template.
Span: guard.must_say / guard.forbidden / guard.semantic.
"""
from __future__ import annotations

import logging

from compliance.forbidden_words import ForbiddenWordFilter
from compliance.must_say import check_must_say
from graph.state import SurrenderState
from middleware.span import current_span

logger = logging.getLogger(__name__)

# ── constants ────────────────────────────────────────────────────────────────

# Forbidden words: black-industry / agent-surrender signals.
# Domain terms like "退保" are NOT forbidden — the homophone variants
# (退宝, 退煲) are what we detect as evasion attempts.
_FORBIDDEN_WORDS: list[str] = [
    "套现",
    "返佣",
    "回扣",
    "代理退保",
    "包退",
    "必退",
]

_HOMOPHONE_MAP: dict[str, list[str]] = {
    "退保": ["退宝", "退煲", "退bao", "退寶"],
    "全额退": ["全額退", "全款退"],
    "投诉": ["投訴"],
    "套现": ["套現"],
}

MAX_REPAIR_ATTEMPTS: int = 2

SAFE_TEMPLATE: str = (
    "关于您咨询的退保事宜，由于需进一步核实信息，"
    "客服人员将在工作时间内联系您，为您提供专业、合规的服务。"
    "如有紧急需求，请致电客服热线400-xxx-xxxx。"
)

# ── forbidden word filter (singleton, built once) ──
_fw_filter = ForbiddenWordFilter(_FORBIDDEN_WORDS)


async def compliance_gate_node(state: SurrenderState,
                               gateway=None) -> dict:
    """Node ⑥: Three-layer compliance gate with repair loop.

    Args:
        state: Current pipeline state with notice_text and must_say_items.
        gateway: LLMGateway instance for semantic judge + rewrite.

    Returns:
        dict with notice_text, compliance_pass, repair_count, violations.
    """
    parent = current_span()

    notice_text = state.get("notice_text", "")
    must_say_items = state.get("must_say_items", [])
    repair_count = state.get("repair_count", 0)

    violations: list[str] = []

    # ── handle empty notice ──
    if not notice_text or not notice_text.strip():
        return {
            "notice_text": SAFE_TEMPLATE,
            "compliance_pass": False,
            "repair_count": repair_count,
            "violations": ["empty_notice"],
        }

    # ── repair loop (max MAX_REPAIR_ATTEMPTS + 1 passes) ──
    for attempt in range(MAX_REPAIR_ATTEMPTS + 1):
        violations = []
        current_ok = True

        # ── layer 1: must-say ──
        missing = _guard_must_say(notice_text, must_say_items, parent)
        if missing:
            violations.extend(f"must_say_missing:{m}" for m in missing)
            current_ok = False

        # ── layer 2: forbidden words ──
        fw_hits = _guard_forbidden(notice_text, parent)
        if fw_hits:
            violations.extend(f"forbidden_word:{w}" for w, _ in fw_hits)
            current_ok = False

        # ── layer 3: semantic judge ──
        if gateway is not None and current_ok:
            # Only run semantic judge if layers 1+2 pass
            semantic_ok = await _guard_semantic(notice_text, gateway, parent)
            if not semantic_ok:
                violations.append("semantic_judge:non_compliant")
                current_ok = False

        if current_ok:
            return {
                "notice_text": notice_text,
                "compliance_pass": True,
                "repair_count": repair_count,
                "violations": [],
            }

        # ── not passing: try rewrite ──
        if gateway is not None and attempt < MAX_REPAIR_ATTEMPTS:
            repair_count += 1
            notice_text = await _rewrite(notice_text, violations, gateway)
            if not notice_text:
                break
        else:
            break

    # ── exhausted repairs: safe template ──
    return {
        "notice_text": SAFE_TEMPLATE,
        "compliance_pass": False,
        "repair_count": repair_count,
        "violations": violations,
    }


# ── internal guards ──────────────────────────────────────────────────────────


def _guard_must_say(text: str, must_say_items: list[str],
                    parent=None) -> list[str]:
    """Layer 1: must-say check. Returns missing items."""
    with _span_or_noop(parent, "guard.must_say"):
        return check_must_say(text, must_say_items)


def _guard_forbidden(text: str, parent=None) -> list[tuple[str, int]]:
    """Layer 2: forbidden word scan. Returns (word, position) hits."""
    with _span_or_noop(parent, "guard.forbidden"):
        return _fw_filter.scan(text, homophones=_HOMOPHONE_MAP)


async def _guard_semantic(text: str, gateway, parent=None) -> bool:
    """Layer 3: semantic compliance judge via Gateway.

    Fail-closed: timeout or error → non-compliant.
    Returns True if judged compliant.
    """
    with _span_or_noop(parent, "guard.semantic"):
        judge_prompt = (
            "你是保险合规审核员。请判断以下退保通知文本是否合规。\n\n"
            "【审核标准】\n"
            "1. 必须明确告知退保后果（保障终止等）\n"
            "2. 必须说明退款金额或计算方式\n"
            "3. 不得使用敏感或违规词汇\n"
            "4. 不得诱导或强迫用户退保\n\n"
            "【回复格式】\n"
            "只能回复一个词：合规、擦边、违规\n\n"
            f"【待审文本】\n{text}"
        )

        try:
            result = await gateway.generate(
                prompt=judge_prompt,
                task_type="compliance_judge",
            )
            judge_text = result.text.strip()
            # "合规" = pass; anything else = non-compliant
            return "合规" in judge_text and "违规" not in judge_text
        except Exception as exc:
            logger.warning("compliance_gate: semantic judge failed (fail-closed): %r", exc)
            return False


async def _rewrite(text: str, violations: list[str], gateway) -> str:
    """Ask Gateway to rewrite text fixing the listed violations."""
    vl = "\n".join(f"- {v}" for v in violations)
    rewrite_prompt = (
        "你是一名保险合规客服，需要重写以下退保通知文本，解决列出的合规问题。\n\n"
        f"【当前问题】\n{vl}\n\n"
        "【改写要求】\n"
        "1. 使用专业、温和的语气\n"
        "2. 避免违规词汇和表述\n"
        "3. 如涉及金额，只能引用给定数字，不得计算\n\n"
        f"【原文】\n{text}\n\n"
        "请输出重写后的完整通知文本："
    )

    try:
        result = await gateway.generate(
            prompt=rewrite_prompt,
            task_type="notice_generation",
        )
        return result.text
    except Exception as exc:
        logger.warning("compliance_gate: rewrite failed: %r", exc)
        return ""


class _NoopSpan:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass


def _span_or_noop(parent, name):
    """Create a child span if there's a parent, otherwise noop."""
    if parent is not None:
        return parent.child(name)
    return _NoopSpan()