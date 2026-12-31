"""BudgetGuard 成本护栏 — TDD tests

Redis 用 unittest.mock.Mock 模拟（零新依赖约束）。
含 Gateway 集成：预算超限 → generate 不调 provider 直接兜底。
"""
import logging
import time
from unittest.mock import Mock

import pytest

from llm.budget import BudgetExceededError, BudgetGuard
from llm.gateway import FALLBACK_RESPONSE, LLMGateway
from llm.masker import PromptMasker
from llm.metering import MeteringStore, cost_daily_key
from llm.models import ChatResult
from llm.router import RuleRouter
from tests.test_gateway import FakeProvider, cloud_target

# gateway 集成部分的 generate() 是协程
pytestmark = pytest.mark.asyncio


def redis_with_cost(value) -> Mock:
    """GET cost:daily:{今天} 返回给定累计成本（元，字符串口径同 Redis）。"""
    redis = Mock()
    redis.get.return_value = value
    return redis


def guarded_gateway(rules, providers, budget_guard) -> LLMGateway:
    return LLMGateway(RuleRouter(rules=rules), PromptMasker(), providers,
                      MeteringStore(), budget_guard=budget_guard)


# ─── RED 1: 超限 → raise BudgetExceededError ───


def test_budget_exceeded_raises():
    guard = BudgetGuard(redis_with_cost("600"), daily_limit_yuan=500)
    with pytest.raises(BudgetExceededError):
        guard.check()


def test_budget_exceeded_error_is_exception():
    assert issubclass(BudgetExceededError, Exception)


# ─── RED 2: 未超限 → 正常放行 ───


def test_budget_under_limit_passes():
    BudgetGuard(redis_with_cost("100"), daily_limit_yuan=500).check()  # 不抛


def test_budget_missing_key_means_zero_spent():
    """key 不存在（今天还没花钱）→ 累计 0，放行"""
    BudgetGuard(redis_with_cost(None), daily_limit_yuan=500).check()  # 不抛


# ─── RED 3: 80% 阈值 → warning 不阻塞 ───


def test_budget_at_80_percent_warns_but_does_not_block(caplog):
    guard = BudgetGuard(redis_with_cost("400"), daily_limit_yuan=500)
    with caplog.at_level(logging.WARNING):
        guard.check()  # 不抛异常
    assert any("80%" in rec.getMessage() for rec in caplog.records)


# ─── RED 4: Redis 不可用 → fail-open（不抛异常，warning）───


def test_budget_redis_failure_fails_open(caplog):
    redis = Mock()
    redis.get.side_effect = Exception("redis down")
    guard = BudgetGuard(redis, daily_limit_yuan=500)
    with caplog.at_level(logging.WARNING):
        guard.check()  # 不抛异常
    assert any("fail-open" in rec.getMessage() for rec in caplog.records)


def test_budget_guard_without_redis_fails_open():
    """redis=None（没配 Redis）→ 同样 fail-open"""
    BudgetGuard(None, daily_limit_yuan=500).check()  # 不抛


# ─── RED 5: 读对 key —— cost:daily:{今天} ───


def test_budget_reads_cost_daily_key_of_today():
    """BudgetGuard 与 MeteringStore 共用 cost:daily key（metering 写、budget 读）"""
    redis = redis_with_cost("0")
    BudgetGuard(redis, daily_limit_yuan=500).check()
    redis.get.assert_called_once_with(cost_daily_key())


# ─── RED 6: 预算超限 → generate 返回 fallback，不调 provider ───


async def test_generate_returns_fallback_when_budget_exceeded():
    provider = FakeProvider()
    guard = BudgetGuard(redis_with_cost("600"), daily_limit_yuan=500)
    gateway = guarded_gateway(
        {"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider}, guard
    )

    result = await gateway.generate("你好", "intent")

    assert result.text == FALLBACK_RESPONSE["intent"]
    assert result.provider == "fallback"
    assert result.finish_reason == "fallback"
    provider.health_check.assert_not_awaited()
    provider.generate.assert_not_awaited()


# ─── RED 7: 预算 80% → 只 warning，不阻塞 ───


async def test_generate_proceeds_at_80_percent_of_budget():
    expected = ChatResult(
        text="ok", model="test-model", provider="test",
        finish_reason="stop", latency_ms=1.0, usage={},
    )
    provider = FakeProvider(generate_result=expected)
    guard = BudgetGuard(redis_with_cost("400"), daily_limit_yuan=500)
    gateway = guarded_gateway(
        {"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider}, guard
    )

    result = await gateway.generate("你好", "intent")

    assert result is expected
    provider.generate.assert_awaited_once()


# ─── RED 8: 预算 Redis 挂了 → fail-open，业务照常 ───


async def test_generate_proceeds_when_budget_redis_is_down():
    expected = ChatResult(
        text="ok", model="test-model", provider="test",
        finish_reason="stop", latency_ms=1.0, usage={},
    )
    provider = FakeProvider(generate_result=expected)
    redis = Mock()
    redis.get.side_effect = Exception("redis down")
    guard = BudgetGuard(redis, daily_limit_yuan=500)
    gateway = guarded_gateway(
        {"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider}, guard
    )

    result = await gateway.generate("你好", "intent")

    assert result is expected
    provider.generate.assert_awaited_once()


# ─── RED 9: budget_guard=None → 行为不变 ───


async def test_generate_behaves_normally_without_budget_guard():
    expected = ChatResult(
        text="ok", model="test-model", provider="test",
        finish_reason="stop", latency_ms=1.0, usage={},
    )
    provider = FakeProvider(generate_result=expected)
    gateway = guarded_gateway(
        {"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider}, None
    )

    result = await gateway.generate("你好", "intent", deadline=time.time() + 60)

    assert result is expected
    provider.generate.assert_awaited_once()
