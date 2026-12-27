"""FastAPI 路由注册"""

from fastapi import APIRouter

from .health import router as health_router

router = APIRouter(prefix="/api/v1")
router.include_router(health_router)
# 后续逐步注册:
# from .chat import router as chat_router
# router.include_router(chat_router)
# from .session import router as session_router
# router.include_router(session_router)