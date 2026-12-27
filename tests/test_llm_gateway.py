"""Task 2: Provider Adapter — TDD tests"""
import pytest
import httpx
from unittest.mock import AsyncMock, patch
from llm.models import ChatResult
from llm.provider import LLMProvider, OpenAIProvider


# ─── RED 1: LLMProvider 是抽象类 ───

def test_llm_provider_is_abstract():
    """不能直接实例化 LLMProvider"""
    with pytest.raises(TypeError):
        LLMProvider()  # 抽象类，直接实例化应报错


# ─── RED 2: OpenAIProvider 实现了接口 ───

def test_openai_provider_is_llm_provider():
    """OpenAIProvider 应该是 LLMProvider 的子类"""
    p = OpenAIProvider(api_key="sk-test", base_url="https://api.openai.com/v1")
    assert isinstance(p, LLMProvider)


# ─── RED 3: generate() 返回 ChatResult ───

@pytest.mark.asyncio
async def test_openai_generate_returns_chatresult():
    """generate() 应返回 ChatResult 对象"""
    p = OpenAIProvider(api_key="sk-test", base_url="https://api.openai.com/v1")

    mock_response = {
        "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
        "model": "gpt-4o",
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    }

    with patch.object(p._client, 'post', AsyncMock(return_value=httpx.Response(
        status_code=200, json=mock_response
    ))):
        result = await p.generate(prompt="hi", model="gpt-4o")

    assert isinstance(result, ChatResult)
    assert result.text == "hello"
    assert result.model == "gpt-4o"
    assert result.usage["prompt_tokens"] == 10
    assert result.usage["completion_tokens"] == 5
    assert result.finish_reason == "stop"
    assert result.latency_ms > 0


# ─── RED 4: health_check() 正常工作 ───

@pytest.mark.asyncio
async def test_openai_health_check_returns_true():
    """health_check() 在 API 正常时应返回 True"""
    p = OpenAIProvider(api_key="sk-test", base_url="https://api.openai.com/v1")

    with patch.object(p._client, 'get', AsyncMock(return_value=httpx.Response(
        status_code=200
    ))):
        result = await p.health_check()

    assert result is True


# ─── RED 5: health_check() 故障时返回 False ───

@pytest.mark.asyncio
async def test_openai_health_check_returns_false_when_down():
    """health_check() 在 API 不可用时应返回 False"""
    p = OpenAIProvider(api_key="sk-test", base_url="https://api.openai.com/v1")

    with patch.object(p._client, 'get', AsyncMock(return_value=httpx.Response(
        status_code=500
    ))):
        result = await p.health_check()

    assert result is False


# ═══════════════════════════════════════════════════
# Task 4: PromptMasker 脱敏层 — TDD tests
# ═══════════════════════════════════════════════════

from llm.masker import PromptMasker
from llm.models import SensitivityLevel


# ─── RED 1: NONE 级别原样返回 ───

def test_masker_none_returns_unchanged():
    """NONE 级别不对文本做任何修改"""
    masker = PromptMasker()
    text = "张三的身份证号是110101199001011234，手机号是13800138000"
    result = masker.apply(text, SensitivityLevel.NONE)
    assert result == text


# ─── RED 2: MASKED 级别掩码 18 位身份证号 ───

def test_masker_masked_masks_18_digit_id():
    """MASKED 级别将 18 位身份证号中间部分替换为星号"""
    masker = PromptMasker()
    text = "身份证号：110101199001011234"
    result = masker.apply(text, SensitivityLevel.MASKED)
    assert "110101199001011234" not in result
    assert "1101****1234" in result


# ─── RED 3: MASKED 级别掩码 11 位手机号 ───

def test_masker_masked_masks_phone():
    """MASKED 级别将 11 位手机号中间 4 位替换为星号"""
    masker = PromptMasker()
    text = "联系电话：13800138000"
    result = masker.apply(text, SensitivityLevel.MASKED)
    assert "13800138000" not in result
    assert "138****8000" in result


# ─── RED 4: SENSITIVE 级别替换单个金额 ───

def test_masker_sensitive_replaces_single_amount():
    """SENSITIVE 级别将 '12350 元' 中的金额替换为 [amount_1]"""
    masker = PromptMasker()
    text = "转账金额 12350 元已到账"
    result = masker.apply(text, SensitivityLevel.SENSITIVE)
    assert "12350" not in result
    assert "[amount_1] 元" in result


# ─── RED 5: SENSITIVE 级别替换多个金额、序号递增 ───

def test_masker_sensitive_replaces_multiple_amounts():
    """SENSITIVE 级别对多个金额依次替换，序号递增"""
    masker = PromptMasker()
    text = "账户余额 1000 元，消费 250.5 元，剩余 749.5 元"
    result = masker.apply(text, SensitivityLevel.SENSITIVE)
    assert "[amount_1] 元" in result
    assert "[amount_2] 元" in result
    assert "[amount_3] 元" in result
    assert "1000" not in result
    assert "250.5" not in result
    assert "749.5" not in result


# ─── RED 6: 空字符串不报错 ───

def test_masker_empty_string_does_not_error():
    """空字符串输入不应抛出异常"""
    masker = PromptMasker()
    result = masker.apply("", SensitivityLevel.MASKED)
    assert result == ""
    result = masker.apply("", SensitivityLevel.SENSITIVE)
    assert result == ""


# ─── RED 7: 无敏感内容的文本原样返回 ───

def test_masker_no_sensitive_content_returns_unchanged():
    """不含任何敏感信息的文本应原样返回"""
    masker = PromptMasker()
    text = "这是一段普通的文本，没有证件号也没有手机号。"
    result_masked = masker.apply(text, SensitivityLevel.MASKED)
    assert result_masked == text
    result_sensitive = masker.apply(text, SensitivityLevel.SENSITIVE)
    assert result_sensitive == text


# ═══════════════════════════════════════════════════
# Task 7: Metering 计量层 — TDD tests
# ═══════════════════════════════════════════════════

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


# ═══════════════════════════════════════════════════
# Task 6: Config Loader — TDD tests
# ═══════════════════════════════════════════════════

import json
from llm.config import load_providers, load_routing_rules, get_sensitive_tasks, SENSITIVITY_MAP
from llm.models import SensitivityLevel, RouteTarget, ProviderType


# ─── RED 1: load_providers() 解析 settings.providers JSON ───

def test_load_providers_parses_json():
    """load_providers() 从 settings.providers 解析 JSON，返回 dict"""
    from pydantic_settings import BaseSettings

    class TestSettings(BaseSettings):
        providers: str = "[]"
        routing: str = "{}"
        sensitive_tasks: str = "[]"

    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        providers=json.dumps({"openai-gpt4o": {"type": "cloud", "model": "gpt-4o"}})
    )
    try:
        result = load_providers()
        assert isinstance(result, dict)
        assert "openai-gpt4o" in result
        assert result["openai-gpt4o"]["type"] == "cloud"
        assert result["openai-gpt4o"]["model"] == "gpt-4o"
    finally:
        config_mod.settings = original


# ─── RED 2: load_routing_rules() 解析并按 priority ASC 排序 ───

def test_load_routing_rules_parses_and_sorts_by_priority():
    """load_routing_rules() 解析 settings.routing JSON，返回按 priority ASC 排序的 RouteTarget 列表"""
    from pydantic_settings import BaseSettings

    class TestSettings(BaseSettings):
        providers: str = "[]"
        routing: str = "{}"
        sensitive_tasks: str = "[]"

    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        routing=json.dumps({
            "notice_generation": [
                {"provider_name": "local-llama", "provider_type": "local", "model_name": "llama3", "priority": 2},
                {"provider_name": "openai-gpt4o", "provider_type": "cloud", "model_name": "gpt-4o", "priority": 1},
            ]
        })
    )
    try:
        result = load_routing_rules()
        assert "notice_generation" in result
        routes = result["notice_generation"]
        assert len(routes) == 2
        assert all(isinstance(r, RouteTarget) for r in routes)
        # 按 priority ASC 排序，priority=1 在前
        assert routes[0].priority == 1
        assert routes[1].priority == 2
        assert routes[0].provider_name == "openai-gpt4o"
        assert routes[1].provider_name == "local-llama"
    finally:
        config_mod.settings = original


# ─── RED 3: get_sensitive_tasks() 解析 settings.sensitive_tasks JSON ───

def test_get_sensitive_tasks_parses_json():
    """get_sensitive_tasks() 解析 settings.sensitive_tasks JSON，返回 task_type 列表"""
    from pydantic_settings import BaseSettings

    class TestSettings(BaseSettings):
        providers: str = "[]"
        routing: str = "{}"
        sensitive_tasks: str = "[]"

    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        sensitive_tasks=json.dumps(["notice_generation", "compliance_judge"])
    )
    try:
        result = get_sensitive_tasks()
        assert isinstance(result, list)
        assert "notice_generation" in result
        assert "compliance_judge" in result
        assert len(result) == 2
    finally:
        config_mod.settings = original


# ─── RED 4: SENSITIVITY_MAP 含正确的映射 ───

def test_sensitivity_map_has_correct_mappings():
    """SENSITIVITY_MAP 应为 task_type → SensitivityLevel 的映射"""
    assert isinstance(SENSITIVITY_MAP, dict)
    assert SENSITIVITY_MAP["notice_generation"] == SensitivityLevel.SENSITIVE
    assert SENSITIVITY_MAP["compliance_judge"] == SensitivityLevel.SENSITIVE
    assert SENSITIVITY_MAP["slot_fill"] == SensitivityLevel.MASKED


# ─── RED 5: 空 JSON 不报错 ───

def test_empty_json_does_not_error():
    """空 JSON '[]' 或 '{}' 不报错，返回空"""
    from pydantic_settings import BaseSettings

    class TestSettings(BaseSettings):
        providers: str = "[]"
        routing: str = "{}"
        sensitive_tasks: str = "[]"

    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        providers="[]",
        routing="{}",
        sensitive_tasks="[]",
    )
    try:
        assert load_providers() == {}
        assert load_routing_rules() == {}
        assert get_sensitive_tasks() == []
    finally:
        config_mod.settings = original


# ═══════════════════════════════════════════════════
# Task 3: AnthropicProvider — TDD tests
# ═══════════════════════════════════════════════════


# ─── RED 1: AnthropicProvider 是 LLMProvider 的子类 ───

def test_anthropic_provider_is_llm_provider():
    """AnthropicProvider 应该是 LLMProvider 的子类"""
    from llm.provider import AnthropicProvider
    p = AnthropicProvider(api_key="sk-test", base_url="https://api.anthropic.com/v1")
    assert isinstance(p, LLMProvider)


# ─── RED 2: generate() 返回 ChatResult（Anthropic 响应格式不同）───

@pytest.mark.asyncio
async def test_anthropic_generate_returns_chatresult():
    """generate() 应返回 ChatResult 对象——注意 Anthropic API 响应格式不同"""
    from llm.provider import AnthropicProvider
    p = AnthropicProvider(api_key="sk-test", base_url="https://api.anthropic.com/v1")

    # Anthropic Messages API 响应格式和 OpenAI 不同！
    mock_response = {
        "id": "msg_xxx",
        "content": [{"type": "text", "text": "hello from claude"}],
        "model": "claude-haiku-5-5",
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 10, "output_tokens": 5}
    }

    with patch.object(p._client, "post", AsyncMock(return_value=httpx.Response(
        status_code=200, json=mock_response
    ))):
        result = await p.generate(prompt="hi", model="claude-haiku-5-5")

    assert result.text == "hello from claude"
    assert result.model == "claude-haiku-5-5"
    assert result.finish_reason == "end_turn"
    assert result.latency_ms > 0


# ─── RED 3: health_check() 返回 True ───

@pytest.mark.asyncio
async def test_anthropic_health_check_returns_true():
    """health_check() 应返回 True"""
    from llm.provider import AnthropicProvider
    p = AnthropicProvider(api_key="sk-test", base_url="https://api.anthropic.com/v1")
    with patch.object(p._client, "get", AsyncMock(return_value=httpx.Response(status_code=200))):
        assert await p.health_check() is True


# ─── RED 4: health_check() 返回 False ───

@pytest.mark.asyncio
async def test_anthropic_health_check_returns_false():
    """health_check() 应返回 False"""
    from llm.provider import AnthropicProvider
    p = AnthropicProvider(api_key="sk-test", base_url="https://api.anthropic.com/v1")
    with patch.object(p._client, "get", AsyncMock(return_value=httpx.Response(status_code=500))):
        assert await p.health_check() is False
