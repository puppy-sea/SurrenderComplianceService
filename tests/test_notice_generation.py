"""Task 6: Notice generation node — TDD tests

RAG retrieve → dual-short-circuit → LLM generate → citation verify → output.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from graph.nodes.notice_generation import notice_generation_node
from graph.state import SurrenderState
from llm.models import ChatResult
from rag.embeder import EmbeddingClient
from rag.qa import QAAssembler
from rag.retrievers import HybridRetriever
from rag.store import VectorStore


# ── test doubles ────────────────────────────────────────────────────────────


def _mock_gateway(text: str = "根据话术[script_001]，退保后保障终止。") -> MagicMock:
    gw = MagicMock()
    gw.generate = AsyncMock(return_value=ChatResult(
        text=text, model="gpt-4o", provider="openai",
        finish_reason="stop", latency_ms=10.0, usage={},
    ))
    return gw


def _mock_retriever(docs: list[tuple[dict, float]] | None = None) -> MagicMock:
    r = MagicMock(spec=HybridRetriever)
    r.retrieve = AsyncMock(return_value=docs or [])
    return r


def _mock_assembler(fallback_result: str = "fallback text") -> MagicMock:
    a = MagicMock(spec=QAAssembler)
    a.assemble.return_value = {
        "is_fallback": False,
        "prompt": "test prompt",
        "citations": ["script_001", "script_002"],
        "must_say_items": ["退保后果告知", "退保金额告知"],
    }
    a.verify_citations.return_value = "test citation verified text"
    a.fallback_script = {
        "text": fallback_result,
        "citation_id": "script_fallback_001",
    }
    return a


def _sample_retrieved() -> list[tuple[dict, float]]:
    return [
        ({
            "text": "退保后本保单所有保障同时终止。重新投保需重新核保。",
            "citation_id": "script_001",
            "category": "退保后果告知",
            "stage": "notice",
            "insurance_type": "重疾",
            "version": "v1",
        }, 0.92),
        ({
            "text": "根据您的保单信息，您已交保费5000元，当前退保可退还现金价值3200元。",
            "citation_id": "script_002",
            "category": "退保金额告知",
            "stage": "notice",
            "insurance_type": "重疾",
            "version": "v1",
        }, 0.78),
    ]


# ── tests ──────────────────────────────────────────────────────────────────


class TestNoticeGenerationNode:
    """notice_generation_node: RAG → assemble → LLM → citation check."""

    @pytest.mark.asyncio
    async def test_normal_flow_generates_notice(self, tmp_path):
        """Happy path: retrieved docs → assemble → LLM → citation check → notice."""
        gateway = _mock_gateway()
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "in_cooling_off": False,
            "facts": {
                "surrender_value": 3200,
                "total_premium": 5000,
                "stage": "期后",
            },
        }

        result = await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        assert "notice_text" in result
        assert "citations" in result
        assert len(result["citations"]) > 0
        gateway.generate.assert_called_once()
        assembler.verify_citations.assert_called_once()

    @pytest.mark.asyncio
    async def test_empty_retrieval_short_circuits(self, tmp_path):
        """No retrieved docs → fallback template, no LLM call."""
        gateway = _mock_gateway()
        retriever = _mock_retriever([])
        assembler = _mock_assembler()
        # Override assemble to return fallback
        assembler.assemble.return_value = {
            "is_fallback": True,
            "notice_text": "客服人员将在工作时间内联系您。",
            "citations": ["script_fallback_001"],
            "must_say_items": [],
        }

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "facts": {},
        }

        result = await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        assert result["notice_text"] == "客服人员将在工作时间内联系您。"
        gateway.generate.assert_not_called()

    @pytest.mark.asyncio
    async def test_citation_verification_runs(self, tmp_path):
        """After LLM generate, citation verification is applied to the output."""
        gateway = _mock_gateway("依据[script_001]和[script_999]条款处理。")
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()
        assembler.verify_citations.return_value = "依据[script_001]和条款处理。"

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "facts": {"stage": "期后"},
        }

        result = await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        assert "script_999" not in result["notice_text"]
        gateway.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_must_say_items_returned(self, tmp_path):
        """must_say_items from assemble are included in output."""
        gateway = _mock_gateway()
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "facts": {"stage": "期后"},
        }

        result = await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        assert "must_say_items" in result
        assert len(result["must_say_items"]) > 0

    @pytest.mark.asyncio
    async def test_facts_injected_into_prompt(self, tmp_path):
        """Facts from state are passed to assembler.assemble."""
        gateway = _mock_gateway()
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "facts": {
                "surrender_value": 8888,
                "total_premium": 12000,
                "stage": "期后",
            },
        }

        await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        # Verify facts were passed to assembler
        call_kwargs = assembler.assemble.call_args.kwargs
        assert call_kwargs["facts"]["surrender_value"] == 8888

    @pytest.mark.asyncio
    async def test_span_attributes_set(self, tmp_path):
        """Span annotations are set: rag.search, rag.rerank, llm.generate."""
        gateway = _mock_gateway()
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "facts": {"stage": "期后"},
        }

        # Just verify the node runs without error — spans are side effect
        result = await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        assert "notice_text" in result
        assert "citations" in result

    @pytest.mark.asyncio
    async def test_insurance_type_from_state(self, tmp_path):
        """insurance_type from state (not hardcoded "重疾") is used in query context."""
        gateway = _mock_gateway()
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "insurance_type": "医疗",
            "in_cooling_off": False,
            "facts": {"stage": "期后"},
        }

        result = await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        # Verify insurance_type was passed to assembler
        positional_args = assembler.assemble.call_args.args
        assert positional_args[0]["insurance_type"] == "医疗"

    @pytest.mark.asyncio
    async def test_insurance_type_defaults_to_zhongji(self, tmp_path):
        """When insurance_type not in state, defaults to "重疾"."""
        gateway = _mock_gateway()
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "facts": {"stage": "期后"},
        }

        result = await notice_generation_node(
            state, gateway=gateway, retriever=retriever, assembler=assembler,
        )

        positional_args = assembler.assemble.call_args.args
        assert positional_args[0]["insurance_type"] == "重疾"

    @pytest.mark.asyncio
    async def test_with_parent_span_does_not_crash(self):
        """Regression (Bug 1): SpanContext has no .child() method.  When a parent
        span exists (real graph context), notice_generation must not raise
        AttributeError and must create rag.rerank span nested inside rag.search."""
        from middleware.span import start_trace, finish_trace

        gateway = _mock_gateway()
        retriever = _mock_retriever(_sample_retrieved())
        assembler = _mock_assembler()

        state: SurrenderState = {
            "session_id": "s1",
            "policy_no": "P001",
            "facts": {"stage": "期后"},
        }

        root = start_trace("test-span-parent")
        try:
            result = await notice_generation_node(
                state, gateway=gateway, retriever=retriever, assembler=assembler,
            )
        finally:
            finish_trace(root)

        assert "notice_text" in result
        # rag.search span exists as child of root
        search_names = [c.name for c in root.children]
        assert "rag.search" in search_names, f"got {search_names}"
        search_span = root.children[search_names.index("rag.search")]
        # rag.rerank nested inside rag.search
        rerank_names = [c.name for c in search_span.children]
        assert "rag.rerank" in rerank_names, f"got {rerank_names}"
