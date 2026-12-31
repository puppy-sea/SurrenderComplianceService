"""LLM Gateway 主入口 — TDD tests

四层串联：路由 → 脱敏 → adapter → 主备切换。
所有 provider 都是 mock（AsyncMock），不做真实网络调用。
"""
import time
from unittest.mock import AsyncMock, patch

import pytest

from llm.config import SENSITIVITY_MAP
from llm.gateway import FALLBACK_RESPONSE, LLMGateway
from llm.masker import PromptMasker
from llm.metering import LLMCallRecord, MeteringStore
from llm.models import ChatResult, ProviderType, RouteTarget, SensitivityLevel
from llm.provider import (
    MalformedResponseError,
    ProviderFatalError,
    ProviderRetryableError,
    ProviderUnavailableError,
)
from llm.router import RuleRouter

# generate() 是协程——本文件所有测试都是 async
pytestmark = pytest.mark.asyncio


# ─── Test doubles & helpers ───


class FakeProvider:
    """Mock provider：health_check / generate 都是 AsyncMock。

    不继承 LLMProvider——基类构造会创建真实的 httpx.AsyncClient，测试里不需要。
    """

    def __init__(self, healthy=True, generate_result=None, generate_error=None):
        self.health_check = AsyncMock(return_value=healthy)
        self.generate = AsyncMock(
            return_value=generate_result
            or ChatResult(
                text="ok", model="test-model", provider="test",
                finish_reason="stop", latency_ms=1.0, usage={},
            )
        )
        if generate_error is not None:
            self.generate = AsyncMock(side_effect=generate_error)


def cloud_target(provider_name, model_name="test-model", priority=1):
    return RouteTarget(
        provider_name=provider_name,
        provider_type=ProviderType.CLOUD,
        model_name=model_name,
        priority=priority,
    )


def local_target(provider_name, model_name="local-model", priority=1):
    return RouteTarget(
        provider_name=provider_name,
        provider_type=ProviderType.LOCAL,
        model_name=model_name,
        priority=priority,
    )


def make_gateway(rules, providers) -> LLMGateway:
    router = RuleRouter(rules=rules)
    return LLMGateway(router, PromptMasker(), providers, MeteringStore())


# ─── RED 1: 空 prompt → ValueError ───


async def test_empty_prompt_raises_value_error():
    """空 prompt → 抛 ValueError，而不是把空 prompt 发给 LLM"""
    provider = FakeProvider()
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    with pytest.raises(ValueError):
        await gateway.generate("", "intent")

    provider.health_check.assert_not_awaited()
    provider.generate.assert_not_awaited()


# ─── RED 2: 正常路由（脱敏 → 调用 → 计量 → 返回）───


async def test_generate_routes_to_provider_with_masked_prompt_and_records_metering():
    """正常路由：云端 provider 收到脱敏后的 prompt 和路由表里的 model；
    返回 provider 的 ChatResult，并记一条 LLMCallRecord"""
    expected = ChatResult(
        text="关于您的退保事宜……", model="gpt-4o", provider="openai",
        finish_reason="stop", latency_ms=12.5,
        usage={"prompt_tokens": 30, "completion_tokens": 8},
    )
    provider = FakeProvider(generate_result=expected)
    gateway = make_gateway(
        {"notice_generation": [cloud_target("openai-gpt4o", model_name="gpt-4o")]},
        {"openai-gpt4o": provider},
    )

    with patch.object(gateway.metering_store, "record") as record:
        result = await gateway.generate("投保人手机号 13800138000，应退 12350 元", "notice_generation")

    provider.generate.assert_awaited_once_with("投保人手机号 138****8000，应退 [amount_1] 元", "gpt-4o")
    assert result is expected

    record.assert_called_once()
    metered = record.call_args.args[0]
    assert isinstance(metered, LLMCallRecord)
    assert metered.task_type == "notice_generation"
    assert metered.model_name == "gpt-4o"
    assert metered.provider == "openai"
    assert metered.prompt_tokens == 30
    assert metered.completion_tokens == 8
    assert metered.latency_ms == 12.5
    assert metered.finish_reason == "stop"
    assert metered.retry_count == 0
    assert metered.trace_id


# ─── RED 3: 主 provider 挂 → 自动切备 ───


async def test_failover_to_backup_when_primary_fails():
    """主 provider.generate 抛异常 → 备用 provider 被调用并返回结果"""
    primary = FakeProvider(generate_error=ProviderUnavailableError("primary is down"))
    backup_result = ChatResult(
        text="ok from backup", model="backup-model", provider="backup",
        finish_reason="stop", latency_ms=2.0,
    )
    backup = FakeProvider(generate_result=backup_result)
    gateway = make_gateway(
        {
            "intent": [
                cloud_target("primary", model_name="primary-model", priority=1),
                cloud_target("backup", model_name="backup-model", priority=2),
            ]
        },
        {"primary": primary, "backup": backup},
    )

    result = await gateway.generate("我要退保", "intent")

    assert result is backup_result
    primary.generate.assert_awaited_once()
    backup.generate.assert_awaited_once_with("我要退保", "backup-model")


# ─── RED 4: 全挂 → 返回 FALLBACK ───


async def test_returns_fallback_when_all_providers_fail():
    """所有 provider 都挂 → 不抛异常，返回 FALLBACK_RESPONSE[task_type]"""
    primary = FakeProvider(generate_error=ProviderUnavailableError("primary is down"))
    backup = FakeProvider(generate_error=TimeoutError("backup timed out"))
    gateway = make_gateway(
        {
            "notice_generation": [
                cloud_target("primary", priority=1),
                cloud_target("backup", priority=2),
            ]
        },
        {"primary": primary, "backup": backup},
    )

    result = await gateway.generate("张先生要退保，已交保费 12350 元", "notice_generation")

    assert result.text == FALLBACK_RESPONSE["notice_generation"]
    assert result.provider == "fallback"
    assert result.finish_reason == "fallback"
    assert result.model == ""
    primary.generate.assert_awaited_once()
    backup.generate.assert_awaited_once()

    # 没有配置路由（targets 为空）时同样走兜底，不抛异常
    unrouted = make_gateway(rules={}, providers={})
    result = await unrouted.generate("你好", "slot_fill")
    assert result.text == FALLBACK_RESPONSE["slot_fill"]
    assert result.provider == "fallback"
    assert result.finish_reason == "fallback"


# ─── RED 5: NONE sensitivity 云端不脱敏 ───


async def test_cloud_provider_gets_original_prompt_when_sensitivity_is_none():
    """task_type 不在 SENSITIVITY_MAP 中 → 按 NONE 处理 → 云端 provider 收到原 prompt"""
    assert SENSITIVITY_MAP.get("intent", SensitivityLevel.NONE) is SensitivityLevel.NONE  # 前提
    prompt = "客户去年买了保险，金额 12350 元，联系电话 13800138000"
    provider = FakeProvider()
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    await gateway.generate(prompt, "intent")

    provider.generate.assert_awaited_once_with(prompt, "test-model")


# ─── RED 6: SENSITIVE 云端脱敏 ───


async def test_cloud_provider_gets_masked_prompt_for_sensitive_task():
    """notice_generation 是 SENSITIVE → 云端 provider 收到的 prompt 里金额已被替换"""
    provider = FakeProvider()
    gateway = make_gateway(
        {"notice_generation": [cloud_target("cloud-large")]}, {"cloud-large": provider}
    )

    await gateway.generate("张先生要退保，已交保费 12350 元", "notice_generation")

    sent_prompt = provider.generate.await_args.args[0]
    assert "[amount_1] 元" in sent_prompt
    assert "12350" not in sent_prompt


# ─── RED 7: 本地 provider 不脱敏 ───


async def test_local_provider_gets_original_prompt_even_for_sensitive_task():
    """同一个 SENSITIVE 任务：走云端会脱敏，走本地（数据不出域）保持原文"""
    prompt = "张先生要退保，已交保费 12350 元，联系电话 13800138000"

    local = FakeProvider()
    gateway = make_gateway({"notice_generation": [local_target("vllm-local")]}, {"vllm-local": local})
    await gateway.generate(prompt, "notice_generation")
    local.generate.assert_awaited_once_with(prompt, "local-model")

    # 对照组：同一 prompt 路由到云端 provider 时会被脱敏
    cloud = FakeProvider()
    gateway = make_gateway({"notice_generation": [cloud_target("cloud-large")]}, {"cloud-large": cloud})
    await gateway.generate(prompt, "notice_generation")
    assert cloud.generate.await_args.args[0] != prompt


# ─── RED 8: 健康检查缓存 5s 内只调一次 health_check() ───


async def test_health_check_is_cached_within_ttl():
    """两次 generate 间隔在 5s TTL 内 → health_check() 只被调 1 次"""
    provider = FakeProvider()
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    await gateway.generate("你好", "intent")
    await gateway.generate("再问一个问题", "intent")

    provider.health_check.assert_awaited_once()
    assert provider.generate.await_count == 2  # 第二次调用照常打到了 provider（缓存值是 healthy）


# ─── RED 9: generate 失败 → 消极发现立刻标记 unhealthy ───


async def test_generate_failure_marks_provider_unhealthy_immediately():
    """generate() 抛异常 → _health_cache 立刻变为 (False, now)；
    5s 内的下一次 generate 直接跳过它，不再调它的 health_check()"""
    provider = FakeProvider(generate_error=ProviderUnavailableError("boom"))
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    before = time.time()
    await gateway.generate("你好", "intent")
    assert gateway._health_cache["cloud-fast"][0] is False
    assert before <= gateway._health_cache["cloud-fast"][1] <= time.time()
    provider.health_check.assert_awaited_once()  # 只有第一次 generate 真的做了健康检查

    await gateway.generate("你好", "intent")

    provider.health_check.assert_awaited_once()  # 没有再调 health_check()
    provider.generate.assert_awaited_once()      # 也没有再调 generate()——被跳过了


# ─── RED 10: deadline 已过期 → 直接兜底，不调 provider ───


async def test_expired_deadline_returns_fallback_without_calling_provider():
    """deadline 已过期 → 返回 FALLBACK，不调 provider.generate，也不做 health_check"""
    provider = FakeProvider()
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    result = await gateway.generate("你好", "intent", deadline=time.time() - 1)

    assert result.text == FALLBACK_RESPONSE["intent"]
    assert result.provider == "fallback"
    assert result.finish_reason == "fallback"
    assert result.model == ""
    provider.health_check.assert_not_awaited()
    provider.generate.assert_not_awaited()


# ─── RED 11: deadline 在未来 → 预算内正常返回 ───


async def test_future_deadline_allows_normal_generate():
    """deadline 是未来时间 → 正常调用 provider 并返回其结果"""
    expected = ChatResult(
        text="ok within budget", model="test-model", provider="test",
        finish_reason="stop", latency_ms=3.0,
    )
    provider = FakeProvider(generate_result=expected)
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    result = await gateway.generate("你好", "intent", deadline=time.time() + 60)

    assert result is expected
    provider.generate.assert_awaited_once()


# ─── RED 12: trace_id 传入 → 计量记录与传入一致 ───


async def test_trace_id_is_propagated_to_metering_record():
    """调用方传入 trace_id → LLMCallRecord.trace_id 与传入值一致"""
    provider = FakeProvider()
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    with patch.object(gateway.metering_store, "record") as record:
        await gateway.generate("你好", "intent", trace_id="trace-abc-123")

    record.assert_called_once()
    metered = record.call_args.args[0]
    assert isinstance(metered, LLMCallRecord)
    assert metered.trace_id == "trace-abc-123"


# ─── RED 13: trace_id 不传 → 仍生成非空 trace_id ───


async def test_trace_id_is_generated_when_not_provided():
    """不传 trace_id → 自动生成非空 trace_id 写入计量记录"""
    provider = FakeProvider()
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    with patch.object(gateway.metering_store, "record") as record:
        await gateway.generate("你好", "intent")

    record.assert_called_once()
    metered = record.call_args.args[0]
    assert isinstance(metered.trace_id, str)
    assert metered.trace_id


# ─── RED 14: ProviderFatalError → 不切备，直接返回兜底 ───


async def test_fatal_error_does_not_failover_and_returns_fallback():
    """ProviderFatalError（401/403）→ 标记 unhealthy，不切备，直接返回 FALLBACK"""
    primary = FakeProvider(generate_error=ProviderFatalError("auth error 401"))
    backup = FakeProvider()
    gateway = make_gateway(
        {
            "intent": [
                cloud_target("primary", model_name="primary-model", priority=1),
                cloud_target("backup", model_name="backup-model", priority=2),
            ]
        },
        {"primary": primary, "backup": backup},
    )

    result = await gateway.generate("我要退保", "intent")

    assert result.text == FALLBACK_RESPONSE["intent"]
    assert result.provider == "fallback"
    assert result.finish_reason == "fallback"
    primary.generate.assert_awaited_once()
    backup.generate.assert_not_awaited()
    assert gateway._health_cache["primary"][0] is False


# ─── RED 15: ProviderRetryableError → 切备 ───


async def test_retryable_error_fails_over_to_backup():
    """ProviderRetryableError（429）→ 标记 unhealthy → 切到备用 provider 并返回其结果"""
    primary = FakeProvider(generate_error=ProviderRetryableError("rate limited 429"))
    backup_result = ChatResult(
        text="ok from backup", model="backup-model", provider="backup",
        finish_reason="stop", latency_ms=2.0,
    )
    backup = FakeProvider(generate_result=backup_result)
    gateway = make_gateway(
        {
            "intent": [
                cloud_target("primary", model_name="primary-model", priority=1),
                cloud_target("backup", model_name="backup-model", priority=2),
            ]
        },
        {"primary": primary, "backup": backup},
    )

    result = await gateway.generate("我要退保", "intent")

    assert result is backup_result
    primary.generate.assert_awaited_once()
    backup.generate.assert_awaited_once_with("我要退保", "backup-model")
    assert gateway._health_cache["primary"][0] is False


# ─── RED 16: 主备切换的中间失败也计量 ───


async def test_failed_candidate_is_metered_before_failover():
    """主 provider 失败 → 失败本身也记一条 LLMCallRecord（status != "success"，
    tokens=0、cost_fen=0），随后成功的调用再记一条 success 记录"""
    primary = FakeProvider(generate_error=ProviderUnavailableError("primary is down"))
    backup = FakeProvider()
    gateway = make_gateway(
        {
            "intent": [
                cloud_target("primary", model_name="primary-model", priority=1),
                cloud_target("backup", model_name="backup-model", priority=2),
            ]
        },
        {"primary": primary, "backup": backup},
    )

    with patch.object(gateway.metering_store, "record") as record:
        result = await gateway.generate("我要退保", "intent")

    assert result.provider == "test"  # backup 的返回值
    assert record.call_count == 2      # 失败一条 + 成功一条

    failure = record.call_args_list[0].args[0]
    assert isinstance(failure, LLMCallRecord)
    assert failure.status == "unavailable"
    assert failure.provider == "primary"
    assert failure.model_name == "primary-model"
    assert failure.task_type == "intent"
    assert failure.prompt_tokens == 0
    assert failure.completion_tokens == 0
    assert failure.cost_fen == 0
    assert failure.retry_count == 0
    assert failure.trace_id

    success = record.call_args_list[1].args[0]
    assert success.status == "success"
    assert success.provider == "test"


# ─── RED 17: 失败 status 按异常类型映射 ───


async def test_failure_status_is_mapped_from_exception_type():
    """异常类型 → status：retryable / fatal / unavailable / malformed"""
    cases = [
        (ProviderRetryableError("429"), "retryable"),
        (ProviderFatalError("401"), "fatal"),
        (ProviderUnavailableError("503"), "unavailable"),
        (TimeoutError("timeout"), "unavailable"),
        (MalformedResponseError("bad json"), "malformed"),
    ]
    for exc, expected_status in cases:
        provider = FakeProvider(generate_error=exc)
        gateway = make_gateway({"intent": [cloud_target("only")]}, {"only": provider})

        with patch.object(gateway.metering_store, "record") as record:
            result = await gateway.generate("你好", "intent")

        assert result.provider == "fallback", (
            f"{type(exc).__name__} 单候选失败应走兜底"
        )
        record.assert_called_once()
        metered = record.call_args.args[0]
        assert metered.status == expected_status, (
            f"{type(exc).__name__} → status 应为 {expected_status}，"
            f"实际 {metered.status!r}"
        )


# ─── RED 18: health_check 失败/抛异常 → 记 unavailable ───


async def test_unhealthy_provider_failure_is_metered():
    """health_check 返回 False → 记一条 status="unavailable"（generate 没被调）"""
    provider = FakeProvider(healthy=False)
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    with patch.object(gateway.metering_store, "record") as record:
        result = await gateway.generate("你好", "intent")

    assert result.provider == "fallback"
    provider.generate.assert_not_awaited()
    record.assert_called_once()
    metered = record.call_args.args[0]
    assert metered.status == "unavailable"
    assert metered.provider == "cloud-fast"
    assert metered.task_type == "intent"


async def test_health_check_exception_failure_is_metered():
    """health_check 抛异常 → 同样记一条 status="unavailable" 的失败记录"""
    provider = FakeProvider(healthy=True)
    provider.health_check = AsyncMock(side_effect=Exception("health endpoint down"))
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})

    with patch.object(gateway.metering_store, "record") as record:
        result = await gateway.generate("你好", "intent")

    assert result.provider == "fallback"
    provider.generate.assert_not_awaited()
    record.assert_called_once()
    assert record.call_args.args[0].status == "unavailable"


# ─── RED 19: 失败记录的 retry_count 随候选序号递增 ───


async def test_failure_records_retry_count_increases_per_candidate():
    """两个候选都失败：第 1 条失败记录 retry_count=0，第 2 条 retry_count=1"""
    primary = FakeProvider(generate_error=ProviderRetryableError("429"))
    backup = FakeProvider(generate_error=TimeoutError("timeout"))
    gateway = make_gateway(
        {
            "intent": [
                cloud_target("primary", model_name="m1", priority=1),
                cloud_target("backup", model_name="m2", priority=2),
            ]
        },
        {"primary": primary, "backup": backup},
    )

    with patch.object(gateway.metering_store, "record") as record:
        result = await gateway.generate("你好", "intent")

    assert result.provider == "fallback"
    assert record.call_count == 2
    assert record.call_args_list[0].args[0].retry_count == 0
    assert record.call_args_list[1].args[0].retry_count == 1


# ─── RED 20: 成功记录的 retry_count = 之前失败的候选数 ───


async def test_success_after_failure_carries_retry_count():
    """主失败备成功 → 成功记录 retry_count=1（之前失败过 1 个候选）"""
    primary = FakeProvider(generate_error=ProviderRetryableError("429"))
    backup = FakeProvider()
    gateway = make_gateway(
        {
            "intent": [
                cloud_target("primary", model_name="primary-model", priority=1),
                cloud_target("backup", model_name="backup-model", priority=2),
            ]
        },
        {"primary": primary, "backup": backup},
    )

    with patch.object(gateway.metering_store, "record") as record:
        await gateway.generate("我要退保", "intent")

    success = record.call_args_list[-1].args[0]
    assert success.status == "success"
    assert success.retry_count == 1
