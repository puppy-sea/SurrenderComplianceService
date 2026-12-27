"""保单表 — Mock 数据"""

from sqlalchemy import String, Float, DateTime, Boolean
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class Policy(Base):
    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    policy_no: Mapped[str] = mapped_column(String(32), unique=True, comment="保单号")
    user_id: Mapped[str] = mapped_column(String(64), index=True, comment="所属用户ID")
    product_name: Mapped[str] = mapped_column(String(100), comment="产品名称")
    product_type: Mapped[str] = mapped_column(
        String(20), comment="险种: 重疾/医疗/意外/寿险/年金"
    )
    status: Mapped[str] = mapped_column(
        String(20), comment="ACTIVE / SURRENDERED / CLAIMING / LOANED / PLEDGED"
    )
    effective_date: Mapped[str] = mapped_column(String(10), comment="生效日期")
    total_premium: Mapped[float] = mapped_column(comment="已交保费总额")
    cash_value: Mapped[float] = mapped_column(comment="当前现金价值")
    sum_assured: Mapped[float] = mapped_column(comment="保额")
    in_cooling_off: Mapped[bool] = mapped_column(
        default=False, comment="是否在犹豫期内"
    )
    insured_name: Mapped[str] = mapped_column(String(32), comment="被保险人姓名（掩码）")
    insured_id_masked: Mapped[str] = mapped_column(
        String(22), comment="被保险人身份证（掩码: 1101**********1234）"
    )