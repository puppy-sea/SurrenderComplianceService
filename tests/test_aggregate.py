"""P95 聚合脚本 — TDD tests

aggregate(path) 按 span 名聚合 JSONL 里的所有 span（含根 turn 折叠的伪 span
行，P0-4）：count / p50 / mean / p95 / exclusive_p95，最近秩（nearest-rank）口径。
计划文档：docs/superpowers/plans/2026-12-31-span-tree.md Task 3。
"""
import json

from scripts.aggregate_spans import aggregate, main


# ─── helpers：手写 JSONL（P0-4 统一格式：根 to_dict() 展开在行级 + wall_ts）───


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


def _write_line(path, trace_id, children, name="turn", duration_ms=30.0):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "name": name,
            "trace_id": trace_id,
            "start": 1.0,
            "end": 2.0,
            "duration_ms": duration_ms,
            "exclusive_ms": 0.0,
            "error": False,
            "attrs": {},
            "children": children,
            "wall_ts": 1.0,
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


# ─── P0-4: 根 turn 折叠进聚合表 ───


def test_aggregate_turn_row_from_root_duration(tmp_path):
    """根 turn 折叠成伪 span 行：§0.1 第一步"取 P95 那一档的 turn"有数据源；
    exclusive 对根无意义 → None（不参与瓶颈候选排序）"""
    path = tmp_path / "spans.jsonl"
    _write_line(path, "t1", [], duration_ms=10.0)
    _write_line(path, "t2", [], duration_ms=20.0)
    _write_line(path, "t3", [_span("intent", 5, 5)], duration_ms=30.0)

    result = aggregate(path)

    turn = result["turn"]  # 旧代码：根不进聚合表 → KeyError
    assert turn["count"] == 3
    assert turn["p50_ms"] == 20      # [10,20,30]，rank=ceil(.5*3)=2 → 20
    assert turn["mean_ms"] == 20
    assert turn["p95_ms"] == 30      # rank=ceil(.95*3)=3 → 30
    assert turn["exclusive_p95_ms"] is None  # 根的 exclusive 跳过
    assert result["intent"]["count"] == 1    # 子 span 照常展平


def test_aggregate_reads_legacy_total_ms_spans_format(tmp_path):
    """旧格式行（P0-4 之前写出的 total_ms + spans）仍可读，不报废旧观测数据"""
    path = tmp_path / "legacy.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "trace_id": "t1", "name": "turn", "wall_ts": 1.0,
            "total_ms": 42.0, "spans": [_span("intent", 10, 10)],
        }) + "\n")

    result = aggregate(path)

    assert result["turn"]["count"] == 1
    assert result["turn"]["p95_ms"] == 42
    assert result["intent"]["count"] == 1


# ─── P1: 合法 JSON 但非 dict 的行 / 脏 children 条目 ───


def test_aggregate_skips_non_dict_json_lines(tmp_path):
    """合法 JSON 但非 dict 的行（数组/数字/字符串/null）与坏 JSON 一起混进文件：
    全部跳过不崩，好行照常聚合（旧代码对非 dict 行 AttributeError）"""
    path = tmp_path / "dirty.jsonl"
    _write_line(path, "t1", [_span("intent", 10, 10)])
    with path.open("a", encoding="utf-8") as f:
        f.write("[1, 2, 3]\n")     # list
        f.write("42\n")            # int
        f.write("\"a string\"\n")  # str
        f.write("null\n")          # None
        f.write("{not json\n")     # 非法 JSON（原有行为：跳过）
        f.write("\n")              # 空行（原有行为：跳过）
    _write_line(path, "t2", [_span("intent", 30, 30)])

    result = aggregate(path)

    assert result["intent"]["count"] == 2  # 脏行不报废整份观测
    assert result["turn"]["count"] == 2


def test_aggregate_skips_non_dict_children_entries(tmp_path):
    """children 里混进非 dict 条目（坏写入/手工编辑）：跳过不崩"""
    path = tmp_path / "dirty_children.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "name": "turn", "trace_id": "t1", "duration_ms": 30.0,
            "children": [_span("intent", 10, 10), "garbage", 42, None],
            "wall_ts": 1.0,
        }, ensure_ascii=False) + "\n")

    result = aggregate(path)

    assert result["intent"]["count"] == 1
    assert result["turn"]["count"] == 1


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
    assert "turn" in out          # P0-4：turn 行也进表
    assert "count" in out
    assert "exclusive" in out
    assert "30" in out
