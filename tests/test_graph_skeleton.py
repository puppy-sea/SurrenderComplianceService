"""LangGraph 骨架 — Task 1 TDD

规格（docs/superpowers/plans/2026-12-31-phase2-intent-policy-reason.md Task 1）：
- SurrenderState TypedDict 恰好 13 字段
- build_graph() 返回可 compile 的 StateGraph；占位节点
  intent / policy_check / reason_collect / escalate / done 注册在图上
- 条件边：intent→(退保) policy_check；intent→(非退保) escalate 或 done；
  policy_check→(通过) reason_collect；policy_check→(失败) escalate
- Review Focus 5：非退保不进核验；三节点（①②③）均可达 escalate
- 全局约束 2：转人工条件写死在代码里（路由函数），模型无权决定

本文件只测骨架接线；三个业务节点的真实行为在 Task 2/3/4 的测试里钉。
"""
import pytest

from langgraph.graph import StateGraph

from graph.builder import build_graph
from graph.edges import (
    ESCALATION_INTENTS,
    route_after_intent,
    route_after_policy_check,
    route_after_reason,
)
from graph.state import SurrenderState

EXPECTED_FIELDS = {
    "session_id", "user_id", "user_input", "intent", "confidence",
    "missing_slots", "policy_no", "policy_verified", "in_cooling_off",
    "cancel_reason", "followup_count", "escalation_reason",
    "offer_options", "needs_selection",
    "messages",
    # Phase 3 additions
    "facts", "notice_text", "citations", "must_say_items",
    "compliance_pass", "repair_count", "violations",
    # Fix 3: insurance_type from policy_check
    "insurance_type",
    # Phase 4 additions
    "user_confirmed", "confirm_text", "link_token", "link_url", "needs_followup",
    # Regression fix: confirmation_sheet from prepare
    "confirmation_sheet",
    # Phase 5 addition
    "handoff_package",
}

BASE_STATE = {"session_id": "sess-1", "user_id": "user_001", "user_input": "你好"}


async def _run_nodes(state: dict) -> list[str]:
    """编译整图并跑一轮，返回按执行顺序出现的节点名列表。"""
    app = build_graph().compile()
    names: list[str] = []
    async for chunk in app.astream(state, stream_mode="updates"):
        names.extend(chunk.keys())
    return names


# ─── State schema ───


def test_surrender_state_has_all_expected_fields():
    """SurrenderState 字段与 plan 接口对应（含审查后新增的 offer_options / needs_selection）。"""
    annotations = set(SurrenderState.__annotations__)
    assert annotations == EXPECTED_FIELDS
    assert len(EXPECTED_FIELDS) == 30


def test_messages_channel_is_append_reducer():
    """messages 是追加语义（operator.add）：同轮多个节点各自写 messages 不互相覆盖。

    （卡片选择消息 + 原因追问话术同轮共存依赖这一点；
    行为级验证在 Task 3 端到端测试——两个节点同轮各写一条。）"""
    import operator
    from typing import get_type_hints

    hints = get_type_hints(SurrenderState, include_extras=True)
    metadata = hints["messages"].__metadata__
    assert operator.add in metadata


# ─── build_graph / compile ───


def test_build_graph_returns_compilable_state_graph():
    """build_graph() 返回 StateGraph，可 compile 不抛异常。"""
    graph = build_graph()
    assert isinstance(graph, StateGraph)
    app = graph.compile()
    assert app is not None


@pytest.mark.asyncio
async def test_placeholder_graph_flows_intent_to_done():
    """占位图可端到端 invoke：无 intent 输入从 intent 走到 done，不崩。"""
    nodes = await _run_nodes(dict(BASE_STATE))
    assert nodes[0] == "intent"
    assert nodes[-1] == "done"


# ─── 条件边：intent 之后 ───


@pytest.mark.parametrize(
    "intent,expected",
    [
        ("退保", "policy_check"),
        # 转人工条件写死：高风险类直接转人工
        ("转人工", "escalate"),
        ("投诉", "escalate"),
        ("黑产", "escalate"),
        ("代理退保", "escalate"),
        # 其余非退保 → done（路由到对应 Worker，本阶段占位）
        ("投保", "done"),
        ("查询保单", "done"),
        ("查询理赔", "done"),
        ("查询产品", "done"),
        ("闲聊", "done"),
        ("犹豫放弃", "done"),
        ("换产品", "done"),
        ("其他", "done"),
    ],
)
def test_route_after_intent_all_13_classes(intent, expected):
    """路由表覆盖全部 13 类意图：退保→核验；4 高风险类→转人工；其余→done。"""
    assert route_after_intent({"intent": intent}) == expected


def test_route_after_intent_escalation_reason_overrides():
    """fail-closed：escalation_reason 已置位时无视 intent 一律转人工。"""
    assert route_after_intent({"intent": "退保", "escalation_reason": "越权访问"}) == "escalate"
    assert route_after_intent({"intent": "闲聊", "escalation_reason": "命中代理退保特征"}) == "escalate"


def test_escalation_intents_constant():
    """转人工意图集写死在代码（edges 模块），不来自模型输出。"""
    assert ESCALATION_INTENTS == frozenset({"转人工", "投诉", "黑产", "代理退保"})


@pytest.mark.asyncio
async def test_non_surrender_intent_never_enters_policy_check():
    """Review Focus 5：非退保意图不进入核验节点。"""
    nodes = await _run_nodes({**BASE_STATE, "intent": "闲聊"})
    assert nodes == ["intent", "done"]
    assert "policy_check" not in nodes


# ─── 条件边：policy_check 之后 ───


def test_route_after_policy_check_table():
    """policy_check 路由表：通过→原因采集；置 escalation_reason→转人工；
    未通过也未转人工（多保单等用户选卡）→ done 结束本轮等用户。"""
    assert route_after_policy_check({"policy_verified": True}) == "reason_collect"
    assert route_after_policy_check({"escalation_reason": "保单状态异常"}) == "escalate"
    assert route_after_policy_check({"escalation_reason": "越权访问", "policy_verified": False}) == "escalate"
    # needs_selection：等用户选卡片，本轮结束
    assert route_after_policy_check({"policy_verified": False}) == "done"


@pytest.mark.asyncio
async def test_surrender_flow_reaches_reason_collect_when_verified():
    """退保 + 指定保单（user_001 的 ACTIVE 单）核验通过 → 走到 compliance_gate → done。

    Task 3 后 policy_check 是真节点：核验结果由节点写入，不再接受预置。
    Phase 3 后链路继续走 fact_assembly → notice_generation → compliance_gate。"""
    nodes = await _run_nodes({**BASE_STATE, "intent": "退保",
                              "policy_no": "POL202401001234"})
    assert nodes == ["intent", "policy_check", "reason_collect",
                     "fact_assembly", "notice_generation", "compliance_gate",
                     "confirm", "done"]


@pytest.mark.asyncio
async def test_surrender_flow_awaits_selection_when_policy_not_verified():
    """退保 + 未指定保单 + user_001 多保单 → 卡片选择状态，本轮在核验后结束。"""
    nodes = await _run_nodes({**BASE_STATE, "intent": "退保"})
    assert nodes == ["intent", "policy_check", "done"]


# ─── 条件边：reason_collect 之后 + escalate 可达性 ───


def test_route_after_reason_table():
    """③ 也可达 escalate：escalation_reason 置位 → 转人工；Phase 3: 否则 → fact_assembly。"""
    assert route_after_reason({"cancel_reason": "太贵"}) == "fact_assembly"
    assert route_after_reason({"escalation_reason": "用户明确要求转人工"}) == "escalate"


@pytest.mark.asyncio
async def test_preexisting_escalation_reason_short_circuits_to_escalate():
    """escalation_reason 已置位（跨轮粘滞）→ intent 后直达转人工。

    ② 核验失败→escalate 的完整图路径（核验节点置位后转人工）在 Task 3
    用真 policy_check_node 钉；本测试钉的是 fail-closed 短路。"""
    nodes = await _run_nodes({**BASE_STATE, "intent": "退保", "escalation_reason": "越权访问"})
    assert nodes == ["intent", "escalate"]


@pytest.mark.asyncio
async def test_high_risk_intents_route_directly_to_escalate():
    """① 直达转人工：投诉/黑产/代理退保/明确要求。"""
    for intent in ("投诉", "黑产", "代理退保", "转人工"):
        nodes = await _run_nodes({**BASE_STATE, "intent": intent})
        assert nodes == ["intent", "escalate"], f"intent={intent} 应直达转人工"


@pytest.mark.asyncio
async def test_escalate_and_done_are_terminal():
    """escalate / done 都汇入 END，图正常收口。"""
    nodes = await _run_nodes({**BASE_STATE, "intent": "投诉"})
    assert nodes[-1] == "escalate"
