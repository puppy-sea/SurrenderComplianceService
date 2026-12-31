"""聊天消息 schemas — 请求/响应"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class MessageType(StrEnum):
    """消息渲染类型——前端据此选择渲染组件"""
    TEXT = "text"                      # 普通文本
    OPTIONS = "options"                # 追问/选项菜单 → 可点击按钮
    POLICY_CARDS = "policy_cards"      # 多保单卡片
    SURRENDER_LINK = "surrender_link"  # 退保链接/按钮
    ESCALATION = "escalation"          # 转人工提示


class PolicyCard(BaseModel):
    """保单卡片数据（policy_cards 消息的 payload）"""
    policy_no: str
    product_name: str
    insurance_type: str   # e.g. 寿险/健康险/意外险
    status: str            # ACTIVE / SURRENDERED / CLAIMING / LOANED / PLEDGED


class Message(BaseModel):
    role: MessageRole
    type: MessageType = MessageType.TEXT
    content: str = ""
    timestamp: datetime = Field(default_factory=datetime.now)
    # 结构化 payload——前端根据 type 决定如何渲染
    payload: dict[str, Any] | None = None


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class ChatResponse(BaseModel):
    session_id: str
    messages: list[Message]   # 本轮新增的消息（含 user 回显 + assistant 回复）
    state: dict[str, Any]     # 当前会话状态（供状态栏渲染）


class SessionState(BaseModel):
    """客户端可见的会话状态摘要"""
    session_id: str
    status: str               # IDLE / INTENT / POLICY_CHECK / REASON_COLLECT / COMPLIANCE / SURRENDER / ESCALATED
    intent: str | None = None
    policy_no: str | None = None
    needs_selection: bool = False
    offer_options: bool = False
    messages: list[Message] = []
    created_at: datetime = Field(default_factory=datetime.now)