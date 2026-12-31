"""JSONL 收集器 —— 一个 turn 一行

行格式（本模块是唯一所有者，``middleware.span.finish_trace`` 的 out_path 落盘
走同一格式）::

    {"trace_id": ..., "name": "turn", "wall_ts": time.time(),
     "total_ms": ..., "spans": [子 span 递归 to_dict()]}

根 span 以行级的 trace_id / name / total_ms 表示（根不进 spans），子树递归
序列化在 spans —— 保层级，聚合时再展平。观测数据写 ``logs/``（已 gitignore）。

旁路保证（P0-2）：``write`` 内部吞掉一切自身故障（磁盘满/权限/序列化失败），
只 ``logger.warning`` 告警，永不向调用方抛——观测落盘失败不得顶替/制造业务异常。
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from middleware.span import Span

logger = logging.getLogger(__name__)


class JsonlCollector:
    """把一条 trace（根 span）追加写成一行 JSONL。"""

    def __init__(self, path: Path):
        self.path = Path(path)

    def write(self, span: Span) -> None:
        """追加一行：{"trace_id", "name", "wall_ts", "total_ms", "spans":[...]}。

        span 未停表也能写：duration_ms 按当前时刻读"活表"。
        任何写失败（I/O 故障、attrs 含不可序列化对象）只告警不抛（P0-2）。
        """
        try:
            line = {
                "trace_id": span.trace_id,
                "name": span.name,
                "wall_ts": time.time(),  # 墙钟戳；毫秒计时本身用 perf_counter
                "total_ms": round(span.duration_ms, 3),
                "spans": [c.to_dict() for c in span.children],
            }
            if self.path.parent != Path("."):
                self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except Exception as exc:
            # 观测旁路永不 raise：挂在 generate 的 finally 里时会顶替业务异常
            logger.warning("JsonlCollector: span write failed (path=%s): %r",
                           self.path, exc)
