"""聊天 API — POST /api/v1/sessions/{id}/chat

当前为 mock 实现：根据用户输入关键词返回不同消息类型，演示四种特殊渲染。
后端 Phase 3 Task 8 完成后切换为 LangGraph state machine。
"""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, HTTPException

from api.session import _sessions
from schemas.chat import (
    ChatRequest,
    ChatResponse,
    Message,
    MessageRole,
    MessageType,
    PolicyCard,
    SessionState,
)

router = APIRouter(tags=["chat"])

# ── mock 保单库 ─────────────────────────────────────────────
MOCK_POLICIES = [
    PolicyCard(
        policy_no="P20240001",
        product_name="平安福终身寿险",
        insurance_type="寿险",
        status="ACTIVE",
    ),
    PolicyCard(
        policy_no="P20240002",
        product_name="e生保百万医疗险",
        insurance_type="健康险",
        status="ACTIVE",
    ),
    PolicyCard(
        policy_no="P20230015",
        product_name="综合意外险",
        insurance_type="意外险",
        status="LOANED",
    ),
]

MOCK_SURRENDER_POLICY = PolicyCard(
    policy_no="P20240001",
    product_name="平安福终身寿险",
    insurance_type="寿险",
    status="ACTIVE",
)


def _build_mock_reply(user_text: str, session: SessionState) -> list[Message]:
    """根据用户输入关键词返回对应 mock 回复及会话状态推进。"""
    now = datetime.now()
    text = user_text.strip()
    status = session.status

    # ── IDLE → 意图识别 ────────────────────────────────────
    if status == "IDLE":
        if any(kw in text for kw in ["退保", "取消", "不想要", "退掉"]):
            session.status = "INTENT"
            return [
                Message(
                    role=MessageRole.ASSISTANT,
                    type=MessageType.OPTIONS,
                    content="请问您想退保的原因是什么呢？",
                    timestamp=now,
                    payload={
                        "options": [
                            {"label": "保费太贵", "value": "太贵"},
                            {"label": "不需要了", "value": "不需要"},
                            {"label": "想换成其他产品", "value": "换产品"},
                            {"label": "对服务不满意", "value": "服务不满"},
                            {"label": "其他原因", "value": "其他"},
                        ]
                    },
                )
            ]
        return [_default_reply(now)]

    # ── INTENT → 保单核验 ───────────────────────────────────
    if status == "INTENT":
        session.status = "POLICY_CHECK"
        session.intent = "退保"
        return [
            Message(
                role=MessageRole.ASSISTANT,
                type=MessageType.POLICY_CARDS,
                content="好的，我帮您查到了以下保单，请选择需要退保的保单：",
                timestamp=now,
                payload={
                    "policies": [p.model_dump() for p in MOCK_POLICIES],
                    "selectable": True,
                },
            )
        ]

    # ── POLICY_CHECK → 确认保单并展示退保链接 ───────────────
    if status == "POLICY_CHECK":
        session.status = "SURRENDER"
        session.policy_no = MOCK_SURRENDER_POLICY.policy_no
        return [
            Message(
                role=MessageRole.ASSISTANT,
                type=MessageType.POLICY_CARDS,
                content="确认退保保单信息：",
                timestamp=now,
                payload={
                    "policies": [MOCK_SURRENDER_POLICY.model_dump()],
                    "selectable": False,
                },
            ),
            Message(
                role=MessageRole.ASSISTANT,
                type=MessageType.SURRENDER_LINK,
                content="以下是您的退保办理链接，请点击进入办理：",
                timestamp=now,
                payload={
                    "url": "https://surrender.example.com/apply?policy=P20240001&token=mock_token",
                    "label": "前往办理退保",
                    "expires_in": 3600,  # 1小时有效
                },
            ),
        ]

    # ── SURRENDER → 转人工 ─────────────────────────────────
    if status == "SURRENDER":
        session.status = "ESCALATED"
        return [
            Message(
                role=MessageRole.ASSISTANT,
                type=MessageType.ESCALATION,
                content="",
                timestamp=now,
                payload={
                    "reason": "用户完成自助退保流程，需人工复核",
                    "queue": "退保复核",
                    "wait_time": "预计等待 2-3 分钟",
                },
            )
        ]

    return [_default_reply(now)]


def _default_reply(now: datetime) -> Message:
    return Message(
        role=MessageRole.ASSISTANT,
        type=MessageType.TEXT,
        content="您好，我是退保合规客服，可以协助您办理退保、查询保单等业务。请问有什么可以帮您？",
        timestamp=now,
    )


# ── 路由 ────────────────────────────────────────────────────


@router.post("/sessions/{session_id}/chat", response_model=ChatResponse)
def chat(session_id: str, body: ChatRequest):
    session = _sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    now = datetime.now()
    user_msg = Message(
        role=MessageRole.USER,
        type=MessageType.TEXT,
        content=body.message,
        timestamp=now,
    )
    session.messages.append(user_msg)

    replies = _build_mock_reply(body.message, session)
    for r in replies:
        session.messages.append(r)

    return ChatResponse(
        session_id=session_id,
        messages=[user_msg] + replies,
        state={
            "status": session.status,
            "intent": session.intent,
            "policy_no": session.policy_no,
            "needs_selection": session.needs_selection,
            "offer_options": session.offer_options,
        },
    )