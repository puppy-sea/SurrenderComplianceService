"""③ 退保原因采集节点 — Task 4 TDD

规格（plan 2026-12-31-phase2 Task 4 / 架构文档 §2-功能3）：
- Gateway task_type="slot_fill"，deadline 1s，输出 JSON {reason, confidence}
- 5 类原因：太贵 / 不需要 / 换产品 / 服务不满 / 其他
- 消息里能抽出 → 直接用 cancel_reason
- 抽不出（模型给"其他"/输出非 JSON/Gateway 异常）→ 问一句固定话术，
  只问一次（问过没有再问——问题文本留在 messages 里作为"已问过"的依据，
  不新增状态字段）
- 问过一次仍抽不到 → cancel_reason="其他"，不追问第二次（退保是法定权利）
- span：name="slot_fill"，attrs 含 reason / confidence / degraded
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
from graph.nodes.reason_collect import (
    REASON_QUESTION,
    REASON_DEADLINE_SECONDS,
    make_reason_collect_node,
)
from graph.nodes.prompts.reason import REASON_CLASSES, build_reason_prompt
from middleware.collector import JsonlCollector

REASON_QUESTION_EXPECTED = "方便说一下为什么想退吗？"


# ─── helpers（模式照抄 tests/test_gateway.py）───


class FakeProvider:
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


def chat(text: str) -> ChatResult:
    return ChatResult(text=text, model="test-model", provider="test",
                      finish_reason="stop", latency_ms=1.0)


def make_gateway(rules, providers) -> LLMGateway:
    return LLMGateway(RuleRouter(rules=rules), PromptMasker(), providers,
                      MeteringStore())


def gw_with(text: str) -> LLMGateway:
    return make_gateway(
        {"slot_fill": [cloud_target("cloud-fast")]},
        {"cloud-fast": FakeProvider(generate_result=chat(text))},
    )


class RaisingGateway:
    async def generate(self, prompt, task_type, deadline=None, trace_id=None):
        raise ProviderUnavailableError("gateway broken")


class RecordingGateway:
    def __init__(self, text='{"reason": "太贵", "confidence": 0.9}'):
        self.text = text
        self.calls: list[dict] = []

    async def generate(self, prompt, task_type, deadline=None, trace_id=None):
        self.calls.append({"prompt": prompt, "task_type": task_type,
                           "deadline": deadline, "trace_id": trace_id})
        return chat(self.text)


BASE_STATE = {
    "session_id": "sess-1",
    "user_id": "user_001",
    "user_input": "太贵了，交不起了",
    "intent": "退保",
    "policy_no": "POL202401001234",
    "policy_verified": True,
    "messages": [],
}


def asked_state(**extra):
    """上一轮已问过原因问题的会话状态。"""
    return {**BASE_STATE,
            "messages": [{"role": "assistant", "content": REASON_QUESTION,
                         "kind": "reason_question"}],
            **extra}


def read_spans(path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").strip().splitlines() if line]


# ─── prompt ───


def test_reason_classes_are_exactly_five():
    assert REASON_CLASSES == ("太贵", "不需要", "换产品", "服务不满", "其他")


def test_build_reason_prompt_contains_classes_and_user_input():
    prompt = build_reason_prompt("太贵了，交不起了")
    for cls in REASON_CLASSES:
        assert cls in prompt
    assert "太贵了，交不起了" in prompt
    assert "JSON" in prompt


# ─── 抽取成功 ───


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["太贵", "不需要", "换产品", "服务不满"])
async def test_extracted_reason_used_directly(reason):
    """4 类具体原因抽到 → 直接作为 cancel_reason，不追问不发消息。"""
    node = make_reason_collect_node(
        gw_with(json.dumps({"reason": reason, "confidence": 0.9},
                           ensure_ascii=False)))
    update = await node(dict(BASE_STATE))
    assert update == {"cancel_reason": reason}


@pytest.mark.asyncio
async def test_fenced_json_is_parsed():
    node = make_reason_collect_node(
        gw_with('```json\n{"reason": "服务不满", "confidence": 0.85}\n```'))
    update = await node(dict(BASE_STATE))
    assert update == {"cancel_reason": "服务不满"}


@pytest.mark.asyncio
async def test_unknown_reason_class_treated_as_not_extracted():
    """模型自造类别 → 抽取失败路径（首次 → 问一句）。"""
    node = make_reason_collect_node(gw_with('{"reason": "不想交", "confidence": 0.9}'))
    update = await node(dict(BASE_STATE))
    assert "cancel_reason" not in update
    assert update["messages"] == [
        {"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]


# ─── 抽不出：只问一次 ───


@pytest.mark.asyncio
async def test_first_not_extracted_asks_once_with_fixed_text():
    """模型给"其他"（没抽出具体原因）且未问过 → 固定话术问一句。"""
    node = make_reason_collect_node(gw_with('{"reason": "其他", "confidence": 0.5}'))
    update = await node(dict(BASE_STATE))

    assert REASON_QUESTION == REASON_QUESTION_EXPECTED
    assert "cancel_reason" not in update
    assert update["messages"] == [
        {"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]


@pytest.mark.asyncio
async def test_asked_once_still_not_extracted_records_other_and_releases():
    """Review Focus 4：问过一次仍抽不到 → cancel_reason="其他"，
    不追问第二次（法定权利）。"""
    node = make_reason_collect_node(gw_with('{"reason": "其他", "confidence": 0.4}'))
    update = await node(asked_state())

    assert update == {"cancel_reason": "其他"}
    assert "messages" not in update   # 不再发问题


@pytest.mark.asyncio
async def test_non_json_output_follows_ask_once_then_other():
    """非 JSON 输出：首次 → 问；问过 → 记"其他"放行。"""
    node = make_reason_collect_node(gw_with("我觉得用户就是不想交了吧"))

    first = await node(dict(BASE_STATE))
    assert first["messages"] == [{"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]

    second = await node(asked_state())
    assert second == {"cancel_reason": "其他"}


@pytest.mark.asyncio
async def test_gateway_exception_follows_ask_once_then_other():
    """Gateway 异常 → 同样"抽不到"路径：首次问，问过记"其他"，节点不崩。"""
    node = make_reason_collect_node(RaisingGateway())

    first = await node(dict(BASE_STATE))
    assert first["messages"] == [{"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]

    second = await node(asked_state())
    assert second == {"cancel_reason": "其他"}


@pytest.mark.asyncio
async def test_intent_followup_in_messages_does_not_count_as_reason_asked():
    """意图节点的追问话术 ≠ 原因追问：messages 里只有意图追问时，
    原因采集仍可问自己的第一次。"""
    state = {**BASE_STATE, "messages": [
        {"role": "assistant", "content": "您是想办理退保吗？还是有其他问题？"}]}
    node = make_reason_collect_node(gw_with('{"reason": "其他", "confidence": 0.4}'))
    update = await node(state)
    assert "cancel_reason" not in update
    assert update["messages"] == [{"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]


# ─── Gateway 调用契约 ───


@pytest.mark.asyncio
async def test_node_calls_gateway_with_slot_fill_task_and_1s_deadline():
    """契约：task_type="slot_fill"、deadline≈now+1s、trace_id 非空、
    prompt 含用户消息。"""
    gateway = RecordingGateway()
    node = make_reason_collect_node(gateway)

    await node(dict(BASE_STATE))

    (call,) = gateway.calls
    assert call["task_type"] == "slot_fill"
    remaining = call["deadline"] - time.time()
    assert REASON_DEADLINE_SECONDS - 0.15 <= remaining <= REASON_DEADLINE_SECONDS, (
        f"deadline 应约 {REASON_DEADLINE_SECONDS}s，实际剩余 {remaining:.3f}s"
    )
    assert call["trace_id"]
    assert "太贵了" in call["prompt"]


# ─── span 埋点 ───


@pytest.mark.asyncio
async def test_slot_fill_span_written_with_attrs(tmp_path):
    """正常路径：JSONL 出现 name="slot_fill" 的 span，attrs 含
    reason / confidence / degraded=False。"""
    path = tmp_path / "spans.jsonl"
    node = make_reason_collect_node(
        gw_with('{"reason": "太贵", "confidence": 0.9}'),
        collector=JsonlCollector(path))

    update = await node(dict(BASE_STATE))

    (span,) = read_spans(path)[0]["children"]
    assert span["name"] == "slot_fill"
    assert span["attrs"]["reason"] == "太贵"
    assert span["attrs"]["confidence"] == 0.9
    assert span["attrs"]["degraded"] is False
    assert update == {"cancel_reason": "太贵"}


@pytest.mark.asyncio
async def test_degraded_slot_fill_span_records_degraded_true(tmp_path):
    """Gateway 异常路径：span attrs degraded=True，reason 记最终决定。"""
    path = tmp_path / "spans.jsonl"
    node = make_reason_collect_node(RaisingGateway(), collector=JsonlCollector(path))

    await node(asked_state())

    (span,) = read_spans(path)[0]["children"]
    assert span["name"] == "slot_fill"
    assert span["attrs"]["degraded"] is True
    assert span["attrs"]["reason"] == "其他"


@pytest.mark.asyncio
async def test_no_collector_means_no_file(tmp_path):
    node = make_reason_collect_node(gw_with('{"reason": "太贵", "confidence": 0.9}'))
    await node(dict(BASE_STATE))
    assert not (tmp_path / "spans.jsonl").exists()


# ─── 接进 build_graph（端到端，mock Gateway）───


class SequencedProvider:
    """按 task_type 返回不同文本的 provider：intent→意图 JSON，slot_fill→原因 JSON。"""

    def __init__(self, intent_text: str, reason_text: str):
        self.responses = {"intent": chat(intent_text), "slot_fill": chat(reason_text)}
        self.health_check = AsyncMock(return_value=True)
        self.generate = AsyncMock(side_effect=self._generate)

    async def _generate(self, prompt, model_name):
        task = "intent" if "意图分类" in prompt else "slot_fill"
        return self.responses[task]


def graph_with(intent_text: str, reason_text: str):
    gateway = make_gateway(
        {
            "intent": [cloud_target("cloud-fast")],
            "slot_fill": [cloud_target("cloud-fast")],
        },
        {"cloud-fast": SequencedProvider(intent_text, reason_text)},
    )
    return build_graph(gateway=gateway).compile()


INTENT_OK = json.dumps({"intent": "退保", "confidence": 0.95, "missing_slots": []},
                       ensure_ascii=False)


@pytest.mark.asyncio
async def test_e2e_reason_extracted_completes_flow(tmp_path):
    """端到端：意图→核验→原因采集（抽到）→done，cancel_reason 落 state。"""
    app = graph_with(INTENT_OK, '{"reason": "太贵", "confidence": 0.9}')
    state = {**BASE_STATE, "messages": []}

    names: list[str] = []
    async for chunk in app.astream(dict(state), stream_mode="updates"):
        names.extend(chunk.keys())
    final = await app.ainvoke(dict(state))

    assert names == ["intent", "policy_check", "reason_collect", "done"]
    assert final["cancel_reason"] == "太贵"


@pytest.mark.asyncio
async def test_e2e_reason_not_extracted_asks_and_next_turn_releases(tmp_path):
    """端到端两轮：第一轮问原因（turn 结束），第二轮带答复回来抽到原因完成。"""
    # 轮 1：模型抽不到 → 问一句
    app = graph_with(INTENT_OK, '{"reason": "其他", "confidence": 0.5}')
    state1 = {**BASE_STATE, "messages": []}
    final1 = await app.ainvoke(dict(state1))
    assert final1["cancel_reason"] is None if "cancel_reason" in final1 else True
    assert final1["messages"] == [{"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]

    # 轮 2：用户答复"太贵了"，模型抽到
    app2 = graph_with(INTENT_OK, '{"reason": "太贵", "confidence": 0.9}')
    state2 = {**BASE_STATE, "user_input": "太贵了",
              "messages": final1["messages"]}
    final2 = await app2.ainvoke(dict(state2))
    assert final2["cancel_reason"] == "太贵"
    # 原因问题只问过一次
    reason_asks = [m for m in final2["messages"]
                   if m.get("content") == REASON_QUESTION]
    assert len(reason_asks) == 1


@pytest.mark.asyncio
async def test_e2e_asked_once_never_asks_again(tmp_path):
    """端到端：问过一次后模型仍抽不到 → 记"其他"完成，messages 不新增问题。"""
    app = graph_with(INTENT_OK, '{"reason": "其他", "confidence": 0.4}')
    state = {**BASE_STATE,
             "messages": [{"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]}
    final = await app.ainvoke(dict(state))

    assert final["cancel_reason"] == "其他"
    assert final["messages"] == [{"role": "assistant", "content": REASON_QUESTION, "kind": "reason_question"}]
