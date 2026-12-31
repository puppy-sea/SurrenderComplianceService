"""① 意图识别节点 — 13 类分类 + 置信度追问 + 关键词兜底（功能 1）

行为规格（架构文档 §2-功能1）：
- Gateway（task_type="intent"，deadline=now+0.8s）返回 JSON {intent, confidence, missing_slots}
- confidence ≥ 0.7 → 直接采用（followup_count 清零）
- confidence < 0.7 且 followup_count == 0 → 固定话术追问一次，followup_count=1
- confidence < 0.7 且 followup_count ≥ 1 → 选项菜单（3 个选项），不再追问
- Gateway 抛任何异常 / 输出非 JSON / 意图不在 13 类 → keyword_fallback 兜底
- 追问/菜单路径 intent 置 None：意图未定，本轮结束等用户答复（路由层
  route_after_intent 据此走 done，不会带低置信度进核验）

状态字段约定（13 字段契约内）：
- degraded 不进 state（无此字段）——记在 "intent" span 的 attrs 里
- offer_options 不进 state——由 confidence < 0.7 且 followup_count ≥ 1 推导
- span 埋点：节点自建 trace（turn → intent），attrs: intent / confidence / degraded；
  trace_id 同时传给 gateway.generate，使 gateway 侧的计量与 span 行可关联
"""
from __future__ import annotations

import json
import re
import time
import uuid

from middleware.collector import JsonlCollector
from middleware.span import Span, finish_trace, start_trace

from graph.nodes.prompts.intent import INTENT_CLASSES, build_intent_prompt
from graph.state import SurrenderState

# 意图识别走快模型，800ms 内（§2-功能1 工程细节）
INTENT_DEADLINE_SECONDS = 0.8
# 置信度阈值（§2-功能1）
CONFIDENCE_THRESHOLD = 0.7

# 追问话术固定（plan Task 2）
FOLLOWUP_QUESTION = "您是想办理退保吗？还是有其他问题？"
# 二次仍不足 → 3 个选项让用户点（固定选项，Phase 3 话术生成可细化）
MENU_OPTIONS = ("办理退保", "查询保单", "转人工")
MENU_TEXT = "请选择您需要的服务：1. 办理退保　2. 查询保单　3. 转人工"

# 关键词规则兜底（超时/异常/畸形输出时用）
SURRENDER_KEYWORDS = ("退保", "退钱", "不想要", "不想续", "不交了", "太贵")
KEYWORD_HIT_CONFIDENCE = 0.6
KEYWORD_MISS_CONFIDENCE = 0.4

# 模型把 JSON 包进 ```json 围栏（真实模型常见），剥掉再解析
_CODE_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def keyword_fallback(text: str) -> tuple[str, float]:
    """关键词规则兜底：命中退保关键词 → (退保, 0.6)；未命中 → (闲聊, 0.4)。"""
    if any(keyword in text for keyword in SURRENDER_KEYWORDS):
        return "退保", KEYWORD_HIT_CONFIDENCE
    return "闲聊", KEYWORD_MISS_CONFIDENCE


def _strip_code_fence(text: str) -> str:
    """剥掉 ```json ... ``` 围栏（若存在）。"""
    stripped = text.strip()
    if stripped.startswith("```"):
        return _CODE_FENCE_RE.sub("", stripped).strip()
    return stripped


def _parse_intent_json(text: str) -> dict | None:
    """解析模型输出 → {intent, confidence, missing_slots}。

    任何不合法（非 JSON / 非 dict / 意图不在 13 类 / missing_slots 非列表）
    → None，由调用方走 keyword_fallback。
    confidence 缺失或非法（非数字 / >1）→ 按 0 处理（走追问路径）。
    """
    try:
        raw = json.loads(_strip_code_fence(text))
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    intent = raw.get("intent")
    if intent not in INTENT_CLASSES:
        return None

    confidence = raw.get("confidence")
    if (not isinstance(confidence, (int, float)) or isinstance(confidence, bool)
            or not 0 <= confidence <= 1):
        confidence = 0.0

    missing_slots = raw.get("missing_slots", [])
    if not isinstance(missing_slots, list):
        missing_slots = []

    return {"intent": intent, "confidence": float(confidence),
            "missing_slots": missing_slots}


def make_intent_node(gateway, collector: JsonlCollector | None = None):
    """工厂：闭包注入 Gateway（与可选的 span 落盘 collector），返回 LangGraph 节点。

    LangGraph 节点签名固定为 ``async def node(state) -> dict``（增量更新），
    Gateway 只能经闭包注入——state 是 13 字段的会话事实，不携带依赖对象。
    """
    if collector is None:
        out_path = None
    else:
        out_path = collector.path

    async def intent_node(state: SurrenderState) -> dict:
        user_input = state.get("user_input", "")
        # trace_id 同时用于节点 span 树与 gateway 计量记录（可关联）
        trace_id = uuid.uuid4().hex
        root = start_trace(trace_id)
        try:
            with root.child("intent") as span:
                update, degraded = await _classify(gateway, state, user_input,
                                                   trace_id)
                span.attr(intent=update.get("intent"),
                          confidence=update.get("confidence"),
                          degraded=degraded)
                return update
        finally:
            finish_trace(root, out_path=out_path)

    return intent_node


async def _classify(gateway, state: SurrenderState, user_input: str,
                    trace_id: str) -> tuple[dict, bool]:
    """调用 Gateway 并做置信度决策。返回 (状态增量, degraded)。"""
    prompt = build_intent_prompt(user_input)
    deadline = time.time() + INTENT_DEADLINE_SECONDS

    # Gateway 契约：provider 故障不外抛、返回兜底文本（非 JSON → 走兜底）；
    # 这里再兜一层：gateway 对象自身抛异常（bug / 契约外）也不让节点崩。
    try:
        result = await gateway.generate(prompt, task_type="intent",
                                        deadline=deadline, trace_id=trace_id)
        parsed = _parse_intent_json(result.text)
    except Exception:
        parsed = None

    if parsed is None:
        intent, confidence = keyword_fallback(user_input)
        return {"intent": intent, "confidence": confidence,
                "missing_slots": [], "followup_count": 0}, True

    intent = parsed["intent"]
    confidence = parsed["confidence"]
    missing_slots = parsed["missing_slots"]
    followup_count = int(state.get("followup_count") or 0)

    if confidence >= CONFIDENCE_THRESHOLD:
        # 直接采用；追问计数清零（新的澄清周期从 0 开始）
        return {"intent": intent, "confidence": confidence,
                "missing_slots": missing_slots, "followup_count": 0}, False

    if followup_count == 0:
        # 低置信度首次 → 追问一次（同轮不连问两次）
        return {"intent": None, "confidence": confidence,
                "missing_slots": missing_slots, "followup_count": 1,
                "messages": [{"role": "assistant", "content": FOLLOWUP_QUESTION}]}, False

    # 二次仍不足 → 选项菜单，不继续猜；followup_count 封顶不再增长
    return {"intent": None, "confidence": confidence,
            "missing_slots": missing_slots, "followup_count": followup_count,
            "messages": [{"role": "assistant", "content": MENU_TEXT}]}, False
