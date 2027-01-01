"""notice_generation_node — Node ⑤ in the surrender pipeline.

RAG retrieve → dual-short-circuit (QAAssembler) → LLM generate (Gateway
``notice_generation``) → citation verification → output.

Span annotations: rag.search (outer), rag.rerank (fusion/rerank nested
inside search), llm.generate (inside gateway). Prompt numbers from facts
must be copied, never calculated.
"""
from __future__ import annotations

import logging

from graph.state import SurrenderState
from middleware.span import Span, current_span

logger = logging.getLogger(__name__)

# Fallback notice when no retrieval results are available
FALLBACK_NOTICE = (
    "关于您咨询的退保事宜，由于当前信息不足以给出完整答复，"
    "我已为您登记。客服人员将在工作时间内联系您，届时为您提供详细的退保方案。"
)


async def notice_generation_node(
    state: SurrenderState,
    gateway=None,
    retriever=None,
    assembler=None,
) -> dict:
    """Node ⑤: Generate compliance notice via RAG + LLM.

    Steps:
    1. Build query context from state
    2. Retrieve matching compliance scripts (HybridRetriever)
    3. Assemble prompt via QAAssembler (dual-short-circuit: empty/low-score → fallback)
    4. If not fallback: call Gateway (task_type="notice_generation")
    5. Citation verification: strip references not in retrieved set
    6. Return {notice_text, citations, must_say_items}

    Args:
        state: Current surrender pipeline state.
        gateway: LLMGateway instance (injected, mock in tests).
        retriever: HybridRetriever instance (injected, mock in tests).
        assembler: QAAssembler instance (injected, mock in tests).

    Returns:
        dict with notice_text, citations, must_say_items.
    """
    parent = current_span()

    # ── step 1: query context ──
    insurance_type = state.get("insurance_type", "重疾")
    stage_label = "犹豫期" if state.get("in_cooling_off") else "期后"
    cancel_reason = state.get("cancel_reason", "")
    facts = state.get("facts", {})

    query_ctx = {
        "insurance_type": insurance_type,
        "stage": stage_label,
        "cancel_reason": cancel_reason,
    }

    # ── step 2: retrieve ──
    if parent is not None:
        search_span = parent.child("rag.search")
    else:
        search_span = _NoopSpan()

    with search_span:
        # rag.rerank: fusion/normalise step — independent span for tuning (§0.1)
        if parent is not None:
            rerank_span = search_span.child("rag.rerank")
        else:
            rerank_span = _NoopSpan()
        with rerank_span:
            if retriever is not None:
                query_text = f"{insurance_type} {stage_label} 退保 {cancel_reason}"
                retrieved_tuples = await retriever.retrieve(query_text, top_k=5)
                retrieved = [t[0] for t in retrieved_tuples]
            else:
                retrieved = []

    # ── step 3: assemble (with dual-short-circuit) ──
    if assembler is not None:
        assembled = assembler.assemble(query_ctx, retrieved, facts=facts)
    else:
        assembled = {
            "is_fallback": True,
            "notice_text": FALLBACK_NOTICE,
            "citations": ["script_fallback_001"],
            "must_say_items": [],
        }

    if assembled["is_fallback"]:
        # Short-circuit: no LLM call
        return {
            "notice_text": assembled["notice_text"],
            "citations": assembled["citations"],
            "must_say_items": assembled.get("must_say_items", []),
        }

    # ── step 4: LLM generate ──
    if gateway is not None:
        result = await gateway.generate(
            prompt=assembled["prompt"],
            task_type="notice_generation",
        )
        notice_text = result.text
    else:
        # Without gateway (test skeleton): use raw context
        notice_text = "\n".join(d.get("text", "") for d in retrieved[:2])

    # ── step 5: citation verification ──
    valid_ids = set(assembled["citations"])
    if assembler is not None:
        notice_text = assembler.verify_citations(notice_text, valid_ids)

    return {
        "notice_text": notice_text,
        "citations": assembled["citations"],
        "must_say_items": assembled["must_say_items"],
    }


class _NoopSpan:
    """No-op span context manager when there's no active trace."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def child(self, name):
        return _NoopSpan()