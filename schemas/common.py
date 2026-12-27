"""Pydantic 模型 — 请求/响应"""

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    error: str
    detail: str | None = None