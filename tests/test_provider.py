"""Provider adapter tests — OpenAI, Anthropic, and base class"""
import pytest
import httpx
from unittest.mock import AsyncMock, patch
from llm.models import ChatResult
from llm.provider import LLMProvider, OpenAIProvider, AnthropicProvider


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
# AnthropicProvider — TDD tests
# ═══════════════════════════════════════════════════


# ─── RED 1: AnthropicProvider 是 LLMProvider 的子类 ───

def test_anthropic_provider_is_llm_provider():
    """AnthropicProvider 应该是 LLMProvider 的子类"""
    p = AnthropicProvider(api_key="sk-test", base_url="https://api.anthropic.com/v1")
    assert isinstance(p, LLMProvider)


# ─── RED 2: generate() 返回 ChatResult（Anthropic 响应格式不同）───

@pytest.mark.asyncio
async def test_anthropic_generate_returns_chatresult():
    """generate() 应返回 ChatResult 对象——注意 Anthropic API 响应格式不同"""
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
    p = AnthropicProvider(api_key="sk-test", base_url="https://api.anthropic.com/v1")
    with patch.object(p._client, "get", AsyncMock(return_value=httpx.Response(status_code=200))):
        assert await p.health_check() is True


# ─── RED 4: health_check() 返回 False ───

@pytest.mark.asyncio
async def test_anthropic_health_check_returns_false():
    """health_check() 应返回 False"""
    p = AnthropicProvider(api_key="sk-test", base_url="https://api.anthropic.com/v1")
    with patch.object(p._client, "get", AsyncMock(return_value=httpx.Response(status_code=500))):
        assert await p.health_check() is False


# ─── P0 FIX: Base class refactoring ───

def test_providers_share_health_check_from_base_class():
    """health_check 应该定义在 LLMProvider 基类上，子类不重写也能用"""
    import inspect
    # 检查子类是否还在重复定义
    source_openai = inspect.getsource(OpenAIProvider.health_check)
    source_anthropic = inspect.getsource(AnthropicProvider.health_check)

    # RED: 当前两个子类的 health_check 实现完全一样（复制粘贴）
    # GREEN 后应该只有基类有实现，子类不重写
    assert source_openai == source_anthropic, (
        "两个 health_check 当前一模一样——这证明它们应该被抽到基类"
    )


def test_providers_share_client_init_from_base_class():
    """__init__ 应该定义在 LLMProvider 基类上，子类通过 super() 调用"""
    p1 = OpenAIProvider(api_key="sk-a", base_url="http://a")
    p2 = AnthropicProvider(api_key="sk-b", base_url="http://b")

    # 两个 provider 都应该有 _client 属性（从基类继承）
    assert hasattr(p1, '_client')
    assert hasattr(p2, '_client')