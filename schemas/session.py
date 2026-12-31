"""会话管理 schemas"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class CreateSessionRequest(BaseModel):
    user_id: str = Field(default="anonymous", min_length=1, max_length=64)


class CreateSessionResponse(BaseModel):
    session_id: str
    created_at: datetime