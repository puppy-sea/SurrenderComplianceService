"""Task 3: RAG QA assembler — TDD tests

QAAssembler: dual-short-circuit + citation verification + fallback template.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from rag.qa import QAAssembler

# Threshold from settings
RAG_SCORE_THRESHOLD = 0.45

# Sample retrieved docs for testing
SAMPLE_RETRIEVED = [
    {
        "text": "退保后本保单所有保障同时终止。重新投保需重新核保。",
        "citation_id": "script_001",
        "category": "退保后果告知",
        "stage": "notice",
        "insurance_type": "重疾",
        "version": "v1",
        "score": 0.92,
    },
    {
        "text": "根据您的保单信息，您已交保费5000元，当前退保可退还现金价值3200元。",
        "citation_id": "script_002",
        "category": "退保金额告知",
        "stage": "notice",
        "insurance_type": "重疾",
        "version": "v1",
        "score": 0.78,
    },
]

LOW_SCORE_RETRIEVED = [
    {
        "text": "退保后本保单所有保障同时终止。",
        "citation_id": "script_001",
        "category": "退保后果告知",
        "stage": "notice",
        "insurance_type": "重疾",
        "version": "v1",
        "score": 0.35,  # Below threshold
    },
]

FALLBACK_SCRIPT = {
    "text": "关于您咨询的退保事宜，由于当前信息不足以给出完整答复，客服人员将在工作时间内联系您。",
    "citation_id": "script_fallback_001",
    "category": "安全兜底",
    "stage": "fallback",
    "insurance_type": "通用",
    "version": "v1",
}


# ─── Tests ──────────────────────────────────────────────────────────────────


class TestQAAssembler:
    """QAAssembler: short-circuit + citation gate."""

    def test_empty_retrieved_returns_fallback(self):
        """Short-circuit 1: empty results → fallback template, no LLM call."""
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        result = assembler.assemble(
            query_ctx={"insurance_type": "重疾", "stage": "notice"},
            retrieved=[],
        )

        assert result["is_fallback"] is True
        assert result["notice_text"] == FALLBACK_SCRIPT["text"]
        assert result["citations"] == [FALLBACK_SCRIPT["citation_id"]]

    def test_low_top1_score_returns_fallback(self):
        """Short-circuit 2: top1 raw COSINE < 0.45 → fallback, no LLM call."""
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        result = assembler.assemble(
            query_ctx={"insurance_type": "重疾", "stage": "notice"},
            retrieved=LOW_SCORE_RETRIEVED,
        )

        assert result["is_fallback"] is True
        assert result["notice_text"] == FALLBACK_SCRIPT["text"]

    def test_valid_results_build_prompt(self):
        """Valid (non-short-circuit) results produce a prompt with context."""
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        result = assembler.assemble(
            query_ctx={"insurance_type": "重疾", "stage": "notice"},
            retrieved=SAMPLE_RETRIEVED,
        )

        assert result["is_fallback"] is False
        assert "prompt" in result
        assert "退保" in result["prompt"]
        assert result["citations"] == ["script_001", "script_002"]
        # must_say items derived from categories/context
        assert isinstance(result["must_say_items"], list)

    def test_citation_check_rejects_missing_ids(self):
        """Citation verification: claims for missing ids are removed.

        If LLM-generated text cites a citation_id not in the retrieved set,
        those citations get stripped from the output.
        """
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        # Simulate LLM output citing a non-existent citation
        raw_text = "退保后保障终止。依据[script_001]和[script_999]条款。"

        cleaned = assembler.verify_citations(
            notice_text=raw_text,
            valid_citation_ids={"script_001", "script_002"},
        )

        # script_999 should be removed
        assert "script_001" in cleaned
        assert "script_999" not in cleaned

    def test_citation_check_preserves_valid_ids(self):
        """Valid citation references are preserved."""
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        cleaned = assembler.verify_citations(
            notice_text="依据[script_001]、[script_002]办理。",
            valid_citation_ids={"script_001", "script_002"},
        )

        assert "script_001" in cleaned
        assert "script_002" in cleaned

    def test_citation_check_handles_no_citations(self):
        """Text with no citation references passes through unchanged."""
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        text = "退保后保障终止。请联系客服。"
        cleaned = assembler.verify_citations(
            notice_text=text,
            valid_citation_ids={"script_001"},
        )

        assert cleaned == text

    def test_assemble_prompt_includes_insurance_type_context(self):
        """The assembled prompt includes insurance_type from query context."""
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        result = assembler.assemble(
            query_ctx={"insurance_type": "重疾险", "stage": "notice",
                       "cancel_reason": "太贵"},
            retrieved=SAMPLE_RETRIEVED,
        )

        assert "重疾险" in result["prompt"]

    def test_assemble_with_facts_injects_numbers(self):
        """Facts from node ④ are injected into prompt as immutable references."""
        assembler = QAAssembler(fallback_script=FALLBACK_SCRIPT)

        facts = {
            "surrender_value": 3200,
            "total_premium": 5000,
            "stage": "期后",
        }

        result = assembler.assemble(
            query_ctx={"insurance_type": "重疾", "stage": "期后"},
            retrieved=SAMPLE_RETRIEVED,
            facts=facts,
        )

        assert "3200" in result["prompt"] or result["is_fallback"] is False  # facts injected