"""QAAssembler — dual-short-circuit + citation gate for RAG compliance scripts.

Design (plan §Task 3):
1. Empty retrieved → fallback template (no LLM)
2. Top-1 raw COSINE score < 0.45 → fallback template (no LLM)
3. Otherwise → assemble a structured prompt with context, facts, and citations
4. Outbound citation gate: claims must be in the retrieved citation_id set
"""
from __future__ import annotations

import re

from settings import settings

# Pattern to match ONLY valid citation tags: [script_NNN] or [script_fallback_NNN]
# Rejects hallucinated citations like [依据保单第3条] — only 3-digit numeric ids pass.
_CITATION_RE = re.compile(r"\[(script_\d{3}|script_fallback_\d{3})\]")


class QAAssembler:
    """Assembles prompts for LLM notice generation with short-circuit + citation gate.

    Usage::

        assembler = QAAssembler(fallback_script=fallback_doc)
        result = assembler.assemble(query_ctx, retrieved_docs, facts={})
        # result: {is_fallback, notice_text, prompt?, citations, must_say_items}
    """

    def __init__(self, fallback_script: dict):
        self.fallback_script = fallback_script
        self.score_threshold = settings.rag_score_threshold

    # ── main entry ──

    def assemble(self, query_ctx: dict, retrieved: list[dict],
                 facts: dict | None = None) -> dict:
        """Assemble the QA result from retrieved docs.

        Returns a dict:
        - is_fallback: bool — True when short-circuit took effect
        - notice_text: str — fallback text (only when is_fallback)
        - prompt: str — assembled LLM prompt (only when not fallback)
        - citations: list[str] — citation_ids used in the prompt
        - must_say_items: list[str] — must-say checklist derived from context
        """
        facts = facts or {}

        # ── short-circuit 1: empty results ──
        if not retrieved:
            return self._fallback_result()

        # ── short-circuit 2: top1 score too low ──
        top1_score = retrieved[0].get("score", 0.0)
        if top1_score < self.score_threshold:
            return self._fallback_result()

        # ── normal path: assemble prompt ──
        citations = [d["citation_id"] for d in retrieved]
        must_say_items = self._derive_must_say(query_ctx, retrieved)
        prompt = self._build_prompt(query_ctx, retrieved, facts, must_say_items)

        return {
            "is_fallback": False,
            "prompt": prompt,
            "citations": citations,
            "must_say_items": must_say_items,
        }

    # ── citation gate ──

    def verify_citations(self, notice_text: str,
                         valid_citation_ids: set[str]) -> str:
        """Remove citation references that are not in the valid set.

        E.g. "依据[script_001]和[script_999]条款" → "依据[script_001]和条款"
        when script_999 is not valid.
        """
        def _replacer(match):
            cid = match.group(1)
            if cid in valid_citation_ids:
                return match.group(0)  # keep valid
            return ""  # remove invalid

        return _CITATION_RE.sub(_replacer, notice_text)

    # ── internal ──

    def _fallback_result(self) -> dict:
        return {
            "is_fallback": True,
            "notice_text": self.fallback_script["text"],
            "citations": [self.fallback_script["citation_id"]],
            "must_say_items": [],
        }

    def _derive_must_say(self, query_ctx: dict, retrieved: list[dict]) -> list[str]:
        """Derive must-say coverage from categories + context.

        Each retrieved doc's category becomes a must-say checklist item.
        """
        categories: list[str] = []
        seen: set[str] = set()
        for doc in retrieved:
            cat = doc.get("category", "")
            if cat and cat not in seen:
                seen.add(cat)
                categories.append(cat)
        return categories

    def _build_prompt(self, query_ctx: dict, retrieved: list[dict],
                      facts: dict, must_say_items: list[str]) -> str:
        """Build the structured notice generation prompt."""
        insurance_type = query_ctx.get("insurance_type", "通用")
        stage = query_ctx.get("stage", "notice")
        cancel_reason = query_ctx.get("cancel_reason", "")

        # Format context blocks from retrieved scripts
        context_blocks: list[str] = []
        for i, doc in enumerate(retrieved, 1):
            context_blocks.append(
                f"[话术{i}] (citation_id: {doc['citation_id']}, "
                f"类别: {doc.get('category', '')})\n{doc['text']}"
            )
        context = "\n\n".join(context_blocks)

        # Format facts (numbers from node ④ — must copy, not calculate)
        facts_lines: list[str] = []
        if facts.get("surrender_value") is not None:
            facts_lines.append(f"- 应退金额: {facts['surrender_value']}元")
        if facts.get("total_premium") is not None:
            facts_lines.append(f"- 已交保费: {facts['total_premium']}元")
        if facts.get("stage"):
            facts_lines.append(f"- 退保阶段: {facts['stage']}")
        facts_block = "\n".join(facts_lines) if facts_lines else "（无具体数字信息）"

        must_say_block = "\n".join(f"- {item}" for item in must_say_items) if must_say_items else "（无特定要求）"

        prompt = (
            "你是一名保险合规客服，正在为退保用户生成通知文本。\n\n"
            "【严格规则】\n"
            "1. 只能依据下面提供的《合规话术库》生成内容，不得编造条款或数字。\n"
            "2. 涉及金额、天数、比例的数字必须与《事实信息》完全一致，不得自行计算或修改。\n"
            "3. 引用话术时标注 citation_id，格式：[citation_id]。\n"
            "4. 必须覆盖全部《必须提及事项》。\n"
            "5. 语气专业、温和，用简洁的中文。\n\n"
            f"【险种】{insurance_type}\n"
            f"【退保阶段】{stage}\n"
            f"【退保原因】{cancel_reason or '未说明'}\n\n"
            "【事实信息 — 以下数字只能复制，禁止计算】\n"
            f"{facts_block}\n\n"
            "【必须提及事项】\n"
            f"{must_say_block}\n\n"
            "【合规话术库】\n"
            f"{context}"
        )

        return prompt