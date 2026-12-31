"""Span 树核心 — TDD tests

Span 类（嵌套秒表）+ contextvar 异步传播 + @trace_span 装饰器（async/sync 双支持）+ exclusive time。
计划文档：docs/superpowers/plans/2026-12-31-span-tree.md Task 1。
"""
import asyncio
import time

import pytest

from middleware.span import current_span, finish_trace, start_trace, trace_span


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


# ─── P0-1: contextvar 用 Token 复位（嵌套/重入不串树）───


def test_nested_start_trace_finish_restores_outer():
    """嵌套 start_trace/finish_trace 后 current_span() 仍返回外层 span
    （未来功能节点套 Gateway 的场景：内层收表不得把 _current 置 None 破坏外层）"""
    outer = start_trace("t-outer")
    inner = start_trace("t-inner")
    assert current_span() is inner
    finish_trace(inner)
    assert current_span() is outer
    finish_trace(outer)
    assert current_span() is None


def test_nested_trace_inside_child_restores_enclosing_child():
    """外层 child 里做嵌套 trace：内层收表后恢复的是包裹中的 child span"""
    outer = start_trace("t-out")
    with outer.child("outer_step") as step:
        inner = start_trace("t-in")
        assert current_span() is inner
        finish_trace(inner)
        assert current_span() is step
    finish_trace(outer)
    assert current_span() is None


def test_child_exit_after_root_finished_restores_pre_entry_state():
    """重入已 finish 的 root：child 退出后 _current 复位到进入前的值，
    不停在死树上（旧 bug：set(parent) 把 _current 写回死 root）"""
    root = start_trace("t-dead")
    finish_trace(root)
    with root.child("late"):
        assert current_span() is not None
    assert current_span() is None


def test_trace_span_after_reentry_does_not_attach_to_dead_root():
    """重入死树后 @trace_span 不得静默挂到死树上（自建新根）"""
    root = start_trace("t-zombie")
    finish_trace(root)
    with root.child("late"):
        pass

    @trace_span("solo")
    def fn():
        return 42

    assert fn() == 42
    assert [c.name for c in root.children] == ["late"]  # "solo" 不得出现在死树上


# ─── P0-3: exclusive_ms 并行子 span 下不为负 ───


def test_exclusive_ms_not_negative_with_parallel_children():
    """asyncio.gather 两个并行子 span：时长重叠求和会大于父时长，exclusive 钳 0
    （串行口径假设写进了 exclusive_ms 文档；负值不得流入观测数据）"""
    async def run():
        root = start_trace("t-par")

        async def sub(name):
            with root.child(name):
                await asyncio.sleep(0.02)

        await asyncio.gather(sub("left"), sub("right"))
        return root

    root = asyncio.run(run())
    assert len(root.children) == 2
    assert root.exclusive_ms >= 0  # 旧代码：约 -20ms


def test_error_in_parallel_gather_child_marks_only_that_span():
    """gather 里一个子任务抛异常：只标那一个子 span error=True，
    兄弟 span 不受牵连，异常仍传给 gather 调用方（失败+并发复合场景）"""
    async def run():
        root = start_trace("t-par-err")

        async def ok():
            with root.child("ok_step"):
                await asyncio.sleep(0.01)

        async def boom():
            with root.child("boom_step"):
                raise RuntimeError("x")

        results = await asyncio.gather(ok(), boom(), return_exceptions=True)
        return root, results

    root, results = asyncio.run(run())
    by_name = {c.name: c for c in root.children}
    assert by_name["ok_step"].error is False
    assert by_name["boom_step"].error is True
    assert any(isinstance(r, RuntimeError) for r in results)
    finish_trace(root)


# ─── P1: finish_trace 幂等 ───


def test_finish_trace_idempotent(tmp_path):
    """重复 finish_trace：不重复写 JSONL（一个 turn 永远只有一行）"""
    path = tmp_path / "spans.jsonl"
    root = start_trace("t-idem")
    with root.child("step"):
        pass
    finish_trace(root, out_path=path)
    first_duration = root.duration_ms

    time.sleep(0.01)
    finish_trace(root, out_path=path)  # 旧代码：又追加一行

    lines = path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1                      # 旧代码：2 行
    assert root.duration_ms == pytest.approx(first_duration)  # 表不重停
