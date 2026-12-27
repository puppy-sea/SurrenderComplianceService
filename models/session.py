"""会话表 — 记录每次退保对话的元信息"""

import uuid
from datetime import datetime

from sqlalchemy import String, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True, comment="用户标识")
    status: Mapped[str] = mapped_column(
        String(20), default="ACTIVE",
        comment="ACTIVE / PAUSED / ESCALATED / DONE / ABANDONED"
    )
    current_node: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="LangGraph 当前节点名"
    )
    confirmed_policy_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="已确认的保单号"
    )
    cancel_reason: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="退保原因（结构化抽取结果）"
    )
    risk_tags: Mapped[str | None] = mapped_column(
        String(200), nullable=True, comment="风险标签，逗号分隔"
    )
    snapshot_json: Mapped[str | None] = mapped_column(
        String(4096), nullable=True, comment="进度快照 JSON"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )