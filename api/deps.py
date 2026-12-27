"""FastAPI 依赖注入"""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session as DbSession

from settings import settings

# ---------- 数据库引擎 ----------
engine = create_engine(settings.mysql_url, pool_size=5, max_overflow=10, echo=False)


def get_db() -> Generator[DbSession, None, None]:
    """每个请求一个数据库会话"""
    with DbSession(engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise