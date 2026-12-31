"""会话管理 API — POST /api/v1/sessions, GET /api/v1/sessions/{id}

当前为 mock 实现。后端 Phase 3 完成后接入真实会话存储。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException

from schemas.chat import Message, MessageRole, MessageType, SessionState
from schemas.session import CreateSessionRequest, CreateSessionResponse

router = APIRouter(tags=["session"])

# ── mock 内存存储 ──────────────────────────────────────────
_sessions: dict[str, SessionState] = {}

WELCOME_MESSAGE = Message(
    role=MessageRole.ASSISTANT,
    type=MessageType.TEXT,
    content="您好，我是退保合规客服助手。请问有什么可以帮您？",
)


@router.post("/sessions", response_model=CreateSessionResponse, status_code=201)
def create_session(body: CreateSessionRequest):
    sid = uuid.uuid4().hex[:12]
    now = datetime.now()
    _sessions[sid] = SessionState(
        session_id=sid,
        status="IDLE",
        messages=[WELCOME_MESSAGE],
        created_at=now,
    )
    return CreateSessionResponse(session_id=sid, created_at=now)


@router.get("/sessions/{session_id}", response_model=SessionState)
def get_session(session_id: str):
    s = _sessions.get(session_id)
    if not s:
        raise HTTPException(status_code=404, detail="会话不存在")
    return s