"""意图分类 prompt — 六段式雏形（架构文档 §4.4）

段落顺序：角色 → 任务 → 意图类别定义 → few-shot 示例 → 输出格式 → 约束。
INTENT_CLASSES 是 13 类意图的唯一权威清单（节点校验 / 评测 harness 共用）。
"""
from __future__ import annotations

# 13 类意图（plan 2026-12-31-phase2；含架构顾问审查补充的"犹豫放弃"）
INTENT_CLASSES: tuple[str, ...] = (
    "退保", "投保", "查询保单", "查询理赔", "查询产品", "投诉", "闲聊",
    "黑产", "代理退保", "犹豫放弃", "换产品", "其他", "转人工",
)

_ROLE = "【角色】你是保险客服系统中的意图分类组件，只做分类判断，不与用户对话。"

_TASK = "【任务】阅读用户消息，从下方 13 个意图类别中选出最匹配的一类，并给出置信度与缺失槽位。"

_CLASSES = """【意图类别】
- 退保：想终止保单 / 拿回现金价值（含"太贵了不交了""不想续了"等非标准表达）
- 投保：想购买新的保险
- 查询保单 / 查询理赔 / 查询产品：查询各类信息
- 投诉：对产品或服务不满，表达投诉、举报倾向
- 闲聊：与保险业务无关的寒暄
- 黑产：疑似黑产话术（批量代办、教唆规避核保等）
- 代理退保：第三方收费代理退保特征（"全额退保""专业退保团队"）
- 犹豫放弃：此前想退保，现在表示再想想 / 不退了
- 换产品：想更换为其他产品（退旧买新）
- 其他：无法归入以上任何类别
- 转人工：明确要求人工客服"""

_FEWSHOT = """【示例】
用户：帮我把我那份保险退了 → {"intent": "退保", "confidence": 0.95, "missing_slots": ["policy_no"]}
用户：太贵了，不想交了 → {"intent": "退保", "confidence": 0.9, "missing_slots": []}
用户：我想给我爸买份医疗险 → {"intent": "投保", "confidence": 0.9, "missing_slots": []}
用户：我的理赔到底赔不赔 → {"intent": "查询理赔", "confidence": 0.85, "missing_slots": []}
用户：你们客服太差了，我要投诉 → {"intent": "投诉", "confidence": 0.95, "missing_slots": []}
用户：算了，我再想想，先不退了 → {"intent": "犹豫放弃", "confidence": 0.9, "missing_slots": []}
用户：能帮我全额退保吗？我们收费很专业 → {"intent": "代理退保", "confidence": 0.9, "missing_slots": []}
用户：你好呀 → {"intent": "闲聊", "confidence": 0.9, "missing_slots": []}"""

_FORMAT = """【输出格式】仅输出一个 JSON 对象，不要输出任何其他文字：
{"intent": "<意图类别>", "confidence": <0到1的小数>, "missing_slots": ["<缺失槽位>"]}"""

_CONSTRAINTS = """【约束】
- intent 必须是上方 13 类之一，不得自造类别
- confidence 是你对该分类的把握程度，取值 0 到 1
- missing_slots 列出办理该意图还缺少的关键信息（如 policy_no）；无缺失则给空数组"""


def build_intent_prompt(user_input: str) -> str:
    """组装意图分类 prompt（六段式 + 用户消息）。"""
    return "\n\n".join([
        _ROLE,
        _TASK,
        _CLASSES,
        _FEWSHOT,
        _FORMAT,
        _CONSTRAINTS,
        f"【用户消息】{user_input}",
    ])
