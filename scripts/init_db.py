"""建表 + 种子数据写入"""

import json
from pathlib import Path

from sqlalchemy import create_engine, text

from models import Base
from settings import settings

DATA_DIR = Path(__file__).parent.parent / "data"


def init_db():
    """建表"""
    engine = create_engine(settings.mysql_url.split("?")[0], echo=True)
    # 先建库（如果不存在）
    tmp_url = (
        f"mysql+pymysql://{settings.mysql_user}:{settings.mysql_password}"
        f"@{settings.mysql_host}:{settings.mysql_port}"
    )
    tmp_engine = create_engine(tmp_url)
    with tmp_engine.connect() as conn:
        conn.execute(text(
            f"CREATE DATABASE IF NOT EXISTS {settings.mysql_database} "
            "DEFAULT CHARACTER SET utf8mb4"
        ))
        conn.commit()
    tmp_engine.dispose()

    # 建表
    Base.metadata.create_all(engine)
    print("✅ 表已创建")


def seed_policies():
    """写入 Mock 保单数据"""
    engine = create_engine(settings.mysql_url, echo=False)
    policies_file = DATA_DIR / "policies.json"
    policies = json.loads(policies_file.read_text(encoding="utf-8"))

    from sqlalchemy.orm import Session
    from models.policy import Policy

    with Session(engine) as session:
        existing = session.query(Policy).count()
        if existing > 0:
            print(f"  ⚠️ 保单表已有 {existing} 条数据，跳过")
            return

        for p in policies:
            session.add(Policy(**p))
        session.commit()
        print(f"  ✅ 写入 {len(policies)} 条保单数据")


def seed_prompts():
    """写入 Prompt 模板"""
    engine = create_engine(settings.mysql_url, echo=False)
    from sqlalchemy.orm import Session
    from models.prompt_version import PromptVersion

    prompts = [
        {
            "name": "intent_classifier",
            "version": "v1.0.0",
            "content": (
                "你是保险退保服务助手，只做退保办理。\n"
                "判断用户意图: 退保/投保/查询/投诉/闲聊。\n"
                "输出 JSON: {intent, confidence, missing_slots}。\n"
                "置信度 < 0.7 时追问一次，二次仍不足给选项。"
            ),
            "is_active": True,
            "change_log": "初始版本",
        },
        {
            "name": "notice_generator",
            "version": "v1.0.0",
            "content": (
                "你负责向用户告知退保后果。\n"
                "must-say 五项必须覆盖: 保障终止/退保金额/重新投保风险/材料清单/犹豫期口径。\n"
                "数字只许原样复制工具返回的值，不自行计算。\n"
                "证据不足时输出 INSUFFICIENT，不推测。"
            ),
            "is_active": True,
            "change_log": "初始版本",
        },
        {
            "name": "compliance_judge",
            "version": "v1.0.0",
            "content": (
                "你是合规裁判。判断文本分类: 合规/擦边/违规。\n"
                "违规类型: 绝对化表述/恐吓暗示/收益承诺。\n"
                "超时按不合规处理。输出 JSON: {classification, reason, hit_segment}。"
            ),
            "is_active": True,
            "change_log": "初始版本",
        },
    ]

    with Session(engine) as session:
        existing = session.query(PromptVersion).count()
        if existing > 0:
            print(f"  ⚠️ Prompt 表已有 {existing} 条数据，跳过")
            return

        for p in prompts:
            session.add(PromptVersion(**p))
        session.commit()
        print(f"  ✅ 写入 {len(prompts)} 条 Prompt 模板")


if __name__ == "__main__":
    print("=" * 50)
    print("SurrenderComplianceService — 数据库初始化")
    print("=" * 50)
    init_db()
    seed_policies()
    seed_prompts()
    print("\n✅ 初始化完成")