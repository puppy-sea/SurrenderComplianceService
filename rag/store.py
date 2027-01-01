"""VectorStore — Milvus standalone wrapper for compliance scripts.

Uses ``pymilvus.MilvusClient`` connected to settings.milvus_host:settings.milvus_port.
Collection schema: {text, citation_id, category, stage, insurance_type, version}.
"""
from __future__ import annotations

from pymilvus import MilvusClient

from settings import settings

# Fields returned by search/query (matching compliance_scripts schema).
_OUTPUT_FIELDS: list[str] = [
    "text",
    "citation_id",
    "category",
    "stage",
    "insurance_type",
    "version",
]


class VectorStore:
    """Milvus standalone vector store, one collection per compliance domain.

    Usage::

        store = VectorStore()
        store.create_collection("compliance_scripts", dim=1024)
        store.upsert("compliance_scripts", docs, embeddings)
        hits = store.search("compliance_scripts", query_vec, top_k=5,
                            filter_expr='insurance_type == "重疾"')
    """

    def __init__(self, host: str | None = None, port: int | None = None):
        self.host = host if host is not None else settings.milvus_host
        self.port = port if port is not None else settings.milvus_port
        self.uri = f"http://{self.host}:{self.port}"
        self._client: MilvusClient | None = None

    @property
    def client(self) -> MilvusClient:
        """Lazy-initialised MilvusClient — connects on first access.

        Tests can inject a mock by assigning ``store.client = mock_client``
        before any method is called.
        """
        if self._client is None:
            self._client = MilvusClient(uri=self.uri)
        return self._client

    @client.setter
    def client(self, value: MilvusClient) -> None:
        self._client = value

    # ── collection lifecycle ──

    def create_collection(self, name: str, dim: int) -> None:
        """Create a new collection with COSINE metric.

        Raises if the collection already exists (MilvusClient default).
        """
        self.client.create_collection(
            collection_name=name,
            dimension=dim,
            metric_type="COSINE",
            auto_id=True,
        )

    def has_collection(self, name: str) -> bool:
        """Check if a collection exists."""
        return self.client.has_collection(name)

    def drop_collection(self, name: str) -> None:
        """Drop a collection (idempotent — no-op if missing)."""
        self.client.drop_collection(name)

    # ── data ops ──

    def upsert(self, collection_name: str,
               docs: list[dict], embeddings: list[list[float]]) -> int:
        """Insert documents with vectors into the collection.

        *docs* must each contain keys matching the schema:
        {text, citation_id, category, stage, insurance_type, version}.
        *embeddings* must be the same length as *docs*.

        Returns the number of rows inserted.
        """
        if len(docs) != len(embeddings):
            raise ValueError(
                f"docs and embeddings must have the same length: "
                f"{len(docs)} vs {len(embeddings)}"
            )
        rows: list[dict] = []
        for doc, vec in zip(docs, embeddings):
            rows.append({
                "vector": vec,
                "text": doc["text"],
                "citation_id": doc.get("citation_id", ""),
                "category": doc.get("category", ""),
                "stage": doc.get("stage", ""),
                "insurance_type": doc.get("insurance_type", ""),
                "version": doc.get("version", "v1"),
            })
        result = self.client.insert(collection_name=collection_name, data=rows)
        return result.get("insert_count", len(rows))

    def search(self, collection_name: str, query_vector: list[float],
               top_k: int = 5, filter_expr: str | None = None
               ) -> list[dict]:
        """Cosine similarity search, returning the top-k matching rows.

        Each result dict has the schema fields plus a ``score`` key
        (the raw COSINE distance from Milvus).

        Returns empty list when no results are found.
        """
        search_params: dict = {
            "collection_name": collection_name,
            "data": [query_vector],
            "limit": top_k,
            "output_fields": _OUTPUT_FIELDS,
        }
        if filter_expr is not None:
            search_params["filter"] = filter_expr

        raw = self.client.search(**search_params)
        if not raw or not raw[0]:
            return []

        results: list[dict] = []
        for hit in raw[0]:
            entity = hit["entity"]
            results.append({
                "text": entity.get("text", ""),
                "citation_id": entity.get("citation_id", ""),
                "category": entity.get("category", ""),
                "stage": entity.get("stage", ""),
                "insurance_type": entity.get("insurance_type", ""),
                "version": entity.get("version", ""),
                "score": float(hit["distance"]),
            })
        return results