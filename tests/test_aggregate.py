"""P95 聚合脚本 — TDD tests

aggregate(path) 按 span 名聚合 JSONL（Task 2 格式）里的所有 span：
count / p50 / mean / p95 / exclusive_p95，最近秩（nearest-rank）口径。
计划文档：docs/superpowers/plans/2026-12-31-span-tree.md Task 3。
"""
import json

from scripts.aggregate_spans import aggregate, main


# ─── helpers：手写 Task 2 格式的 JSONL ───


def _span(name, duration_ms, exclusive_ms, children=None):
    return {
        "name": name,
        "trace_id": "t",
        "duration_ms": duration_ms,
        "exclusive_ms": exclusive_ms,
        "error": False,
        "attrs": {},
        "children": children or [],
    }


def _write_line(path, trace_id, spans):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "trace_id": trace_id,
            "name": "turn",
            "wall_ts": 1.0,
            "total_ms": 30.0,
            "spans": spans,
        }, ensure_ascii=False) + "\n")


# ─── RED 1: 计数 + P95 ───


def test_aggregate_counts_and_p95(tmp_path):
    """3 条 trace、同名 span 多次出现 → count=3，P95 = 最大值（单条口径）"""
    path = tmp_path / "spans.jsonl"
    for i, ms in enumerate([10, 20, 30], start=1):
        _write_line(path, f"t{i}", [_span("intent", ms, ms)])

    result = aggregate(path)

    assert result["intent"]["count"] == 3
    assert result["intent"]["p95_ms"] == 30  # 样本内 P95 取最近最大值口径


# ─── RED 2: 空文件 / 单条 ───


def test_aggregate_empty_and_single(tmp_path):
    """空文件返回 {}；单条 P95 = 该值本身"""
    empty = tmp_path / "empty.jsonl"
    empty.touch()
    assert aggregate(empty) == {}

    single = tmp_path / "single.jsonl"
    _write_line(single, "t1", [_span("intent", 12.5, 12.5)])
    result = aggregate(single)
    assert result["intent"]["count"] == 1
    assert result["intent"]["p95_ms"] == 12.5
    assert result["intent"]["exclusive_p95_ms"] == 12.5


# ─── RED 3: 跨 turn 同名 span + 嵌套子树展平 ───


def test_aggregate_across_turns_same_name_and_nested(tmp_path):
    """跨 turn 同名 span 聚到同一行；嵌套子树全部展平计入"""
    path = tmp_path / "spans.jsonl"
    # turn 1: rag(50, excl 20) → 子 rag.rewrite(20)、rag.search(10)
    _write_line(path, "t1", [
        _span("rag", 50, 20, children=[
            _span("rag.rewrite", 20, 20),
            _span("rag.search", 10, 10),
        ]),
    ])
    # turn 2/3/4: rag.rewrite 20 / 30 / 40（跨 turn 同名）
    for i, ms in enumerate([20, 30, 40], start=2):
        _write_line(path, f"t{i}", [_span("rag.rewrite", ms, ms)])

    result = aggregate(path)

    # 嵌套子树与顶层 span 同等计入：rag.rewrite 共 4 次（1 次嵌套 + 3 次顶层）
    assert result["rag.rewrite"]["count"] == 4
    assert result["rag.rewrite"]["p50_ms"] == 20   # 排序 [20,20,30,40]，rank=ceil(0.5*4)=2 → 第 2 个值
    assert result["rag.rewrite"]["mean_ms"] == 27.5
    assert result["rag.rewrite"]["p95_ms"] == 40   # rank=ceil(0.95*4)=4 → 最大值
    assert result["rag.rewrite"]["exclusive_p95_ms"] == 40

    assert result["rag"]["count"] == 1
    assert result["rag"]["p95_ms"] == 50
    assert result["rag"]["exclusive_p95_ms"] == 20
    assert result["rag.search"]["count"] == 1


# ─── P0-3: 并行口径下负 exclusive 不进 §0.1 待填表 ───


def test_aggregate_negative_exclusive_clamped_to_zero(tmp_path):
    """并行子 span 场景（旧代码写出/手写的负 exclusive 样本）：钳 0，不进负值"""
    path = tmp_path / "spans.jsonl"
    # 父 100ms，两个并行子各 80ms → 串行口径 exclusive = 100-160 = -60
    _write_line(path, "t1", [
        _span("rag", 100, -60, children=[
            _span("rag.search", 80, 80),
            _span("rag.search", 80, 80),
        ]),
    ])

    result = aggregate(path)

    assert result["rag"]["exclusive_p95_ms"] >= 0  # 旧代码：-60


# ─── RED 4: CLI 打印表格 ───


def test_cli_prints_table(tmp_path, capsys):
    """CLI：python scripts/aggregate_spans.py <path> 打印聚合表格"""
    path = tmp_path / "spans.jsonl"
    _write_line(path, "t1", [_span("intent", 10, 10)])
    _write_line(path, "t2", [_span("intent", 30, 30)])

    exit_code = main([str(path)])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "intent" in out
    assert "count" in out
    assert "exclusive" in out
    assert "30" in out
