"""退保原因采集 prompt — 五段式（角色/任务/类别/few-shot/输出格式+约束）

REASON_CLASSES 是 5 类原因的唯一权威清单（节点校验共用）。
口径（§2-功能3）：这是"采集"不是"挽留"——只归类，不劝阻。
"""
from __future__ import annotations

from graph.domain import CancelReason

# 5 类退保原因（plan Task 4 / §2-功能3）
REASON_CLASSES: tuple[str, ...] = tuple(r.value for r in CancelReason)

_ROLE = "【角色】你是保险退保流程中的原因采集组件，只做原因归类，不与用户对话、不做任何挽留。"

_TASK = "【任务】从用户消息中抽取退保原因，归入下方 5 类之一。"

_CLASSES = """【原因类别】
- 太贵：保费贵 / 交不起 / 经济压力大
- 不需要：觉得保障用不上 / 冗余
- 换产品：想换其他产品（退旧买新）
- 服务不满：对销售、理赔或客服服务不满
- 其他：用户消息里没有可归类的明确原因"""

_FEWSHOT = """【示例】
用户：太贵了，交不起了 → {"reason": "太贵", "confidence": 0.95}
用户：这份保险我留着也没用 → {"reason": "不需要", "confidence": 0.9}
用户：想换成你们新出的那款 → {"reason": "换产品", "confidence": 0.9}
用户：上次理赔拖了一个月，太失望了 → {"reason": "服务不满", "confidence": 0.9}
用户：反正我就是想退 → {"reason": "其他", "confidence": 0.6}"""

_FORMAT = """【输出格式】仅输出一个 JSON 对象，不要输出任何其他文字：
{"reason": "<原因类别>", "confidence": <0到1的小数>}"""

_CONSTRAINTS = """【约束】
- reason 必须是上方 5 类之一，不得自造类别
- 用户消息没有明确原因或无法判断时给 "其他"
- confidence 是你对该归类的把握程度，取值 0 到 1"""


def build_reason_prompt(user_input: str) -> str:
    """组装原因采集 prompt。"""
    return "\n\n".join([
        _ROLE,
        _TASK,
        _CLASSES,
        _FEWSHOT,
        _FORMAT,
        _CONSTRAINTS,
        f"【用户消息】{user_input}",
    ])
