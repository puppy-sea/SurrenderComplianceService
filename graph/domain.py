"""领域词汇表 — 意图/原因/转人工理由/保单状态的唯一权威清单（审查 #8）"""
from __future__ import annotations

from enum import StrEnum


class Intent(StrEnum):
    """13 类意图（含架构顾问审查补充的"犹豫放弃"）"""
    SURRENDER = "退保"
    INSURANCE = "投保"
    QUERY_POLICY = "查询保单"
    QUERY_CLAIM = "查询理赔"
    QUERY_PRODUCT = "查询产品"
    COMPLAINT = "投诉"
    CHAT = "闲聊"
    BLACK_INDUSTRY = "黑产"
    AGENT_SURRENDER = "代理退保"
    HESITANT = "犹豫放弃"
    SWITCH_PRODUCT = "换产品"
    OTHER = "其他"
    ESCALATE = "转人工"


class CancelReason(StrEnum):
    """5 类退保原因"""
    EXPENSIVE = "太贵"
    UNNEEDED = "不需要"
    SWITCH = "换产品"
    SERVICE_UNHAPPY = "服务不满"
    OTHER = "其他"


class EscalationReason(StrEnum):
    """转人工理由——写死在代码里，模型无权决定"""
    OWNERSHIP = "越权访问"
    POLICY_STATUS = "保单状态异常"  # 可拼接后缀："{状态}"
    NOT_FOUND = "保单不存在"


class PolicyStatus(StrEnum):
    """保单状态（与 data/policies.json 对齐）"""
    ACTIVE = "ACTIVE"
    SURRENDERED = "SURRENDERED"
    CLAIMING = "CLAIMING"
    LOANED = "LOANED"
    PLEDGED = "PLEDGED"