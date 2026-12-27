"""Prompt 版本表 — 版本化管理所有 Prompt 模板"""

from datetime import datetime

from sqlalchemy import String, DateTime, Text, func, Boolean
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class PromptVersion(Base):
    __tablename__ = "prompt_versions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(
        String(50), comment="Prompt 名称: intent_classifier / notice_generator / compliance_judge"
    )
    version: Mapped[str] = mapped_column(String(20), comment="版本号: v1.0.0")
    content: Mapped[str] = mapped_column(Text, comment="完整 Prompt 模板（含占位符）")
    is_active: Mapped[bool] = mapped_column(default=False, comment="是否当前生效版本")
    change_log: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="变更说明"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )