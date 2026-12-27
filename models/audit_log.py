"""存证/审计表 — 可回溯管理（第三十五条）"""

from datetime import datetime

from sqlalchemy import String, DateTime, Text, func, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id"), index=True
    )
    trace_id: Mapped[str] = mapped_column(String(64), index=True, comment="全链路 TraceID")
    event_type: Mapped[str] = mapped_column(
        String(30), comment="INTENT / POLICY_LOCATED / NOTICE_SHOWN / CONFIRMED / LINK_ISSUED / ESCALATED"
    )
    event_summary: Mapped[str] = mapped_column(Text, comment="事件摘要（脱敏后）")
    operator: Mapped[str] = mapped_column(
        String(20), default="AI", comment="AI / USER / HUMAN_AGENT"
    )
    raw_snapshot: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="完整上下文快照（加密存储）"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )