"""Span 树核心 —— 嵌套秒表 + contextvar 异步传播 + 装饰器

通用观测库的第一块：Span 本身。设计口径对齐调优文档 §0.1 / 架构文档 §4.5：

- 计时用 ``time.perf_counter()``（单调钟），墙钟戳只在落盘时取 ``time.time()``
- 父 span 的 exclusive_ms = 自身时长 − 直接子 span 时长之和（孙辈已计入子辈，不重复扣）；
  口径假设子 span 严格串行，并行（gather）场景钳 0 不为负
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
import time
import uuid
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from pathlib import Path

# 当前 span（contextvar）：child 进入时 set 为子 span，退出时用捕获的 Token 复位
# （P0-1：set(value)/set(parent) 的"写回"式恢复在嵌套/重入场景会把 _current 停在
# 错误的树上——Token 复位精确回滚到 set 之前的值）。asyncio.Task 创建时拷贝
# context → 并发 turn 互不串树。
_current: ContextVar = ContextVar("span_current", default=None)


def _reset_current(token: Token | None, fallback: Span | None) -> None:
    """把 ``_current`` 恢复到 set 之前的值。

    优先 ``token`` 复位（精确回滚，嵌套/重入安全）；token 缺失或诞生在别的
    context（跨任务收表，理论误用）时退化为显式写回 fallback。
    """
    if token is None:
        _current.set(fallback)
        return
    try:
        _current.reset(token)
    except ValueError:
        _current.set(fallback)


@dataclass
class Span:
    """一个嵌套秒表节点。数据字段与 JSONL 序列化一一对应（to_dict）；
    ``token`` 是上下文管理元数据，不进序列化/比较/repr。"""

    name: str
    trace_id: str
    start: float
    end: float | None = None
    children: list[Span] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)
    error: bool = False
    # start_trace 捕获的 contextvar Token：finish_trace 凭它精确复位（P0-1）
    token: Token | None = field(default=None, repr=False, compare=False)
    # finish_trace 幂等标志（P1）：已收表的 trace 不再重复落盘
    finished: bool = field(default=False, repr=False, compare=False)

    @property
    def duration_ms(self) -> float:
        """总时长（毫秒）。未停表时读"活表"——按当前时刻算，不修改 end。"""
        end = self.end if self.end is not None else time.perf_counter()
        return (end - self.start) * 1000.0

    @property
    def exclusive_ms(self) -> float:
        """专属耗时（毫秒）= 自身时长 − 直接子 span 时长之和，下限 0（P0-3）。

        口径假设直接子 span **严格串行**；``asyncio.gather`` 等并行子 span 的
        时长互相重叠，求和会超过父时长、差值为负——此时钳 0（真实自耗无从
        从总时长里分离，0 是"归零收益"的保守上界）。聚合层
        （``scripts/aggregate_spans.py``）对旧数据里的负样本同样钳 0。
        """
        return max(0.0, self.duration_ms - sum(c.duration_ms for c in self.children))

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

    进入：创建子 span、挂到父的 children、捕获 Token 后 set 为子 span。
    退出（含异常路径）：停表、异常时标 ``error=True``、用 Token 把 contextvar
    复位到进入前的值（P0-1：重入已 finish 的 root 也不会把 _current 停在死树
    上）、异常原样向上传播。sync（``with``）与 async（``async with``）都支持。
    """

    def __init__(self, parent: Span, name: str):
        self.parent = parent
        self.name = name
        self.span: Span | None = None
        self._token: Token | None = None

    def __enter__(self) -> Span:
        span = Span(name=self.name, trace_id=self.parent.trace_id,
                    start=time.perf_counter())
        self.parent.children.append(span)
        self.span = span
        self._token = _current.set(span)
        return span

    def __exit__(self, exc_type, exc, tb) -> bool:
        span = self.span
        if span is not None:
            if exc_type is not None:
                span.error = True
            if span.end is None:
                span.end = time.perf_counter()
        _reset_current(self._token, self.parent)
        return False  # 不吞异常

    async def __aenter__(self) -> Span:
        return self.__enter__()

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return self.__exit__(exc_type, exc, tb)


# ─── trace 生命周期 ───


def start_trace(trace_id: str, name: str = "turn") -> Span:
    """创建根 span，捕获 Token 后 set 到 contextvar（finish_trace 凭 Token 复位）。
    根默认名 "turn"（§0.1 span 树的根）。"""
    root = Span(name=name, trace_id=trace_id, start=time.perf_counter())
    root.token = _current.set(root)
    return root


def finish_trace(span: Span, out_path: Path | None = None) -> None:
    """停根表并清理 contextvar。幂等（P1）：重复调用不再重复停表/落盘。

    out_path 给定则追加写一行 JSONL（一个 turn 一行，格式由
    ``middleware.collector.JsonlCollector`` 唯一持有）；不给则只停表。
    行为上"完成一条 trace"与"落盘"解耦，落不落盘由调用方决定。
    """
    if span.finished:
        return  # 幂等：一个 turn 永远只有一行 JSONL
    if span.end is None:
        span.end = time.perf_counter()
    if _current.get() is span:
        # 只在 _current 确实指向本根时复位：乱序 finish（外层先收）不得
        # clobber 内层正在使用的 context
        _reset_current(span.token, None)
    span.finished = True
    if out_path is not None:
        # 延迟导入：span 核心不在模块级依赖 collector，两个方向都不会成环
        from middleware.collector import JsonlCollector
        JsonlCollector(out_path).write(span)


def current_span() -> Span | None:
    """取 contextvar 里的当前 span（无活动 trace 时为 None）。"""
    return _current.get()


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
