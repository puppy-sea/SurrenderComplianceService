"""P95 聚合 —— span 树 JSONL 的离线分析（调优文档 §0.1 待填表的数据源）

用法::

    python scripts/aggregate_spans.py logs/spans.jsonl

输入：Task 2 的 JSONL —— 一行一个 turn::

    {"trace_id": ..., "name": "turn", "wall_ts": ..., "total_ms": ...,
     "spans": [子 span 递归 to_dict()]}

输出：按 span 名聚合的表格（count / p50 / mean / p95 / exclusive P95），
按 exclusive P95 降序。§0.1 的口径：exclusive 才是瓶颈候选——总时长含子 span，
直接按总时长排会把嵌套耗时重复计入；"归零后收益 / 是否在关键路径"两列
需要人结合调用图填，表只负责把数据侧算对。

分位数口径：**最近秩（nearest-rank）**——rank = ceil(q × n)，取升序第 rank 个值。
n=1 时任何分位 = 该值本身（"单条 P95 = 该值本身"的唯一自洽口径）；小样本下
不插值、不外推，P95 永远取到样本内真实出现过的值（计划口径："样本内 P95
取最近最大值"）。不用 statistics.quantiles：它对 n<4 抛异常且默认插值。

exclusive 口径限制（P0-3）：``exclusive_ms`` 假设直接子 span **严格串行**；
``asyncio.gather`` 等并行子 span 的时长互相重叠，求和超过父时长、差值为负。
span 序列化侧已钳 0；这里对旧数据/手写数据里的负样本同样钳 0——负值不进
§0.1 待填表（真实自耗无从分离，0 是"归零收益"的保守上界）。
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path


def aggregate(path: Path) -> dict[str, dict]:
    """按 span 名聚合 JSONL 里的所有 span（子树递归展平，跨 turn 同名合并）。

    返回 ``{name: {count, p50_ms, mean_ms, p95_ms, exclusive_p95_ms}}``；
    空文件（或没有任何 span）返回 ``{}``。坏行（非法 JSON）跳过不崩——
    离线分析工具不因一行脏数据报废整份观测。
    """
    durations: dict[str, list[float]] = {}
    exclusives: dict[str, list[float]] = {}

    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        for span in record.get("spans", []):
            _collect(span, durations, exclusives)

    result: dict[str, dict] = {}
    for name, ds in durations.items():
        es = exclusives[name]
        result[name] = {
            "count": len(ds),
            "p50_ms": _percentile(ds, 0.50),
            "mean_ms": round(statistics.fmean(ds), 3),
            "p95_ms": _percentile(ds, 0.95),
            "exclusive_p95_ms": _percentile(es, 0.95),
        }
    return result


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：``python scripts/aggregate_spans.py logs/spans.jsonl``。"""
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 1:
        print("usage: python scripts/aggregate_spans.py <spans.jsonl>",
              file=sys.stderr)
        return 2
    path = Path(args[0])
    if not path.is_file():
        print(f"error: no such file: {path}", file=sys.stderr)
        return 2

    result = aggregate(path)
    if not result:
        print("(no spans recorded)")
        return 0

    # 按 exclusive P95 降序：先看"归零后 turn 收益"最大的候选（§0.1 第三步）
    rows = sorted(result.items(),
                  key=lambda kv: kv[1]["exclusive_p95_ms"], reverse=True)
    header = (f"{'span':<20} {'count':>5} {'p50_ms':>9} "
              f"{'mean_ms':>9} {'p95_ms':>9} {'exclusive_p95_ms':>16}")
    print(header)
    print("-" * len(header))
    for name, stats in rows:
        print(f"{name:<20} {stats['count']:>5} {stats['p50_ms']:>9} "
              f"{stats['mean_ms']:>9} {stats['p95_ms']:>9} "
              f"{stats['exclusive_p95_ms']:>16}")
    return 0


def _collect(span: dict, durations: dict[str, list[float]],
             exclusives: dict[str, list[float]]) -> None:
    """递归展平一棵 span 子树，按名字累积 duration / exclusive 样本。

    负 exclusive（并行子 span 场景，见模块 docstring）钳 0 后再累积。
    """
    name = span.get("name")
    if not name:
        return
    durations.setdefault(name, []).append(float(span.get("duration_ms", 0.0)))
    exclusive = max(0.0, float(span.get("exclusive_ms", 0.0)))
    exclusives.setdefault(name, []).append(exclusive)
    for child in span.get("children", []):
        _collect(child, durations, exclusives)


def _percentile(values: list[float], q: float) -> float:
    """最近秩分位：rank = ceil(q * n)，取升序第 rank 个值（n=1 → 该值本身）。"""
    if not values:
        return 0.0  # 防御性兜底：调用方保证非空
    ordered = sorted(values)
    rank = max(1, math.ceil(q * len(ordered)))
    return round(ordered[rank - 1], 3)


if __name__ == "__main__":
    raise SystemExit(main())
