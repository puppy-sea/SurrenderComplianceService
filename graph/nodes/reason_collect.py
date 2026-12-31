"""③ 退保原因采集节点 — 5 类抽取，只追问一次（功能 3）

行为规格（§2-功能3）：
- Gateway task_type="slot_fill"，deadline=now+1s，输出 JSON {reason, confidence}
- 抽到具体原因（太贵/不需要/换产品/服务不满）→ 直接 cancel_reason
- 抽不出（模型给"其他" / 输出非 JSON / 自造类别 / Gateway 异常）：
  - 没问过 → 固定话术问一句（"方便说一下为什么想退吗？"）
  - 问过 → cancel_reason="其他"，不追问第二次（退保是法定权利，
    第四十条禁止流程阻却）
- span：节点自建 trace（turn → slot_fill），attrs: reason / confidence / degraded；
  degraded=True 只表示 LLM 路径失败（异常/非 JSON/自造类别），
  模型合法地回答"其他"不算 degraded

"问过没有"怎么记（13 字段契约内）：followup_count 是意图节点的澄清计数，
每轮被 intent 采用路径清零，不能复用；这里从 messages 里扫原因问题
是否出现过——问题文本留在会话转录里，本身就是"已问过"的事实。
"""
from __future__ import annotations

import logging
import time
import uuid

from middleware.collector import JsonlCollector
from middleware.span import finish_trace, start_trace

from graph.nodes._llm_json import parse_json_object, parse_confidence
from graph.nodes.prompts.reason import REASON_CLASSES, build_reason_prompt
from graph.state import SurrenderState

logger = logging.getLogger(__name__)

# slot_fill 预算 1s（plan Task 4）
REASON_DEADLINE_SECONDS = 1.0
# 问一次的固定话术（§2-功能3）
REASON_QUESTION = "方便说一下为什么想退吗？"


def _reason_already_asked(messages: list) -> bool:
    """messages 里出现过原因问题 → 已问过（不再问第二次）。
    按 kind 匹配，不扫文本——文案改了不影响合规行为。"""
    return any(
        isinstance(m, dict) and m.get("kind") == "reason_question"
        for m in (messages or [])
    )


def _parse_reason_json(text: str) -> dict | None:
    """解析模型输出 → {reason, confidence}；reason 允许"其他"。

    非 JSON / 非 dict / reason 不在 REASON_CLASSES → None（视为 LLM 路径失败）。
    confidence 缺失/非法按 0（仅进 span attrs，不参与决策）。
    """
    raw = parse_json_object(text)
    if raw is None:
        return None
    reason = raw.get("reason")
    if reason not in REASON_CLASSES:
        return None
    return {"reason": reason, "confidence": parse_confidence(raw.get("confidence"))}


def make_reason_collect_node(gateway, collector: JsonlCollector | None = None):
    """工厂：闭包注入 Gateway（与可选 span 落盘 collector），返回 LangGraph 节点。"""
    out_path = None if collector is None else collector.path

    async def reason_collect_node(state: SurrenderState) -> dict:
        user_input = state.get("user_input", "")
        asked = _reason_already_asked(state.get("messages"))
        trace_id = uuid.uuid4().hex
        root = start_trace(trace_id)
        try:
            with root.child("slot_fill") as span:
                update, span_attrs = await _extract(gateway, user_input, asked,
                                                    trace_id)
                span.attr(**span_attrs)
                return update
        finally:
            finish_trace(root, out_path=out_path)

    return reason_collect_node


async def _extract(gateway, user_input: str, asked: bool,
                   trace_id: str) -> tuple[dict, dict]:
    """调 Gateway 抽原因。

    返回 (状态增量, span attrs)。状态增量只含契约字段
    （cancel_reason / messages）；span 观测属性（reason / confidence /
    degraded）单独走，不进 state。
    """
    prompt = build_reason_prompt(user_input)
    deadline = time.time() + REASON_DEADLINE_SECONDS

    parsed = None
    try:
        result = await gateway.generate(prompt, task_type="slot_fill",
                                        deadline=deadline, trace_id=trace_id)
    except Exception:
        logger.warning("reason_collect: gateway.generate failed", exc_info=True)
    else:
        parsed = _parse_reason_json(result.text)

    if parsed is not None and parsed["reason"] != "其他":
        # 抽到 → 直接用（法定权利，不追问）
        return ({"cancel_reason": parsed["reason"]},
                {"reason": parsed["reason"], "confidence": parsed["confidence"],
                 "degraded": False})

    if parsed is not None:
        # 模型合法地回答"其他"：抽不出，但不是 LLM 故障
        degraded, confidence = False, parsed["confidence"]
    else:
        # LLM 路径失败：异常 / 非 JSON / 自造类别
        degraded, confidence = True, 0.0

    if not asked:
        # 没问过 → 问一次
        return ({"messages": [{"role": "assistant", "content": REASON_QUESTION,
                                "kind": "reason_question"}]},
                {"reason": None, "confidence": confidence, "degraded": degraded})
    # 问过 → 记"其他"放行，不追问第二次
    return ({"cancel_reason": "其他"},
            {"reason": "其他", "confidence": confidence, "degraded": degraded})
