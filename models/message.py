"""消息表 — 记录每一轮对话"""

from datetime import datetime

from sqlalchemy import String, DateTime, Text, func, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id"), index=True, comment="会话ID"
    )
    turn: Mapped[int] = mapped_column(comment="轮次序号，从 1 开始")
    role: Mapped[str] = mapped_column(
        String(20), comment="user / assistant / system"
    )
    content: Mapped[str] = mapped_column(Text, comment="消息原文")
    prompt_version: Mapped[str | None] = mapped_column(
        String(20), nullable=True, comment="生成该回复时使用的 Prompt 版本号"
    )
    citation_id: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="引用的合规话术编号"
    )
    compliance_result: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="合规裁决结果: PASS / REPAIR / BLOCKED"
    )
    token_count: Mapped[int | None] = mapped_column(
        nullable=True, comment="本消息消耗的 token 数"
    )
    metadata_json: Mapped[str | None] = mapped_column(
        String(1024), nullable=True, comment="扩展字段 JSON"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )