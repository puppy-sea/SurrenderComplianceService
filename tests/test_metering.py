"""Metering 计量层 — TDD tests"""
import pytest
import time
from llm.metering import LLMCallRecord, MeteringStore


# ─── RED 1: 创建 LLMCallRecord 对象成功，字段正确 ───

def test_create_llm_call_record_fields_correct():
    """LLMCallRecord 应正确创建，所有字段值与构造参数一致"""
    now = time.time()
    record = LLMCallRecord(
        trace_id="trace-abc-123",
        task_type="compliance_judge",
        model_name="gpt-4o",
        provider="openai",
        prompt_tokens=150,
        completion_tokens=80,
        cost_fen=50,          # 0.5 元 = 50 分
        timestamp=now,
        retry_count=1,
        latency_ms=320.5,
        finish_reason="stop",
    )

    assert record.trace_id == "trace-abc-123"
    assert record.task_type == "compliance_judge"
    assert record.model_name == "gpt-4o"
    assert record.provider == "openai"
    assert record.prompt_tokens == 150
    assert record.completion_tokens == 80
    assert record.cost_fen == 50
    assert record.timestamp == now
    assert record.retry_count == 1
    assert record.latency_ms == 320.5
    assert record.finish_reason == "stop"


# ─── RED 2: MeteringStore.record() 不抛异常 ───

def test_metering_store_record_no_exception():
    """MeteringStore.record() 应正常执行，不抛任何异常"""
    store = MeteringStore()
    record = LLMCallRecord(
        trace_id="trace-001",
        task_type="notice_generation",
        model_name="claude-haiku-5-5",
        provider="anthropic",
        prompt_tokens=200,
        completion_tokens=100,
        cost_fen=30,          # 0.3 元 = 30 分
        timestamp=time.time(),
    )

    # 不应抛异常
    store.record(record)


# ─── RED 3: cost_fen 使用整数（分）——0.5 元 = 50 分 ───

def test_cost_fen_is_integer_cents():
    """cost_fen 应为整型，表示分。0.5 元 = 50 分"""
    record = LLMCallRecord(
        trace_id="trace-cost-test",
        task_type="intent",
        model_name="gpt-4o",
        provider="openai",
        prompt_tokens=1000,
        completion_tokens=500,
        cost_fen=50,          # 0.5 元
        timestamp=time.time(),
    )

    # cost_fen 必须是 int，不是 float
    assert isinstance(record.cost_fen, int), f"cost_fen 应为 int，实际为 {type(record.cost_fen)}"
    assert record.cost_fen == 50

    # 不是 0.5（避免浮点精度问题）
    assert record.cost_fen != 0.5

    # 边界测试：1 分
    record_one_fen = LLMCallRecord(
        trace_id="trace-one-fen",
        task_type="intent",
        model_name="gpt-4o",
        provider="openai",
        prompt_tokens=1,
        completion_tokens=1,
        cost_fen=1,
        timestamp=time.time(),
    )
    assert record_one_fen.cost_fen == 1
    assert isinstance(record_one_fen.cost_fen, int)


# ─── RED 4: timestamp 是合理的 Unix 时间戳 ───

def test_timestamp_is_reasonable_unix_timestamp():
    """timestamp 应为合理的 Unix 时间戳，约 1700000000（2023-11-14）以上"""
    record = LLMCallRecord(
        trace_id="trace-ts-test",
        task_type="compliance_judge",
        model_name="claude-haiku-5-5",
        provider="anthropic",
        prompt_tokens=10,
        completion_tokens=5,
        cost_fen=5,
        timestamp=time.time(),
    )

    # 时间戳应在合理区间：
    # - 大于 1700000000（约 2023-11-14，在此之前项目不存在）
    # - 小于未来 1 年（避免明显错误的时间戳）
    assert record.timestamp > 1700000000, (
        f"timestamp {record.timestamp} 太小，应在 1700000000 以上"
    )
    assert record.timestamp < 4102444800, (  # 2100-01-01
        f"timestamp {record.timestamp} 太大，不应超过 2100 年"
    )