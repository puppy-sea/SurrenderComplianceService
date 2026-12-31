"""Span 树核心 — TDD tests

Span 类（嵌套秒表）+ contextvar 异步传播 + @trace_span 装饰器（async/sync 双支持）+ exclusive time。
计划文档：docs/superpowers/plans/2026-12-31-span-tree.md Task 1。
"""
import asyncio
import time

import pytest

from middleware.span import finish_trace, start_trace, trace_span


def test_span_duration_and_exclusive():
    """子 span 的时长不计入父的 exclusive"""
    root = start_trace("t1")
    root.attr(model="gpt-4o")
    with root.child("step_a"):
        time.sleep(0.01)
    time.sleep(0.01)
    finish_trace(root)
    assert root.duration_ms >= 20
    a = root.children[0]
    assert a.name == "step_a"
    assert a.duration_ms >= 10
    assert root.exclusive_ms + a.duration_ms <= root.duration_ms + 5  # 5ms 容差
    assert root.attrs["model"] == "gpt-4o"


def test_error_inside_child_still_records_and_reraises():
    """子 span 内抛异常：span 记录 error=True，异常向上传播不吞"""
    root = start_trace("t2")
    with pytest.raises(RuntimeError):
        with root.child("boom"):
            raise RuntimeError("x")
    finish_trace(root)
    assert root.children[0].error is True


def test_decorator_on_async_and_sync():
    """装饰器对 async 和 sync 函数都工作，自动挂到当前 span"""
    root = start_trace("t3")

    @trace_span("async_op")
    async def aop(): return 1

    @trace_span("sync_op")
    def sop(): return 2

    assert asyncio.run(aop()) == 1
    assert sop() == 2
    finish_trace(root)
    names = [c.name for c in root.children]
    assert names == ["async_op", "sync_op"]
    assert aop.__name__ == "aop"  # functools.wraps


def test_decorator_without_root_creates_own_trace():
    """没有当前 span 时装饰器自建根，不崩"""
    @trace_span("solo")
    def solo(): return 3
    assert solo() == 3


def test_concurrent_turns_isolated_by_contextvar():
    """两个并发 turn 的 span 互不串树"""
    async def turn(tag):
        root = start_trace(tag)
        await asyncio.sleep(0.01)
        with root.child(f"step_{tag}"):
            await asyncio.sleep(0.01)
        return root

    async def run():
        return await asyncio.gather(turn("A"), turn("B"))

    ra, rb = asyncio.run(run())
    assert [c.name for c in ra.children] == ["step_A"]
    assert [c.name for c in rb.children] == ["step_B"]


def test_exclusive_time_excludes_grandchildren():
    """exclusive 只扣直接子 span：孙辈已计入子辈，不再从父扣一遍"""
    root = start_trace("t4")
    with root.child("mid") as mid:
        with mid.child("leaf") as leaf:
            time.sleep(0.01)
    time.sleep(0.01)
    finish_trace(root)

    # root.exclusive = root.duration − mid.duration（孙辈 leaf 不直接从 root 扣）
    assert root.exclusive_ms == pytest.approx(root.duration_ms - mid.duration_ms)
    # mid.exclusive = mid.duration − leaf.duration
    assert mid.exclusive_ms == pytest.approx(mid.duration_ms - leaf.duration_ms)
    assert leaf.name == "leaf" and mid.children == [leaf]
