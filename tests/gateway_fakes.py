"""共享测试替身 —— 供 intent/reason/policy/eval 模块复用（审查 #9）

每个测试文件不再各自定义 FakeProvider / make_gateway / cloud_target / chat /
gw_with / RaisingGateway / read_spans，从这里导入即可。
"""
import json
from unittest.mock import AsyncMock

from llm.gateway import LLMGateway
from llm.masker import PromptMasker
from llm.metering import MeteringStore
from llm.models import ChatResult, ProviderType, RouteTarget
from llm.router import RuleRouter


class FakeProvider:
    """Mock provider：health_check / generate 都是 AsyncMock。"""

    def __init__(self, generate_result=None, generate_error=None):
        self.health_check = AsyncMock(return_value=True)
        self.generate = AsyncMock(
            return_value=generate_result
            or ChatResult(text="ok", model="test-model", provider="test",
                          finish_reason="stop", latency_ms=1.0, usage={})
        )
        if generate_error is not None:
            self.generate = AsyncMock(side_effect=generate_error)


class RaisingGateway:
    """Duck-typed gateway：generate() 一定抛异常，用于测"gateway 自身崩了"的路径。

    ``exc`` 可指定异常类型/值，默认 RuntimeError。
    """

    def __init__(self, exc=None):
        self.exc = exc or RuntimeError("gateway internal error — request died on the wire")

    async def generate(self, prompt, task_type, deadline=None, trace_id=None):
        raise self.exc


def cloud_target(provider_name: str, model_name: str = "test-model",
                 priority: int = 1) -> RouteTarget:
    """云端 RouteTarget 快捷构造。"""
    return RouteTarget(provider_name=provider_name, provider_type=ProviderType.CLOUD,
                       model_name=model_name, priority=priority)


def make_gateway(rules: dict, providers: dict) -> LLMGateway:
    """真 LLMGateway，适合与 FakeProvider 组合、mock 掉 HTTP 的测试。"""
    return LLMGateway(RuleRouter(rules=rules), PromptMasker(), providers,
                      MeteringStore())


def chat(text: str) -> ChatResult:
    """只设文本、其余用测试缺省值的一个 ChatResult。"""
    return ChatResult(text=text, model="test-model", provider="test",
                      finish_reason="stop", latency_ms=1.0)


def gw_with(text: str, task_type: str = "intent") -> LLMGateway:
    """单候选真 Gateway，provider 永远健康并返回给定文本。

    ``task_type`` 决定路由键：intent 节点用 "intent"，reason 节点用
    "slot_fill"。
    """
    return make_gateway(
        {task_type: [cloud_target("cloud-fast")]},
        {"cloud-fast": FakeProvider(generate_result=chat(text))},
    )


def read_spans(path) -> list[dict]:
    """读 JSONL span 文件，每行一个 dict。"""
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").strip().splitlines() if line]