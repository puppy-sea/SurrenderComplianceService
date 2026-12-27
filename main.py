"""FastAPI 入口"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.router import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期"""
    # 启动时：可以在这里初始化连接池、预热模型等
    yield
    # 关闭时：清理资源


app = FastAPI(
    title="SurrenderComplianceService",
    description="保险退保合规客服系统",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS — 允许 React 前端调用
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)