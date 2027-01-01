"""Task 2: RAG hybrid retriever — TDD tests

HybridRetriever: vector top-20 + BM25 top-20 → 0.8/0.2 weighted fusion → dedup → top_k.
BM25 index built once at __init__, not rebuilt per query.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rag.embeder import EmbeddingClient
from rag.retrievers import HybridRetriever
from rag.store import VectorStore


# ─── Helpers ────────────────────────────────────────────────────────────────


def _doc(citation_id: str, text: str, insurance_type: str = "重疾",
         category: str = "退保", stage: str = "notice",
         version: str = "v1") -> dict:
    """Create a compliance script dict matching the Milvus schema."""
    return {
        "text": text,
        "citation_id": citation_id,
        "category": category,
        "stage": stage,
        "insurance_type": insurance_type,
        "version": version,
    }


# 10 docs for BM25 corpus
CORPUS = [
    _doc("c001", "退保后本保单所有保障同时终止。重新投保需重新核保，可能因年龄、健康状况变化而加费或拒保。"),
    _doc("c002", "根据您的保单信息，您已交保费5000元，当前退保可退还现金价值3200元。犹豫期后退保按现金价值退还。"),
    _doc("c003", "办理退保需要以下材料：投保人有效身份证件、保险合同原件、银行账户信息。"),
    _doc("c004", "您的保单目前处于犹豫期内。犹豫期内退保可全额退还已交保费，仅扣除工本费。"),
    _doc("c005", "退保后重新投保医疗保险，新的等待期将重新计算。等待期内发生的医疗费用不在保障范围内。"),
    _doc("c006", "医疗保险退保后，已患疾病可能在新保单中被列为免责条款。", insurance_type="医疗"),
    _doc("c007", "意外险退保金额按未满期保费计算，已交保费按天数比例退还。", insurance_type="意外"),
    _doc("c008", "寿险保单现金价值逐年递增，前三年退保现金价值较低。", insurance_type="寿险"),
    _doc("c009", "年金险提前退保可能产生退保费用，具体以合同条款为准。", insurance_type="年金"),
    _doc("c010", "关于您咨询的退保事宜，客服人员将在工作时间内联系您。", category="兜底", stage="fallback"),
]

# Embeds: 8-dimensional fake vectors (一 doc 一向量，不同方向方便向量路区分)
EMBEDS = {
    "c001": [0.9, 0.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "c002": [0.8, 0.2, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "c003": [0.1, 0.9, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "c004": [0.1, 0.8, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    "c005": [0.0, 0.0, 0.9, 0.1, 0.0, 0.0, 0.0, 0.0],
    "c006": [0.0, 0.0, 0.8, 0.2, 0.0, 0.0, 0.0, 0.0],
    "c007": [0.0, 0.0, 0.0, 0.0, 0.9, 0.1, 0.0, 0.0],
    "c008": [0.0, 0.0, 0.0, 0.0, 0.8, 0.2, 0.0, 0.0],
    "c009": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.9, 0.1],
    "c010": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.8, 0.2],
}


def _mock_store(search_results=None):
    """Create a mock VectorStore that returns given search results."""
    store = MagicMock(spec=VectorStore)
    if search_results is None:
        search_results = []
    store.search.return_value = search_results
    return store


def _mock_embeder():
    """Create a mock EmbeddingClient that returns EMBEDS vectors."""
    embeder = MagicMock(spec=EmbeddingClient)

    def _embed(texts):
        result = []
        for t in texts:
            for cid, vec in EMBEDS.items():
                if CORPUS[int(cid[1:]) - 1]["text"][:6] in t:
                    result.append(vec)
                    break
            else:
                # default: similar to c001
                result.append(EMBEDS["c001"])
        return result

    embeder.embed = AsyncMock(side_effect=_embed)
    return embeder


# ─── Tests ──────────────────────────────────────────────────────────────────


class TestHybridRetriever:
    """HybridRetriever = vector top-20 + BM25 top-20 → fusion → top_k."""

    @pytest.fixture(autouse=True)
    def _patch_jieba(self):
        """Ensure jieba is available — no patching needed for real jieba."""
        yield

    @pytest.mark.asyncio
    async def test_retrieve_returns_results_for_matching_query(self):
        """Query about 退保 returns non-empty results from the corpus."""
        store = MagicMock(spec=VectorStore)
        store.search.return_value = [
            {"text": CORPUS[0]["text"], "citation_id": "c001",
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.85},
        ]
        embeder = _mock_embeder()

        retriever = HybridRetriever(store=store, docs=CORPUS, embeder=embeder)
        results = await retriever.retrieve("退保后保障会怎样")

        assert len(results) > 0
        # Each result is (doc_dict, fusion_score)
        doc, score = results[0]
        assert "text" in doc
        assert isinstance(score, float)

    @pytest.mark.asyncio
    async def test_bm25_index_built_once_at_init(self):
        """BM25 index is built at __init__ time, not rebuilt on each retrieve."""
        store = _mock_store([
            {"text": CORPUS[0]["text"], "citation_id": "c001",
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.9},
        ])
        embeder = _mock_embeder()

        retriever = HybridRetriever(store=store, docs=CORPUS, embeder=embeder)

        # Verify BM25 corpus was tokenized once
        assert retriever._bm25_corpus is not None
        assert retriever.bm25 is not None

        # Second retrieve should use the same index
        first_bm25 = retriever.bm25
        await retriever.retrieve("退保")
        assert retriever.bm25 is first_bm25  # Same object, not rebuilt

    @pytest.mark.asyncio
    async def test_retrieve_empty_corpus_returns_empty(self):
        """Empty corpus → retrieve returns empty list."""
        store = _mock_store([])
        embeder = _mock_embeder()

        retriever = HybridRetriever(store=store, docs=[], embeder=embeder)
        results = await retriever.retrieve("退保")

        assert results == []

    @pytest.mark.asyncio
    async def test_retrieve_dedup_merges_vector_and_bm25(self):
        """Docs that appear in both vector and BM25 results are deduplicated."""
        store = MagicMock(spec=VectorStore)
        store.search.return_value = [
            {"text": CORPUS[0]["text"], "citation_id": "c001",
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.95},
            {"text": CORPUS[1]["text"], "citation_id": "c002",
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.85},
        ]
        embeder = _mock_embeder()

        # Query that should hit the corpus via both paths
        retriever = HybridRetriever(store=store, docs=CORPUS, embeder=embeder)
        results = await retriever.retrieve("退保 保障 终止")

        # Should be deduped (no duplicate citation_ids)
        cids = [r[0]["citation_id"] for r in results]
        assert len(cids) == len(set(cids))

    @pytest.mark.asyncio
    async def test_retrieve_respects_top_k(self):
        """retrieve returns at most top_k results."""
        store = MagicMock(spec=VectorStore)
        store.search.return_value = [
            {"text": CORPUS[i]["text"], "citation_id": CORPUS[i]["citation_id"],
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.9 - i * 0.05}
            for i in range(8)
        ]
        embeder = _mock_embeder()

        retriever = HybridRetriever(store=store, docs=CORPUS, embeder=embeder, top_k=3)
        results = await retriever.retrieve("退保相关咨询")

        assert len(results) <= 3

    @pytest.mark.asyncio
    async def test_filter_expr_passed_to_vector_search(self):
        """filter_expr is forwarded to VectorStore.search."""
        store = MagicMock(spec=VectorStore)
        store.search.return_value = []
        embeder = _mock_embeder()

        retriever = HybridRetriever(store=store, docs=CORPUS, embeder=embeder)
        await retriever.retrieve("退保", filter_expr='insurance_type == "重疾"')

        # Verify the filter was passed through
        call_kwargs = store.search.call_args.kwargs
        assert call_kwargs.get("filter_expr") == 'insurance_type == "重疾"'

    @pytest.mark.asyncio
    async def test_retrieve_scores_are_normalized(self):
        """Fusion scores are in [0, 1] range after min-max normalization."""
        store = MagicMock(spec=VectorStore)
        store.search.return_value = [
            {"text": CORPUS[0]["text"], "citation_id": "c001",
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.99},
            {"text": CORPUS[1]["text"], "citation_id": "c002",
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.80},
        ]
        embeder = _mock_embeder()

        retriever = HybridRetriever(store=store, docs=CORPUS, embeder=embeder)
        results = await retriever.retrieve("退保 保障 终止 材料")

        for _, score in results:
            assert 0.0 <= score <= 1.0

    @pytest.mark.asyncio
    async def test_retrieve_returns_list_of_tuples(self):
        """retrieve returns List[Tuple[dict, float]] format."""
        store = MagicMock(spec=VectorStore)
        store.search.return_value = [
            {"text": CORPUS[0]["text"], "citation_id": "c001",
             "category": "退保", "stage": "notice",
             "insurance_type": "重疾", "version": "v1", "score": 0.88},
        ]
        embeder = _mock_embeder()

        retriever = HybridRetriever(store=store, docs=CORPUS, embeder=embeder)
        results = await retriever.retrieve("退保")

        assert isinstance(results, list)
        assert len(results) > 0
        assert isinstance(results[0], tuple)
        assert isinstance(results[0][0], dict)
        assert isinstance(results[0][1], float)