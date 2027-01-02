"""Phase 5 Task 3: LangGraph 织入 + 端到端（escalate / done 真节点替换占位）

规格（docs/superpowers/plans/2027-01-02-phase5-escalate-resume.md Task 3）：
- build_graph 里 escalate / done 用真节点（escalate_node / done_node）
- SurrenderState 新增 handoff_package: dict
- 端到端：①→②→③→④→⑤→⑥→⑦→⑧→done（成功链路）
- 任一环节 escalation → escalate（交接包组装）→ END，handoff_package 五部分齐全
- 转人工条件仍写死在 edges（escalation_reason 守卫），模型无权决定
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from graph.builder import build_graph
from graph.nodes.done import DONE_LINK_SENT_TEXT
from graph.nodes.escalate import ESCALATION_REPLY
from llm.models import ChatResult
from tests.gateway_fakes import cloud_target, make_gateway


# ── gateway fake ─────────────────────────────────────────────────────────────


class Phase5Provider:
    """按 prompt 内容回复的 provider：覆盖 ①③⑤⑥ 各 task 的 LLM 调用。"""

    def __init__(self, intent: str = "退保", reason: str = "太贵",
                 judge: str = "合规", notice: str = None):
        self.intent = intent
        self.reason = reason
        self.judge = judge
        self.notice = notice or "合规通知文本：退保后保障终止，现金价值以合同为准。"
        self.health_check = AsyncMock(return_value=True)
        self.generate = AsyncMock(side_effect=self._generate)

    async def _generate(self, prompt, model_name):
        if "意图" in prompt and "分类" in prompt:
            return ChatResult(
                text=json.dumps({"intent": self.intent, "confidence": 0.95,
                                 "missing_slots": []}, ensure_ascii=False),
                model="test", provider="test", finish_reason="stop",
                latency_ms=1.0, usage={})
        if "退保原因" in prompt:
            return ChatResult(
                text=json.dumps({"reason": self.reason, "confidence": 0.9},
                                ensure_ascii=False),
                model="test", provider="test", finish_reason="stop",
                latency_ms=1.0, usage={})
        if "合规审核" in prompt:
            return ChatResult(text=self.judge, model="test", provider="test",
                              finish_reason="stop", latency_ms=1.0, usage={})
        return ChatResult(text=self.notice, model="test", provider="test",
                          finish_reason="stop", latency_ms=1.0, usage={})


def _app(intent: str = "退保", reason: str = "太贵", judge: str = "合规"):
    gw = make_gateway(
        {
            "intent": [cloud_target("p")],
            "slot_fill": [cloud_target("p")],
            "notice_generation": [cloud_target("p")],
            "compliance_judge": [cloud_target("p")],
        },
        {"p": Phase5Provider(intent=intent, reason=reason, judge=judge)},
    )
    return build_graph(gateway=gw).compile()


async def _run(app, state: dict) -> tuple[list[str], dict]:
    names: list[str] = []
    async for chunk in app.astream(dict(state), stream_mode="updates"):
        names.extend(chunk.keys())
    final = await app.ainvoke(dict(state))
    return names, final


def _surrender_state(**extra) -> dict:
    return {
        "session_id": "phase5-e2e-1",
        "user_id": "user_001",
        "user_input": "我要退保，确认退保",
        "intent": None,
        **extra,
    }


EXPECTED_PARTS = {"session_summary", "confirmed_facts", "completed_steps",
                  "block_point", "emotion_tag", "risk_tags"}


# ── 成功链路：①→②→③→④→⑤→⑥→⑦→⑧→done ──


class TestSuccessChain:
    @pytest.mark.asyncio
    async def test_full_success_chain_ends_at_done_with_link(self):
        """完整成功链路走到 done：既有退保链接，也有 done 的收口话术。"""
        app = _app()
        names, final = await _run(app, _surrender_state(policy_no="POL202401001234"))

        assert names == [
            "intent", "policy_check", "reason_collect", "fact_assembly",
            "notice_generation", "compliance_gate", "confirm", "send_link", "done",
        ]
        assert final["policy_verified"] is True
        assert final["cancel_reason"] == "太贵"
        assert final["compliance_pass"] is True
        assert final["user_confirmed"] is True
        assert final["link_url"].startswith("https://")
        # done 真节点收口话术
        assert final["messages"][-1]["content"] == DONE_LINK_SENT_TEXT
        assert final["messages"][-1]["role"] == "assistant"
        # 成功链路不组装交接包
        assert "handoff_package" not in final

    @pytest.mark.asyncio
    async def test_user_cancel_ends_at_done_without_link(self):
        """用户取消确认 → ⑦ → done（不走 ⑧，不追加 done 话术——确认记录已在）。"""
        app = _app()
        state = _surrender_state(policy_no="POL202401001234")
        state["user_input"] = "算了不退了"
        names, final = await _run(app, state)

        assert names[-2:] == ["confirm", "done"]
        assert "send_link" not in names
        assert final["user_confirmed"] is False
        assert "link_url" not in final

    @pytest.mark.asyncio
    async def test_done_node_runs_not_placeholder(self):
        """done 已被真节点替换：needs_followup 路径会产出跟进话术。"""
        from graph.nodes.done import DONE_FOLLOWUP_TEXT

        app = _app()
        # send_link 失败 → needs_followup=True → done 跟进话术
        from unittest.mock import patch

        with patch("graph.nodes.send_link.LinkGenerator.commit",
                   new=AsyncMock(side_effect=RuntimeError("boom"))):
            names, final = await _run(app, _surrender_state(
                policy_no="POL202401001234"))

        assert names[-2:] == ["send_link", "done"]
        assert final["needs_followup"] is True
        assert final["messages"][-1]["content"] == DONE_FOLLOWUP_TEXT


# ── 转人工链路 ──


class TestEscalationChain:
    @pytest.mark.asyncio
    async def test_policy_check_escalation_assembles_complete_handoff_package(self):
        """② 核验失败（保单属于他人 → 越权访问）→ escalate：交接包五部分齐全。"""
        app = _app()
        names, final = await _run(app, _surrender_state(
            policy_no="POL202509002222"))  # user_002 的保单 → 越权

        assert names == ["intent", "policy_check", "escalate"]
        pkg = final["handoff_package"]
        assert EXPECTED_PARTS <= set(pkg)

        # 1) 会话摘要
        assert isinstance(pkg["session_summary"], str) and pkg["session_summary"]
        # 2) 已确认事实
        assert pkg["confirmed_facts"]["policy_no"] == "POL202509002222"
        assert pkg["confirmed_facts"]["policy_verified"] is False
        assert pkg["confirmed_facts"]["cancel_reason"] == ""
        assert pkg["confirmed_facts"]["insurance_type"] == ""
        # 3) 已完成步骤：核验失败不算完成
        assert pkg["completed_steps"] == []
        # 4) 卡点 = escalation_reason
        assert final["escalation_reason"] == "越权访问"
        assert pkg["block_point"] == "越权访问"
        # 5) 情绪 / 风险标签（intent=退保 → 正常 / 无风险）
        assert pkg["emotion_tag"] == "正常"
        assert pkg["risk_tags"] == []

        # 转人工话术也进了 messages
        assert final["messages"][-1]["content"] == ESCALATION_REPLY

    @pytest.mark.asyncio
    async def test_high_risk_intent_agent_surrender_handoff(self):
        """① 意图=代理退保 → 直达 escalate：投诉倾向 + 代理退保特征，block_point 默认值不崩。"""
        app = _app(intent="代理退保")
        names, final = await _run(app, _surrender_state())

        assert names == ["intent", "escalate"]
        pkg = final["handoff_package"]
        assert EXPECTED_PARTS <= set(pkg)
        assert pkg["emotion_tag"] == "投诉倾向"
        assert pkg["risk_tags"] == ["代理退保特征"]
        # intent 节点不写 escalation_reason → block_point 用默认值（不崩）
        assert "escalation_reason" not in final
        assert isinstance(pkg["block_point"], str) and pkg["block_point"]

    @pytest.mark.asyncio
    async def test_complaint_intent_handoff_has_complaint_emotion_no_risk_tag(self):
        """① 意图=投诉 → escalate：投诉倾向情绪标签、risk_tags 为空。"""
        app = _app(intent="投诉")
        names, final = await _run(app, _surrender_state())

        assert names == ["intent", "escalate"]
        pkg = final["handoff_package"]
        assert pkg["emotion_tag"] == "投诉倾向"
        assert pkg["risk_tags"] == []

    @pytest.mark.asyncio
    async def test_compliance_fail_escalates_with_handoff(self):
        """⑥ 合规闸门不过 → escalate：交接包含已完成步骤（核验/原因/事实/告知）。"""
        app = _app(judge="违规")
        names, final = await _run(app, _surrender_state(
            policy_no="POL202401001234"))

        assert names[-2:] == ["compliance_gate", "escalate"]
        pkg = final["handoff_package"]
        assert EXPECTED_PARTS <= set(pkg)
        assert pkg["confirmed_facts"]["policy_no"] == "POL202401001234"
        assert pkg["confirmed_facts"]["policy_verified"] is True
        assert pkg["confirmed_facts"]["cancel_reason"] == "太贵"
        assert pkg["confirmed_facts"]["insurance_type"]
        joined = " ".join(pkg["completed_steps"])
        assert "保单核验" in joined
        assert "退保原因采集" in joined
        assert "退保事实组装" in joined
        assert "退保告知" in joined
        # 合规未过不算完成
        assert "合规审核" not in joined
        assert "用户确认" not in joined


# ── 织入口径 ──


class TestWiring:
    @pytest.mark.asyncio
    async def test_builder_uses_real_escalate_and_done_nodes(self):
        """builder 的 escalate / done 节点接线指向真节点（不再是占位）。"""
        import inspect

        import graph.builder as builder_mod
        from graph.nodes.done import done_node
        from graph.nodes.escalate import escalate_node

        assert builder_mod.done_node is done_node
        assert builder_mod.escalate_node is escalate_node
        source = inspect.getsource(builder_mod.build_graph)
        assert 'add_node("escalate", escalate_node)' in source
        assert 'add_node("done", done_node)' in source

    def test_placeholder_escalate_and_done_definitions_removed(self):
        """审查修复 #2：escalate / done 占位已删除（死生产代码）。"""
        import graph.nodes as nodes_pkg

        assert not hasattr(nodes_pkg, "placeholder_escalate")
        assert not hasattr(nodes_pkg, "placeholder_done")

    def test_state_has_handoff_package_field(self):
        from graph.state import SurrenderState

        assert "handoff_package" in SurrenderState.__annotations__
