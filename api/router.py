"""FastAPI 路由注册"""

from fastapi import APIRouter

from .health import router as health_router
from .session import router as session_router
from .chat import router as chat_router

router = APIRouter(prefix="/api/v1")
router.include_router(health_router)
router.include_router(session_router)
router.include_router(chat_router)