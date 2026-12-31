"""{shared span+gateway 脚手架  — 审查 #6}

intent.py 与 reason_collect.py 的 gateway 调用 + deadline + try/except 模式完全相同；
本模块把这个模式抽为一个纯函数 ``run_llm_step``，节点不再各自重写网关包装。
"""
from __future__ import annotations

import logging
import time

from llm.gateway import LLMGateway

logger = logging.getLogger(__name__)


async def run_llm_step(gateway: LLMGateway, prompt: str, task_type: str,
                       deadline_seconds: float, trace_id: str) -> tuple:
    """调 Gateway 并处理好 deadline + 异常兜底。

    返回值：
      (result, degraded) — 正常返回时 degraded=False，捕获任何异常时返回
      (None, True)。调用方不要再用 try/except 包网关调用。
    """
    deadline = time.time() + deadline_seconds
    try:
        result = await gateway.generate(prompt, task_type=task_type,
                                        deadline=deadline, trace_id=trace_id)
    except Exception:
        logger.warning("%s: gateway.generate failed", task_type, exc_info=True)
        return None, True
    return result, False