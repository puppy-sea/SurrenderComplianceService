"""Task 1: RAG embeder + store — TDD tests

Tests for EmbeddingClient (DashScope) and VectorStore (Milvus standalone).
All external calls are mocked — no real Milvus/DashScope needed.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pymilvus import MilvusClient

from rag.embeder import EmbeddingClient
from rag.store import VectorStore


# ─── EmbeddingClient ────────────────────────────────────────────────────────


class TestEmbeddingClient:
    """Tests for EmbeddingClient (DashScope text-embedding wrapper)."""

    @pytest.mark.asyncio
    async def test_embed_returns_correct_dimensions(self):
        """Embed a list of texts — returns vectors of expected count and dimension."""
        fake_embeddings = [
            [0.1] * 1024,
            [0.2] * 1024,
            [0.3] * 1024,
        ]

        with patch("dashscope.TextEmbedding.call", return_value={
            "status_code": 200,
            "output": {"embeddings": [
                {"embedding": fake_embeddings[0]},
                {"embedding": fake_embeddings[1]},
                {"embedding": fake_embeddings[2]},
            ]},
        }):
            client = EmbeddingClient(api_key="test-key")
            result = await client.embed(["text1", "text2", "text3"])

        assert len(result) == 3
        assert all(len(v) == 1024 for v in result)
        assert result[0] == fake_embeddings[0]

    @pytest.mark.asyncio
    async def test_embed_single_text_returns_one_vector(self):
        """Embed a single text — returns one vector."""
        with patch("dashscope.TextEmbedding.call", return_value={
            "status_code": 200,
            "output": {"embeddings": [{"embedding": [0.5] * 768}]},
        }):
            client = EmbeddingClient(api_key="test-key")
            result = await client.embed(["hello"])

        assert len(result) == 1
        assert len(result[0]) == 768

    @pytest.mark.asyncio
    async def test_embed_empty_list_returns_empty(self):
        """Embed empty list — returns empty list, no API call."""
        client = EmbeddingClient(api_key="test-key")
        with patch("dashscope.TextEmbedding.call") as mock_call:
            result = await client.embed([])
            mock_call.assert_not_called()

        assert result == []

    @pytest.mark.asyncio
    async def test_embed_uses_configured_model(self):
        """EmbeddingClient passes the configured model name to DashScope."""
        seen_kwargs = {}

        def _capture(**kwargs):
            seen_kwargs.update(kwargs)
            return {
                "status_code": 200,
                "output": {"embeddings": [{"embedding": [0.0] * 128}]},
            }

        with patch("dashscope.TextEmbedding.call", side_effect=_capture):
            client = EmbeddingClient(api_key="test-key", model="text-embedding-v4")
            await client.embed(["test"])

        assert seen_kwargs.get("model") == "text-embedding-v4"

    def test_empty_api_key_returns_placeholder_vectors(self):
        """When api_key is empty, returns zero placeholder vectors — no DashScope call."""
        client = EmbeddingClient(api_key="")
        # embed is async but placeholder path returns immediately (no await needed for sync check,
        # but it's still a coroutine)
        import asyncio
        result = asyncio.run(client.embed(["text1", "text2"]))
        assert len(result) == 2
        assert all(len(v) == 1024 for v in result)
        assert all(all(x == 0.0 for x in v) for v in result)


# ─── VectorStore ─────────────────────────────────────────────────────────────


class TestVectorStore:
    """Tests for VectorStore (Milvus standalone wrapper)."""

    def test_create_collection_delegates_to_milvus_client(self):
        """create_collection calls MilvusClient.create_collection with correct args."""
        mock_client = MagicMock(spec=MilvusClient)
        store = VectorStore(host="localhost", port=19530)
        store.client = mock_client

        store.create_collection(name="compliance_scripts", dim=1024)

        mock_client.create_collection.assert_called_once()
        call_kwargs = mock_client.create_collection.call_args.kwargs
        assert call_kwargs["collection_name"] == "compliance_scripts"
        assert call_kwargs["dimension"] == 1024

    def test_upsert_inserts_docs_with_vectors(self):
        """upsert builds rows from docs+embeddings and inserts into Milvus."""
        mock_client = MagicMock(spec=MilvusClient)
        mock_client.insert.return_value = {"insert_count": 2}
        store = VectorStore(host="localhost", port=19530)
        store.client = mock_client

        docs = [
            {"text": "doc one", "citation_id": "c001", "category": "退保",
             "stage": "notice", "insurance_type": "重疾", "version": "v1"},
            {"text": "doc two", "citation_id": "c002", "category": "犹豫期",
             "stage": "notice", "insurance_type": "医疗", "version": "v1"},
        ]
        embeddings = [[0.1, 0.2], [0.3, 0.4]]

        store.upsert("compliance_scripts", docs, embeddings)

        mock_client.insert.assert_called_once()
        rows = mock_client.insert.call_args.kwargs["data"]
        assert len(rows) == 2
        assert rows[0]["text"] == "doc one"
        assert rows[0]["citation_id"] == "c001"
        assert rows[0]["vector"] == [0.1, 0.2]

    def test_search_returns_results(self):
        """search returns list of dicts with scores from Milvus."""
        mock_client = MagicMock(spec=MilvusClient)
        mock_client.search.return_value = [[
            {
                "id": 1,
                "distance": 0.92,
                "entity": {
                    "text": "matched text",
                    "citation_id": "c001",
                    "category": "退保",
                    "stage": "notice",
                    "insurance_type": "重疾",
                    "version": "v1",
                },
            },
            {
                "id": 2,
                "distance": 0.85,
                "entity": {
                    "text": "another match",
                    "citation_id": "c002",
                    "category": "犹豫期",
                    "stage": "notice",
                    "insurance_type": "通用",
                    "version": "v1",
                },
            },
        ]]
        store = VectorStore(host="localhost", port=19530)
        store.client = mock_client

        results = store.search(
            collection_name="compliance_scripts",
            query_vector=[0.1, 0.2],
            top_k=5,
        )

        assert len(results) == 2
        assert results[0]["text"] == "matched text"
        assert results[0]["citation_id"] == "c001"
        assert results[0]["score"] == 0.92
        assert results[1]["score"] == 0.85

    def test_search_with_filter_expr(self):
        """search passes filter_expr through to Milvus."""
        mock_client = MagicMock(spec=MilvusClient)
        mock_client.search.return_value = [[]]
        store = VectorStore(host="localhost", port=19530)
        store.client = mock_client

        store.search(
            collection_name="compliance_scripts",
            query_vector=[0.1, 0.2],
            top_k=10,
            filter_expr='insurance_type == "重疾"',
        )

        mock_client.search.assert_called_once()
        call_kwargs = mock_client.search.call_args.kwargs
        assert call_kwargs["filter"] == 'insurance_type == "重疾"'
        assert call_kwargs["limit"] == 10

    def test_search_empty_results(self):
        """search returns empty list when Milvus finds nothing."""
        mock_client = MagicMock(spec=MilvusClient)
        mock_client.search.return_value = [[]]
        store = VectorStore(host="localhost", port=19530)
        store.client = mock_client

        results = store.search("compliance_scripts", [0.5] * 10, top_k=3)
        assert results == []

    def test_store_uses_settings_defaults(self):
        """VectorStore reads host/port from settings by default."""
        store = VectorStore()
        assert store.host == "localhost"
        assert store.port == 19530

    def test_store_accepts_explicit_host_port(self):
        """VectorStore accepts explicit host/port overrides."""
        store = VectorStore(host="milvus.internal", port=19531)
        assert store.host == "milvus.internal"
        assert store.port == 19531

    def test_store_has_collection_check(self):
        """VectorStore.has_collection delegates to MilvusClient."""
        mock_client = MagicMock(spec=MilvusClient)
        mock_client.has_collection.return_value = True
        store = VectorStore(host="localhost", port=19530)
        store.client = mock_client

        assert store.has_collection("compliance_scripts") is True
        mock_client.has_collection.assert_called_with("compliance_scripts")

    def test_drop_collection_delegates(self):
        """drop_collection calls MilvusClient.drop_collection."""
        mock_client = MagicMock(spec=MilvusClient)
        store = VectorStore(host="localhost", port=19530)
        store.client = mock_client

        store.drop_collection("old_collection")
        mock_client.drop_collection.assert_called_with("old_collection")