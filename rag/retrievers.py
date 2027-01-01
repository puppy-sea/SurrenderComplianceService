"""HybridRetriever — vector + BM25 dual-recall fusion.

Port of RAG-JMU retrievers.py with the critical fix: BM25 index is built
once at __init__, NOT rebuilt on every query.

Fusion formula: 0.8 * norm(vector_score) + 0.2 * norm(bm25_score),
with dedup by citation_id and final top_k cutoff.
"""
from __future__ import annotations

import re

import jieba
from rank_bm25 import BM25Okapi

from rag.embeder import EmbeddingClient
from rag.store import VectorStore

# ── constants ────────────────────────────────────────────────────────────────

VECTOR_CANDIDATE_K: int = 20
DEFAULT_TOP_K: int = 5
ALPHA: float = 0.8  # vector weight; BM25 weight = 1 - alpha (0.2)

# Stopwords: question words, particles, etc. that carry no domain semantics
STOPWORDS: frozenset[str] = frozenset(
    "什么 怎么 怎样 如何 哪些 哪个 多少 几个 几天 几年 是否 能否 可以 能不能 可不可以 请问 一下 "
    "这个 那个 这些 那些 这里 那里 时候 以及 如果 因为 所以 但是 然后 而且 并且 或者 还是 "
    "关于 对于 根据 由于 为了 通过 按照 依据 包括 我们 你们 他们 她们 自己 大家 别人 "
    "需要 进行 应该 必须 有没有 是不是 要不要 怎么办".split()
)

PUNCT_ONLY_RE = re.compile(r"[\W_]+", re.UNICODE)

# ── helpers ──────────────────────────────────────────────────────────────────


def tokenize(text: str) -> list[str]:
    """Jieba tokenize, dropping stopwords, single chars, and pure punctuation."""
    return [
        w for w in jieba.lcut(text)
        if len(w) > 1
        and w not in STOPWORDS
        and not PUNCT_ONLY_RE.fullmatch(w)
    ]


def _doc_key(doc: dict) -> str:
    """Unique key for dedup: citation_id."""
    return doc.get("citation_id", "")


def min_max_normalize(scores: list[float]) -> list[float]:
    """Linear min-max normalisation to [0, 1]. All-same → 1.0 for each."""
    lo, hi = min(scores), max(scores)
    if hi - lo < 1e-12:
        return [1.0] * len(scores)
    return [(s - lo) / (hi - lo) for s in scores]


# ── retriever ────────────────────────────────────────────────────────────────


class HybridRetriever:
    """Vector (Milvus COSINE, top 20) + BM25 (keyword, top 20) → fusion.

    BM25 index is built once at init from *docs* and never rebuilt.
    """

    def __init__(self, store: VectorStore, docs: list[dict],
                 embeder: EmbeddingClient | None = None,
                 top_k: int = DEFAULT_TOP_K,
                 alpha: float = ALPHA,
                 candidate_k: int = VECTOR_CANDIDATE_K):
        self.store = store
        self.embeder = embeder
        self.top_k = top_k
        self.alpha = alpha
        self.candidate_k = candidate_k

        # Build BM25 index once (RAG-JMU bug fix: NOT per query)
        self._bm25_corpus: list[list[str]] = [tokenize(d["text"]) for d in docs]
        self.bm25: BM25Okapi | None = (
            BM25Okapi(self._bm25_corpus) if self._bm25_corpus else None
        )

        # Keep doc refs for BM25 lookup
        self._docs: list[dict] = docs

    # ── search paths ──

    async def _search_vector(self, query: str, filter_expr: str | None = None
                            ) -> list[tuple[dict, float]]:
        """Vector search via Milvus (top candidate_k by COSINE)."""
        if self.embeder is None:
            return []

        query_vec = (await self.embeder.embed([query]))[0]
        search_kwargs: dict = {
            "collection_name": "compliance_scripts",
            "query_vector": query_vec,
            "top_k": self.candidate_k,
        }
        if filter_expr is not None:
            search_kwargs["filter_expr"] = filter_expr

        raw = self.store.search(**search_kwargs)
        return [(item, item.get("score", 0.0)) for item in raw]

    def _search_bm25(self, query: str) -> list[tuple[dict, float]]:
        """BM25 keyword search over the pre-built index."""
        if self.bm25 is None or not self._docs:
            return []

        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        query_set = set(query_tokens)
        scores = self.bm25.get_scores(query_tokens)

        hits: list[tuple[dict, float]] = []
        for idx, doc in enumerate(self._docs):
            score = float(scores[idx])
            tokens_set = set(self._bm25_corpus[idx])
            if not query_set:
                continue
            coverage = len(query_set & tokens_set) / len(query_set)
            if coverage < 0.3:  # relaxed from RAG-JMU's 0.5 for shorter texts
                continue
            hits.append((doc, score * coverage))

        hits.sort(key=lambda item: item[1], reverse=True)
        return hits[:self.candidate_k]

    # ── fusion ──

    async def retrieve(self, query: str, filter_expr: str | None = None,
                 top_k: int | None = None) -> list[tuple[dict, float]]:
        """Dual-recall → normalise → weighted fuse → dedup → top_k.

        Returns a list of ``(doc_dict, fusion_score)`` tuples sorted
        by fusion score descending.
        """
        if top_k is None:
            top_k = self.top_k

        vec_hits = await self._search_vector(query, filter_expr=filter_expr)
        kw_hits = self._search_bm25(query)

        if not vec_hits and not kw_hits:
            return []

        # Merge with normalised scores per path
        merged: dict[str, dict] = {}
        self._merge(merged, vec_hits, "vec")
        self._merge(merged, kw_hits, "kw")

        # Weighted fusion
        ranked = sorted(
            merged.values(),
            key=lambda item: self.alpha * item["vec"]
            + (1 - self.alpha) * item["kw"],
            reverse=True,
        )
        return [(item["doc"], item["vec"] * self.alpha + item["kw"] * (1 - self.alpha))
                for item in ranked[:top_k]]

    @staticmethod
    def _merge(merged: dict, hits: list[tuple[dict, float]], field: str) -> None:
        """Normalise a single path's scores and merge into *merged* by citation_id."""
        if not hits:
            return
        norms = min_max_normalize([s for _, s in hits])
        for (doc, _), norm in zip(hits, norms):
            key = _doc_key(doc)
            if key not in merged:
                merged[key] = {"doc": doc, "vec": 0.0, "kw": 0.0}
            merged[key][field] = norm