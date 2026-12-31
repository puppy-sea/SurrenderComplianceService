"""MeteringStore 落 Redis + cost_fen 单价表 — TDD tests

Redis 用 unittest.mock.Mock 模拟（零新依赖约束：不引入 fakeredis）。
"""
import json
import logging
import time
from unittest.mock import Mock

import pytest

from llm.metering import (
    MODEL_PRICES,
    LLMCallRecord,
    MeteringStore,
    compute_cost_fen,
    cost_daily_key,
)


def make_record(**overrides) -> LLMCallRecord:
    """默认一条 gpt-4o / 1000 输入 + 500 输出的成功记录，字段可覆盖。"""
    base = dict(
        trace_id="trace-redis-1",
        task_type="notice_generation",
        model_name="gpt-4o",
        provider="openai",
        prompt_tokens=1000,
        completion_tokens=500,
        cost_fen=0,
        timestamp=time.time(),
    )
    base.update(overrides)
    return LLMCallRecord(**base)


# ─── RED 1: record 落 Redis —— 日累计成本 INCRBYFLOAT 值 = cost_fen/100 ───


def test_record_writes_daily_cost_to_redis():
    """record() → INCRBYFLOAT cost:daily:{今天} {cost_fen/100}（元）"""
    redis = Mock()
    store = MeteringStore(redis=redis)

    store.record(make_record())

    day = time.strftime("%Y-%m-%d")
    # gpt-4o 1000 输入 + 500 输出 → cost_fen=2（见 RED 4 手算）→ 0.02 元
    redis.incrbyfloat.assert_called_once_with(f"cost:daily:{day}", 0.02)


# ─── RED 2: record 落 Redis —— 按 task_type 计数 HINCRBY ───


def test_record_counts_by_task_type():
    """record() → HINCRBY metering:{今天} {task_type} 1"""
    redis = Mock()
    store = MeteringStore(redis=redis)

    store.record(make_record(task_type="intent"))

    day = time.strftime("%Y-%m-%d")
    redis.hincrby.assert_called_once_with(f"metering:{day}", "intent", 1)


# ─── RED 3: record 落 Redis —— 原始记录 JSON 追加到 List ───


def test_record_appends_json_record_to_redis_list():
    """record() → RPUSH metering:records:{今天}，一行一条 JSON（含全部字段）"""
    redis = Mock()
    store = MeteringStore(redis=redis)

    store.record(make_record(prompt_tokens=30, completion_tokens=8))

    day = time.strftime("%Y-%m-%d")
    redis.rpush.assert_called_once()
    key, payload = redis.rpush.call_args.args
    assert key == f"metering:records:{day}"
    stored = json.loads(payload)
    assert stored["trace_id"] == "trace-redis-1"
    assert stored["task_type"] == "notice_generation"
    assert stored["model_name"] == "gpt-4o"
    assert stored["provider"] == "openai"
    assert stored["prompt_tokens"] == 30
    assert stored["completion_tokens"] == 8
    assert stored["status"] == "success"


# ─── RED 4: 全部 key 设 TTL 35 天 ───


def test_record_sets_35_day_ttl_on_all_keys():
    """三个 key 都要 EXPIRE 35 天（35×24×3600 秒，月度对账够用）"""
    redis = Mock()
    store = MeteringStore(redis=redis)

    store.record(make_record())

    day = time.strftime("%Y-%m-%d")
    ttl = 35 * 24 * 3600
    for key in (f"cost:daily:{day}", f"metering:{day}", f"metering:records:{day}"):
        redis.expire.assert_any_call(key, ttl)
    assert redis.expire.call_count == 3


# ─── RED 5: Redis 写失败 → warning + print 兜底，不抛异常 ───


def test_record_falls_back_to_print_when_redis_write_fails(capsys):
    """redis 方法抛异常 → record() 正常返回 + print，绝不向上抛（计量不能挡用户回复）"""
    redis = Mock()
    redis.incrbyfloat.side_effect = Exception("connection refused")
    store = MeteringStore(redis=redis)

    store.record(make_record())  # 不应抛异常

    out = capsys.readouterr().out
    assert "[METERING]" in out
    assert "trace-redis-1" in out


# ─── RED 6: redis=None → 纯 print（现有行为不破坏）───


def test_record_prints_when_redis_is_none(capsys):
    """不传 redis → 退化为 print，与接入 Redis 前行为一致"""
    store = MeteringStore()

    store.record(make_record())

    out = capsys.readouterr().out
    assert "[METERING]" in out
    assert "status=success" in out


# ─── RED 7: cost_fen 按单价表计算（gpt-4o 手算验证）───


def test_compute_cost_fen_gpt4o_hand_calculated():
    """gpt-4o 单价：输入 9.0 元/百万、输出 18.0 元/百万（OpenAI 官方价 ×7.2 汇率）
    1000 输入 token：9.0×1000/1e6 元 = 0.9 分 → round = 1 分
    500 输出 token：18.0×500/1e6 元 = 0.9 分 → round = 1 分
    合计 2 分。
    """
    assert compute_cost_fen("gpt-4o", 1000, 500) == 2
    # 大用量：100 万输入 + 100 万输出 = 9 元 + 18 元 = 2700 分
    assert compute_cost_fen("gpt-4o", 1_000_000, 1_000_000) == 2700
    # 失败路径：0 token → 0 分
    assert compute_cost_fen("gpt-4o", 0, 0) == 0
    # 结果必须是整数分
    assert isinstance(compute_cost_fen("gpt-4o", 1000, 500), int)


def test_compute_cost_fen_unknown_model_returns_zero_with_warning(caplog):
    """单价表缺失的模型 → cost_fen=0 + warning（宁可少计不可错计）"""
    with caplog.at_level(logging.WARNING):
        assert compute_cost_fen("totally-unknown-model", 1000, 500) == 0
    assert any("totally-unknown-model" in rec.getMessage() for rec in caplog.records)


def test_record_recomputes_cost_fen_from_price_table():
    """record() 内部按 model_name 重算并覆盖 cost_fen——调用方传的值不作数
    （gateway 传 0 死值，口径统一由 metering 负责）"""
    redis = Mock()
    store = MeteringStore(redis=redis)

    call = make_record(cost_fen=999)  # 故意传错值
    store.record(call)

    assert call.cost_fen == 2  # 被单价表覆盖：1000 输入 + 500 输出 → 2 分
    redis.incrbyfloat.assert_called_once_with(cost_daily_key(), 0.02)


# ─── RED 8: 单价表内容（折算口径钉死）───


def test_model_prices_gpt4o_conversion():
    """gpt-4o：1.25 美元/百万输入 × 7.2 = 9.0 元；2.5 美元/百万输出 × 7.2 = 18.0 元"""
    assert MODEL_PRICES["gpt-4o"]["input_yuan_per_mtok"] == pytest.approx(9.0)
    assert MODEL_PRICES["gpt-4o"]["output_yuan_per_mtok"] == pytest.approx(18.0)
    # 其余两个模型用占位值，但必须存在（缺了 → cost_fen=0 的静默黑洞）
    assert "gpt-4o-mini" in MODEL_PRICES
    assert "claude-haiku-5-5" in MODEL_PRICES


# ─── RED 9: LLMCallRecord 新增 status 字段，默认 "success" ───


def test_llm_call_record_status_defaults_to_success():
    """不传 status → "success"（失败路径才显式传 "failed"/"retryable"/...）"""
    record = LLMCallRecord(
        trace_id="t", task_type="intent", model_name="gpt-4o", provider="openai",
        prompt_tokens=1, completion_tokens=1, cost_fen=1, timestamp=time.time(),
    )
    assert record.status == "success"


def test_llm_call_record_status_field_is_serialized():
    """status 要进 JSON 明细（失败记录的对账依据）"""
    redis = Mock()
    store = MeteringStore(redis=redis)

    store.record(make_record(status="unavailable"))

    stored = json.loads(redis.rpush.call_args.args[1])
    assert stored["status"] == "unavailable"


# ─── RED 10: cost_daily_key 格式（BudgetGuard 读取方共用）───


def test_cost_daily_key_format():
    assert cost_daily_key("2026-12-31") == "cost:daily:2026-12-31"
    assert cost_daily_key() == f"cost:daily:{time.strftime('%Y-%m-%d')}"
