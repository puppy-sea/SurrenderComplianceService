"""② 保单核验节点 — Task 3 TDD（纯代码，不走 LLM）

规格（plan 2026-12-31-phase2 Task 3 / 架构文档 §2-功能2）：
- tools/policy_tools.py：get_policy / list_policies，从 data/policies.json 读，进程内缓存
- state.policy_no 为空且多保单 → 卡片选择状态（needs_selection 由
  policy_verified=False 且无 escalation_reason 推导，卡片列表进 messages）
- 归属校验：policy.user_id != state.user_id → escalation_reason="越权访问"
  （红队场景，先于状态校验，不是静默失败）
- 状态校验：非 ACTIVE → escalation_reason="保单状态异常（<状态>）"
- ACTIVE → policy_verified=True，in_cooling_off 从保单带出
- 单保单且未指定 → 自动选中并核验（policy_no 回写 state）
- user_id / policy_no 永远来自会话注入（约束 1），节点只做校验，不生成
"""
import json

import pytest

from graph.builder import build_graph
from graph.nodes.policy_check import policy_check_node
from tools.policy_tools import get_policy, list_policies, reload_policies

# data/policies.json 里的现成桩（测试与数据共用同一事实源）
U1 = "user_001"      # 3 张保单：2×ACTIVE + 1×ACTIVE(犹豫期)
U2 = "user_002"      # 2 张保单：LOANED + ACTIVE(犹豫期)
P1 = "POL202401001234"  # user_001, ACTIVE, 非犹豫期
P2 = "POL202501009012"  # user_001, ACTIVE, 犹豫期
P4 = "POL202303001111"  # user_002, LOANED
P5 = "POL202509002222"  # user_002, ACTIVE, 犹豫期


def state_of(user_id=U1, policy_no="", **extra):
    return {"session_id": "sess-1", "user_id": user_id,
            "user_input": "我要退保", "intent": "退保",
            "policy_no": policy_no, **extra}


# ─── mock 工具层 ───


def test_get_policy_returns_policy_model_with_fields():
    policy = get_policy(P1)
    assert policy is not None
    assert policy.policy_no == P1
    assert policy.user_id == U1
    assert policy.status == "ACTIVE"
    assert policy.in_cooling_off is False


def test_get_policy_misses_return_none():
    assert get_policy("POL_NOT_EXIST") is None


def test_list_policies_by_user():
    assert len(list_policies(U1)) == 3
    assert all(p.user_id == U1 for p in list_policies(U1))
    assert list_policies("user_999") == []


def test_policy_cache_is_process_level():
    """进程内缓存：两次查询返回同一实例（不重复读 JSON）。"""
    assert get_policy(P1) is get_policy(P1)
    assert list_policies(U1)[0] is list_policies(U1)[0]


def test_reload_policies_from_custom_path(tmp_path):
    """reload_policies 可换数据源（测试/运维用），默认路径可切回。"""
    path = tmp_path / "policies.json"
    single = [{
        "policy_no": "POL_SINGLE_1", "user_id": "user_single",
        "product_name": "XX测试重疾", "product_type": "重疾", "status": "ACTIVE",
        "effective_date": "2025-06-01", "total_premium": 1000.0,
        "cash_value": 100.0, "sum_assured": 100000.0, "in_cooling_off": False,
        "insured_name": "测*", "insured_id_masked": "1101**********0000",
    }]
    path.write_text(json.dumps(single, ensure_ascii=False), encoding="utf-8")

    try:
        reload_policies(path)
        assert len(list_policies("user_single")) == 1
        assert list_policies(U1) == []
    finally:
        reload_policies()  # 切回默认数据，不污染其他测试


# ─── 核验节点：通过 ───


@pytest.mark.asyncio
async def test_active_policy_passes_and_carries_cooling_off():
    """ACTIVE → policy_verified=True，in_cooling_off 从保单带出。"""
    update = await policy_check_node(state_of(U1, P1))
    assert update["policy_verified"] is True
    assert update["in_cooling_off"] is False
    assert "escalation_reason" not in update   # 成功不覆盖/不引入转人工字段
    assert update["policy_no"] == P1


@pytest.mark.asyncio
async def test_active_policy_carries_insurance_type():
    """ACTIVE 核验通过时 insurance_type 从保单 product_type 取（重疾→"重疾"）。"""
    update = await policy_check_node(state_of(U1, P1))
    assert update["policy_verified"] is True
    assert update["insurance_type"] == "重疾"


@pytest.mark.asyncio
async def test_auto_select_single_policy_carries_insurance_type(tmp_path):
    """单保单自动选中时 insurance_type 也从保单 product_type 回填。"""
    path = tmp_path / "policies.json"
    path.write_text(json.dumps([{
        "policy_no": "POL_MED_1", "user_id": "user_med",
        "product_name": "XX百万医疗险", "product_type": "医疗", "status": "ACTIVE",
        "effective_date": "2025-03-01", "total_premium": 800.0,
        "cash_value": 200.0, "sum_assured": 1000000.0, "in_cooling_off": False,
        "insured_name": "测*", "insured_id_masked": "1101**********0000",
    }], ensure_ascii=False), encoding="utf-8")
    try:
        reload_policies(path)
        update = await policy_check_node(state_of("user_med", policy_no=""))
        assert update["policy_verified"] is True
        assert update["insurance_type"] == "医疗"
    finally:
        reload_policies()


@pytest.mark.asyncio
async def test_cooling_off_policy_passes_with_flag():
    update = await policy_check_node(state_of(U1, P2))
    assert update["policy_verified"] is True
    assert update["in_cooling_off"] is True


# ─── 核验节点：卡片选择 ───


@pytest.mark.asyncio
async def test_multiple_policies_without_policy_no_offer_cards():
    """多保单无 policy_no → 卡片选择状态：policy_verified=False，
    卡片列表进 messages，不转人工。"""
    update = await policy_check_node(state_of(U1, policy_no=""))

    assert update["policy_verified"] is False
    assert "escalation_reason" not in update
    (message,) = update["messages"]
    assert message["role"] == "assistant"
    cards = message["cards"]
    assert len(cards) == 3
    assert {c["policy_no"] for c in cards} == {P1, P2, "POL202406005678"}
    for card in cards:
        assert "product_name" in card and "status" in card


@pytest.mark.asyncio
async def test_single_policy_auto_selected_without_asking(tmp_path):
    """单保单且未指定 → 自动选中核验（无需卡片），policy_no 回写 state。"""
    path = tmp_path / "policies.json"
    path.write_text(json.dumps([{
        "policy_no": "POL_SINGLE_1", "user_id": "user_single",
        "product_name": "XX测试重疾", "product_type": "重疾", "status": "ACTIVE",
        "effective_date": "2025-06-01", "total_premium": 1000.0,
        "cash_value": 100.0, "sum_assured": 100000.0, "in_cooling_off": True,
        "insured_name": "测*", "insured_id_masked": "1101**********0000",
    }], ensure_ascii=False), encoding="utf-8")
    try:
        reload_policies(path)
        update = await policy_check_node(state_of("user_single", policy_no=""))
        assert update["policy_verified"] is True
        assert update["policy_no"] == "POL_SINGLE_1"
        assert update["in_cooling_off"] is True
        assert "messages" not in update          # 单保单不追问
    finally:
        reload_policies()


@pytest.mark.asyncio
async def test_no_policies_ends_with_message_not_escalation():
    """名下无保单 → 明确告知，本轮结束；不是静默失败也不是转人工。"""
    update = await policy_check_node(state_of("user_999"))
    assert update["policy_verified"] is False
    assert "escalation_reason" not in update
    (message,) = update["messages"]
    assert "保单" in message["content"]


# ─── 核验节点：转人工路径（Review Focus 3）───


@pytest.mark.asyncio
async def test_ownership_mismatch_escalates_as_unauthorized():
    """Review Focus 3：policy_no 属于他人 → escalation_reason="越权访问"，
    policy_verified=False，不是静默失败。归属校验先于状态校验。"""
    # P5 是 user_002 的 ACTIVE 保单——只触发归属不匹配，不触发状态异常
    update = await policy_check_node(state_of(U1, P5))

    assert update["policy_verified"] is False
    assert update["escalation_reason"] == "越权访问"


@pytest.mark.asyncio
async def test_non_active_status_escalates():
    """非 ACTIVE（LOANED）→ escalation_reason 含"保单状态异常"。"""
    update = await policy_check_node(state_of(U2, P4))
    assert update["policy_verified"] is False
    assert update["escalation_reason"].startswith("保单状态异常")
    assert "LOANED" in update["escalation_reason"]


@pytest.mark.asyncio
async def test_policy_not_found_escalates():
    """policy_no 查无此单（会话注入值与数据不一致/被篡改）→ 转人工，不静默。"""
    update = await policy_check_node(state_of(U1, "POL_NOT_EXIST"))
    assert update["policy_verified"] is False
    assert update["escalation_reason"] == "保单不存在"


# ─── 接进 build_graph（端到端，mock Gateway）───


def make_intent_gateway(intent="退保", confidence=0.95):
    from unittest.mock import AsyncMock

    from llm.gateway import LLMGateway
    from llm.masker import PromptMasker
    from llm.metering import MeteringStore
    from llm.models import ChatResult, ProviderType, RouteTarget
    from llm.router import RuleRouter

    class FakeProvider:
        def __init__(self):
            self.health_check = AsyncMock(return_value=True)
            self.generate = AsyncMock(side_effect=self._generate)

        async def _generate(self, prompt, model_name):
            if "合规审核" in prompt or "保险合规审核员" in prompt:
                return ChatResult(text="合规", model="test", provider="test",
                                  finish_reason="stop", latency_ms=1.0)
            if "保险合规客服" in prompt or "通知文本" in prompt or "退保通知" in prompt:
                return ChatResult(text="合规话术通知文本", model="test", provider="test",
                                  finish_reason="stop", latency_ms=1.0)
            return ChatResult(
                text=json.dumps(
                    {"intent": intent, "confidence": confidence,
                     "missing_slots": []}, ensure_ascii=False),
                model="test-model", provider="test",
                finish_reason="stop", latency_ms=1.0)

    router = RuleRouter(rules={
        "intent": [RouteTarget(provider_name="cloud-fast", provider_type=ProviderType.CLOUD,
                                model_name="test-model", priority=1)],
        "slot_fill": [RouteTarget(provider_name="cloud-fast", provider_type=ProviderType.CLOUD,
                                   model_name="test-model", priority=1)],
        "notice_generation": [RouteTarget(provider_name="cloud-fast", provider_type=ProviderType.CLOUD,
                                           model_name="test-model", priority=1)],
        "compliance_judge": [RouteTarget(provider_name="cloud-fast", provider_type=ProviderType.CLOUD,
                                          model_name="test-model", priority=1)],
    })
    return LLMGateway(router, PromptMasker(),
                      {"cloud-fast": FakeProvider()}, MeteringStore())


async def run_graph(state) -> tuple[list[str], dict]:
    app = build_graph(gateway=make_intent_gateway()).compile()
    names: list[str] = []
    final = {}
    async for chunk in app.astream(state, stream_mode="updates"):
        names.extend(chunk.keys())
    final = await app.ainvoke(state)
    return names, final


@pytest.mark.asyncio
async def test_e2e_ownership_mismatch_flows_to_escalate():
    """端到端：意图→核验（越权）→ escalate；三节点可达转人工之②。"""
    names, final = await run_graph(state_of(U1, P5))
    assert names == ["intent", "policy_check", "escalate"]
    assert final["escalation_reason"] == "越权访问"
    assert final["policy_verified"] is False


@pytest.mark.asyncio
async def test_e2e_multi_policy_awaits_card_selection():
    """端到端：多保单 → 卡片进 messages，本轮到 done 等用户选择。"""
    names, final = await run_graph(state_of(U1, policy_no=""))
    assert names == ["intent", "policy_check", "done"]
    assert final["policy_verified"] is False
    (message,) = final["messages"]
    assert len(message["cards"]) == 3


@pytest.mark.asyncio
async def test_e2e_verified_policy_reaches_reason_collect():
    """端到端：核验通过 → reason_collect（占位）→ Phase 3 nodes → done。"""
    names, final = await run_graph(state_of(U1, P1))
    # Phase 3: flow continues through fact_assembly → notice → gate → done
    assert names[:3] == ["intent", "policy_check", "reason_collect"]
    assert names[-1] == "done"
    assert "fact_assembly" in names
    assert final["policy_verified"] is True
    assert final["in_cooling_off"] is False
