"""Span 树核心 —— 嵌套秒表 + contextvar 异步传播 + 装饰器

通用观测库的第一块：Span 本身。设计口径对齐调优文档 §0.1 / 架构文档 §4.5：

- 计时用 ``time.perf_counter()``（单调钟），墙钟戳只在落盘时取 ``time.time()``
- 父 span 的 exclusive_ms = 自身时长 − 直接子 span 时长之和（孙辈已计入子辈，不重复扣）
- 异步传播用 ``contextvars.ContextVar``：``await`` 切协程不丢父节点；
  并发 turn 各自持有 context 副本，互不串树
- 异常路径：span 仍停表并记 ``error=True``，异常向上原样传播不吞
- 纯标准库，零依赖

两种使用形式::

    root = start_trace(trace_id)              # 上下文管理器
    with root.child("step"):
        ...
    finish_trace(root, out_path=Path(...))    # 一个 turn 一行 JSONL

    @trace_span("op")                         # AOP 装饰器（async/sync 双支持）
    async def op(): ...
"""
from __future__ import annotations

import functools
import inspect
import json
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

# 当前 span（contextvar）：child 进入时 set 为子 span，退出时 set 回父 span。
# asyncio.Task 创建时拷贝 context → 并发 turn 互不串树。
_current: ContextVar = ContextVar("span_current", default=None)


@dataclass
class Span:
    """一个嵌套秒表节点。字段与 JSONL 序列化一一对应（to_dict）。"""

    name: str
    trace_id: str
    start: float
    end: float | None = None
    children: list[Span] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)
    error: bool = False

    @property
    def duration_ms(self) -> float:
        """总时长（毫秒）。未停表时读"活表"——按当前时刻算，不修改 end。"""
        end = self.end if self.end is not None else time.perf_counter()
        return (end - self.start) * 1000.0

    @property
    def exclusive_ms(self) -> float:
        """专属耗时（毫秒）= 自身时长 − 直接子 span 时长之和。"""
        return self.duration_ms - sum(c.duration_ms for c in self.children)

    def attr(self, **kwargs) -> None:
        """挂观测属性，如 ``span.attr(model="gpt-4o", tokens=1420)``。"""
        self.attrs.update(kwargs)

    def child(self, name: str) -> SpanContext:
        """开一张子表：``with span.child("name")``，退出时停表并挂到 children。"""
        return SpanContext(self, name)

    def to_dict(self) -> dict:
        """递归序列化（含 exclusive_ms；毫秒值保留 3 位小数，微秒精度）。"""
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "start": self.start,
            "end": self.end,
            "duration_ms": round(self.duration_ms, 3),
            "exclusive_ms": round(self.exclusive_ms, 3),
            "error": self.error,
            "attrs": self.attrs,
            "children": [c.to_dict() for c in self.children],
        }


class SpanContext:
    """``span.child(name)`` 返回的上下文管理器。

    进入：创建子 span、挂到父的 children、contextvar set 为子 span。
    退出（含异常路径）：停表、异常时标 ``error=True``、contextvar set 回父 span、
    异常原样向上传播。sync（``with``）与 async（``async with``）都支持。
    """

    def __init__(self, parent: Span, name: str):
        self.parent = parent
        self.name = name
        self.span: Span | None = None

    def __enter__(self) -> Span:
        span = Span(name=self.name, trace_id=self.parent.trace_id,
                    start=time.perf_counter())
        self.parent.children.append(span)
        self.span = span
        _current.set(span)
        return span

    def __exit__(self, exc_type, exc, tb) -> bool:
        span = self.span
        if span is not None:
            if exc_type is not None:
                span.error = True
            if span.end is None:
                span.end = time.perf_counter()
        _current.set(self.parent)
        return False  # 不吞异常

    async def __aenter__(self) -> Span:
        return self.__enter__()

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return self.__exit__(exc_type, exc, tb)


# ─── trace 生命周期 ───


def start_trace(trace_id: str, name: str = "turn") -> Span:
    """创建根 span 并 set 到 contextvar。根默认名 "turn"（§0.1 span 树的根）。"""
    root = Span(name=name, trace_id=trace_id, start=time.perf_counter())
    _current.set(root)
    return root


def finish_trace(span: Span, out_path: Path | None = None) -> None:
    """停根表并清理 contextvar。

    out_path 给定则追加写一行 JSONL（一个 turn 一行，格式见 _trace_line）；
    不给则只停表。行为上"完成一条 trace"与"落盘"解耦，落不落盘由调用方决定。
    """
    if span.end is None:
        span.end = time.perf_counter()
    if _current.get() is span:
        _current.set(None)
    if out_path is not None:
        _write_jsonl(span, out_path)


def current_span() -> Span | None:
    """取 contextvar 里的当前 span（无活动 trace 时为 None）。"""
    return _current.get()


def _trace_line(span: Span) -> dict:
    """一个 turn 一行 JSONL 的载荷。

    根 span 以行级的 trace_id / name / total_ms 表示（根不进 spans），
    子树递归序列化在 spans —— 保层级、聚合时再展平。
    """
    return {
        "trace_id": span.trace_id,
        "name": span.name,
        "wall_ts": time.time(),
        "total_ms": round(span.duration_ms, 3),
        "spans": [c.to_dict() for c in span.children],
    }


def _write_jsonl(span: Span, out_path: Path) -> None:
    """追加一行 JSONL（UTF-8，目录不存在则创建）。"""
    out_path = Path(out_path)
    if out_path.parent != Path("."):
        out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_trace_line(span), ensure_ascii=False) + "\n")


# ─── AOP 装饰器 ───


def trace_span(name: str):
    """装饰器：自动挂到 contextvar 当前 span 下；无当前 span 时自建根 trace。

    进入开表 / 退出（finally 语义）停表；async 函数包成 wrapper 协程，
    sync 函数直接包裹——计时逻辑两者一致。``functools.wraps`` 保留函数元信息，
    业务函数体内不出现任何 span 代码。
    """
    def decorator(fn):
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def async_wrapper(*args, **kwargs):
                parent, own_root = _parent_or_new_root()
                try:
                    with parent.child(name):
                        return await fn(*args, **kwargs)
                finally:
                    if own_root is not None:
                        finish_trace(own_root)
            return async_wrapper

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            parent, own_root = _parent_or_new_root()
            try:
                with parent.child(name):
                    return fn(*args, **kwargs)
            finally:
                if own_root is not None:
                    finish_trace(own_root)
        return wrapper
    return decorator


def _parent_or_new_root() -> tuple[Span, Span | None]:
    """取当前 span 作为父；没有则自建根（返回 own_root 以便结束时收表）。"""
    parent = current_span()
    if parent is not None:
        return parent, None
    root = start_trace(uuid.uuid4().hex)
    return root, root
