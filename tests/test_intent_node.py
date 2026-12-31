"""① 意图识别节点 — Task 2 TDD

规格（plan 2026-12-31-phase2 Task 2 / 架构文档 §2-功能1）：
- Gateway generate(task_type="intent", deadline=now+0.8s) → JSON {intent, confidence, missing_slots}
- confidence ≥ 0.7 → 直接采用；< 0.7 且 followup_count==0 → 追问一次（固定话术）；
  < 0.7 且 followup_count ≥ 1 → 选项菜单（3 个选项，同轮不连问两次）
- Gateway 抛任何异常 / 输出非 JSON → keyword_fallback 兜底（degraded=True 只进 span attrs）
- confidence 缺失/非法（>1 / 非数字）→ 按 0 处理 → 走追问路径
- span：JSONL 里出现 name="intent" 的 span，attrs 含 intent/confidence/degraded

Mock 方式参照 tests/test_gateway.py：真 LLMGateway + FakeProvider（AsyncMock）；
"gateway 对象自身抛异常"用 duck-typed RaisingGateway 模拟契约外故障。
"""
import json
import time
from unittest.mock import AsyncMock

import pytest

from llm.gateway import LLMGateway
from llm.masker import PromptMasker
from llm.metering import MeteringStore
from llm.models import ChatResult, ProviderType, RouteTarget
from llm.provider import ProviderUnavailableError
from llm.router import RuleRouter
from graph.builder import build_graph
from graph.nodes.intent import (
    CONFIDENCE_THRESHOLD,
    FOLLOWUP_QUESTION,
    INTENT_DEADLINE_SECONDS,
    keyword_fallback,
    make_intent_node,
)
from graph.nodes.prompts.intent import INTENT_CLASSES, build_intent_prompt
from middleware.collector import JsonlCollector

# ─── helpers（模式照抄 tests/test_gateway.py）───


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


def cloud_target(provider_name, model_name="test-model", priority=1):
    return RouteTarget(provider_name=provider_name, provider_type=ProviderType.CLOUD,
                       model_name=model_name, priority=priority)


def make_gateway(rules, providers) -> LLMGateway:
    router = RuleRouter(rules=rules)
    return LLMGateway(router, PromptMasker(), providers, MeteringStore())


def chat(text: str) -> ChatResult:
    return ChatResult(text=text, model="test-model", provider="test",
                      finish_reason="stop", latency_ms=1.0)


def gw_with(text: str) -> LLMGateway:
    """单候选真 Gateway，provider 永远健康并返回给定文本。"""
    return make_gateway(
        {"intent": [cloud_target("cloud-fast")]},
        {"cloud-fast": FakeProvider(generate_result=chat(text))},
    )


BASE_STATE = {
    "session_id": "sess-1",
    "user_id": "user_001",
    "user_input": "我要退保",
    "followup_count": 0,
}


class RaisingGateway:
    """契约外故障：generate 直接抛（真 LLMGateway 不会，防御未来改动/坏 mock）。"""

    async def generate(self, prompt, task_type, deadline=None, trace_id=None):
        raise ProviderUnavailableError("gateway object itself broken")


class RecordingGateway:
    """记录 generate 收到的参数，返回合法 JSON。"""

    def __init__(self, text='{"intent": "闲聊", "confidence": 0.9}'):
        self.text = text
        self.calls: list[dict] = []

    async def generate(self, prompt, task_type, deadline=None, trace_id=None):
        self.calls.append({"prompt": prompt, "task_type": task_type,
                           "deadline": deadline, "trace_id": trace_id})
        return chat(self.text)


def read_spans(path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").strip().splitlines() if line]


# ─── prompt：六段式雏形 ───


def test_build_intent_prompt_contains_classes_examples_and_user_input():
    """prompt 覆盖 13 类、few-shot、JSON 输出格式，并嵌入用户消息。"""
    prompt = build_intent_prompt("太贵了不交了")
    for cls in INTENT_CLASSES:
        assert cls in prompt, f"prompt 应包含意图类别 {cls}"
    assert "太贵了不交了" in prompt
    assert "JSON" in prompt
    assert len(INTENT_CLASSES) == 13


# ─── 关键词兜底（纯函数）───


def test_keyword_fallback_hits_surrender_keywords():
    """退保关键词（含非标准表达）→ (退保, 0.6)。"""
    for text in ("我要退保", "不想要了，退钱", "太贵了交不起了", "不想续了"):
        assert keyword_fallback(text) == ("退保", 0.6), text


def test_keyword_fallback_misses_to_chitchat():
    """未命中关键词 → (闲聊, 0.4)。"""
    assert keyword_fallback("今天天气不错") == ("闲聊", 0.4)


# ─── 置信度决策 ───


@pytest.mark.asyncio
async def test_high_confidence_adopted_directly_and_resets_followup():
    """confidence ≥ 0.7 → 直接采用，不追问不发消息；followup_count 清零。"""
    node = make_intent_node(
        gw_with('{"intent": "退保", "confidence": 0.92, "missing_slots": ["policy_no"]}'))
    update = await node({**BASE_STATE, "followup_count": 1})

    assert update["intent"] == "退保"
    assert update["confidence"] == 0.92
    assert update["missing_slots"] == ["policy_no"]
    assert update["followup_count"] == 0
    assert "messages" not in update


@pytest.mark.asyncio
async def test_low_confidence_first_time_asks_single_followup():
    """confidence < 0.7 且 followup_count==0 → 固定话术追问一次，followup_count=1。"""
    node = make_intent_node(gw_with('{"intent": "退保", "confidence": 0.4}'))
    update = await node(dict(BASE_STATE))

    assert update["followup_count"] == 1
    assert update["intent"] is None          # 意图未定，本轮结束等用户答复
    assert update["confidence"] == 0.4
    assert update["messages"] == [
        {"role": "assistant", "content": FOLLOWUP_QUESTION}
    ]
    assert FOLLOWUP_QUESTION == "您是想办理退保吗？还是有其他问题？"


@pytest.mark.asyncio
async def test_low_confidence_second_time_offers_menu_not_second_followup():
    """confidence < 0.7 且 followup_count ≥ 1 → 选项菜单（3 个选项），不再追问。"""
    node = make_intent_node(gw_with('{"intent": "退保", "confidence": 0.35}'))
    update = await node({**BASE_STATE, "followup_count": 1})

    assert update["followup_count"] == 1     # 追问计数封顶 ≤ 1
    assert update["intent"] is None
    (message,) = update["messages"]
    for option in ("办理退保", "查询保单", "转人工"):
        assert option in message["content"], f"菜单应含选项 {option}"
    assert FOLLOWUP_QUESTION not in message["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    [
        '{"intent": "退保"}',                          # confidence 缺失
        '{"intent": "退保", "confidence": "高"}',      # 非数字
        '{"intent": "退保", "confidence": 1.5}',       # > 1
    ],
    ids=["missing", "non-numeric", "out-of-range"],
)
async def test_invalid_confidence_treated_as_zero_followup_path(raw):
    """Review Focus 2：confidence 缺失/非法 → 按 0 → 走追问路径。"""
    node = make_intent_node(gw_with(raw))
    update = await node(dict(BASE_STATE))

    assert update["confidence"] == 0.0
    assert update["followup_count"] == 1
    assert update["messages"]


# ─── 兜底路径（Review Focus 1）───


@pytest.mark.asyncio
async def test_non_json_output_degrades_to_keyword_fallback():
    """模型输出非 JSON → 关键词兜底不崩，采用 keyword 结果。"""
    node = make_intent_node(gw_with("我觉得这个用户可能想退保吧，不太确定"))
    update = await node(dict(BASE_STATE))

    assert update["intent"] == "退保"       # user_input="我要退保" 命中关键词
    assert update["confidence"] == 0.6
    assert update["missing_slots"] == []
    assert update["followup_count"] == 0


@pytest.mark.asyncio
async def test_provider_failure_degrades_to_keyword_fallback():
    """provider 抛 ProviderUnavailableError → 真 Gateway 返回兜底文本（非 JSON）
    → 节点走 keyword_fallback（这是生产路径：gateway 从不向上抛 provider 异常）。"""
    provider = FakeProvider(generate_error=ProviderUnavailableError("cloud down"))
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})
    node = make_intent_node(gateway)

    update = await node(dict(BASE_STATE))

    assert update["intent"] == "退保"
    assert update["confidence"] == 0.6
    assert "messages" not in update         # 降级直接采用，不追问


@pytest.mark.asyncio
async def test_raising_gateway_degrades_to_keyword_fallback():
    """gateway 对象自身抛异常（契约外）→ 节点不崩，关键词兜底。"""
    node = make_intent_node(RaisingGateway())
    update = await node(dict(BASE_STATE))

    assert update["intent"] == "退保"
    assert update["confidence"] == 0.6


@pytest.mark.asyncio
async def test_unknown_intent_class_degrades_to_keyword_fallback():
    """模型自造类别（不在 13 类内）→ 视为畸形输出 → 关键词兜底。"""
    node = make_intent_node(gw_with('{"intent": "退钱咯", "confidence": 0.9}'))
    update = await node(dict(BASE_STATE))

    assert update["intent"] == "退保"
    assert update["confidence"] == 0.6      # 0.6 证明走的是兜底而非采用模型输出


@pytest.mark.asyncio
async def test_fenced_json_is_parsed():
    """模型把 JSON 包在 ```json 围栏里 → 仍按 JSON 解析（真实模型常见行为）。"""
    node = make_intent_node(
        gw_with('```json\n{"intent": "退保", "confidence": 0.88}\n```'))
    update = await node(dict(BASE_STATE))

    assert update["intent"] == "退保"
    assert update["confidence"] == 0.88


# ─── Gateway 调用契约 ───


@pytest.mark.asyncio
async def test_node_calls_gateway_with_intent_task_type_and_800ms_deadline():
    """节点调用契约：task_type="intent"、deadline≈now+0.8s、trace_id 非空、
    prompt 含用户消息。"""
    gateway = RecordingGateway()
    node = make_intent_node(gateway)

    await node(dict(BASE_STATE))

    assert len(gateway.calls) == 1
    call = gateway.calls[0]
    assert call["task_type"] == "intent"
    assert call["deadline"] is not None
    remaining = call["deadline"] - time.time()
    assert INTENT_DEADLINE_SECONDS - 0.1 <= remaining <= INTENT_DEADLINE_SECONDS, (
        f"deadline 应约 {INTENT_DEADLINE_SECONDS}s，实际剩余 {remaining:.3f}s"
    )
    assert call["trace_id"]
    assert "我要退保" in call["prompt"]


@pytest.mark.asyncio
async def test_threshold_is_0_7():
    """置信度阈值钉在 0.7（架构文档 §2-功能1）。"""
    assert CONFIDENCE_THRESHOLD == 0.7


# ─── span 埋点（全局约束 4）───


@pytest.mark.asyncio
async def test_intent_span_written_with_attrs(tmp_path):
    """正常路径：JSONL 出现 name="intent" 的 span，attrs 含
    intent / confidence / degraded=False。"""
    path = tmp_path / "spans.jsonl"
    node = make_intent_node(
        gw_with('{"intent": "退保", "confidence": 0.92}'),
        collector=JsonlCollector(path),
    )

    update = await node(dict(BASE_STATE))

    lines = read_spans(path)
    assert len(lines) == 1
    assert lines[0]["name"] == "turn"
    (span,) = lines[0]["children"]
    assert span["name"] == "intent"
    assert span["attrs"]["intent"] == "退保"
    assert span["attrs"]["confidence"] == 0.92
    assert span["attrs"]["degraded"] is False
    # 值回读：update 与 span attrs 一致
    assert update["intent"] == "退保"


@pytest.mark.asyncio
async def test_degraded_intent_span_records_degraded_true(tmp_path):
    """降级路径：span attrs degraded=True，intent/confidence 记兜底结果。"""
    path = tmp_path / "spans.jsonl"
    provider = FakeProvider(generate_error=ProviderUnavailableError("cloud down"))
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]}, {"cloud-fast": provider})
    node = make_intent_node(gateway, collector=JsonlCollector(path))

    await node(dict(BASE_STATE))

    (span,) = read_spans(path)[0]["children"]
    assert span["name"] == "intent"
    assert span["attrs"]["degraded"] is True
    assert span["attrs"]["intent"] == "退保"
    assert span["attrs"]["confidence"] == 0.6


@pytest.mark.asyncio
async def test_no_collector_means_no_file(tmp_path):
    """collector=None → 不落盘，行为不受观测影响。"""
    node = make_intent_node(gw_with('{"intent": "闲聊", "confidence": 0.9}'))
    update = await node(dict(BASE_STATE))
    assert update["intent"] == "闲聊"
    assert not (tmp_path / "spans.jsonl").exists()


# ─── 接进 build_graph（端到端，mock Gateway）───


@pytest.mark.asyncio
async def test_build_graph_with_real_gateway_routes_surrender_flow():
    """真 intent 节点挂进 build_graph：高置信度退保 → 进核验占位 → done。"""
    gateway = gw_with('{"intent": "退保", "confidence": 0.95}')
    app = build_graph(gateway=gateway).compile()

    names: list[str] = []
    async for chunk in app.astream(dict(BASE_STATE), stream_mode="updates"):
        names.extend(chunk.keys())

    assert names == ["intent", "policy_check", "done"]


@pytest.mark.asyncio
async def test_build_graph_with_gateway_followup_ends_turn():
    """低置信度追问 → intent 未定 → 本轮到 done 结束（等用户答复）。"""
    gateway = gw_with('{"intent": "退保", "confidence": 0.4}')
    app = build_graph(gateway=gateway).compile()

    final_state = await app.ainvoke(dict(BASE_STATE))

    assert final_state["followup_count"] == 1
    assert final_state["intent"] is None
    assert final_state["messages"] == [
        {"role": "assistant", "content": FOLLOWUP_QUESTION}
    ]


@pytest.mark.asyncio
async def test_build_graph_without_gateway_keeps_placeholder():
    """gateway 未注入 → intent 仍是占位（Task 1 骨架行为不变）。"""
    app = build_graph().compile()
    names: list[str] = []
    async for chunk in app.astream(dict(BASE_STATE), stream_mode="updates"):
        names.extend(chunk.keys())
    assert names == ["intent", "done"]
