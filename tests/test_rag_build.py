"""Task 4: RAG build script — TDD tests

``python -m rag.build [--force]`` — offline-only index builder.
Key rules: no --force → refuses to overwrite existing collection; --force → rebuilds.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rag.build import build_index, main
from rag.factory import build_docs, create_qa_pipeline


# ── test doubles ─────────────────────────────────────────────────────────────


def _fake_embeder():
    emb = MagicMock()
    emb.embed = AsyncMock(return_value=[[0.1, 0.2, 0.3, 0.4]])
    return emb


def _fake_store(has_collection=False, empty_search=False):
    store = MagicMock()
    store.has_collection.return_value = has_collection
    if empty_search:
        store.search.return_value = []
    else:
        store.search.return_value = [{"citation_id": "script_001", "score": 1.0}]
    return store


def _sample_data(tmp_path: Path) -> Path:
    """Create a small compliance scripts JSON file."""
    data = [
        {
            "id": "script_001",
            "category": "退保后果告知",
            "stage": "notice",
            "insurance_type": "重疾",
            "keywords": ["保障终止"],
            "content": "退保后本保单所有保障同时终止。",
            "citation": "script_001",
            "version": "v1.0",
        },
        {
            "id": "script_002",
            "category": "退保金额告知",
            "stage": "notice",
            "insurance_type": "医疗",
            "keywords": ["现金价值"],
            "content": "犹豫期后退保按现金价值退还。",
            "citation": "script_002",
            "version": "v1.0",
        },
    ]
    path = tmp_path / "test_scripts.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


# ── tests ───────────────────────────────────────────────────────────────────


class TestBuildIndex:
    """build_index: load JSON → embed → create → upsert → verify."""

    @pytest.mark.asyncio
    async def test_build_creates_collection_and_inserts(self, tmp_path):
        """Happy path: build creates collection, embeds, and inserts all docs."""
        data_path = _sample_data(tmp_path)
        store = _fake_store()
        emb = _fake_embeder()

        await build_index(data_path, store=store, embeder=emb, force=False)

        store.create_collection.assert_called_once()
        store.upsert.assert_called_once()
        # All 2 docs were inserted
        call_args = store.upsert.call_args
        docs_arg = call_args[0][1]  # positional: (collection_name, docs, embeddings)
        assert len(docs_arg) == 2

    @pytest.mark.asyncio
    async def test_build_refuses_overwrite_without_force(self, tmp_path):
        """Without --force, refuse to overwrite an existing collection."""
        data_path = _sample_data(tmp_path)
        store = _fake_store(has_collection=True)
        emb = _fake_embeder()

        with pytest.raises(SystemExit):
            await build_index(data_path, store=store, embeder=emb, force=False)

        store.create_collection.assert_not_called()

    @pytest.mark.asyncio
    async def test_build_force_overwrites_existing_collection(self, tmp_path):
        """With --force, drop old collection and rebuild."""
        data_path = _sample_data(tmp_path)
        store = _fake_store(has_collection=True)
        emb = _fake_embeder()

        await build_index(data_path, store=store, embeder=emb, force=True)

        store.drop_collection.assert_called_once()
        store.create_collection.assert_called_once()
        store.upsert.assert_called_once()

    @pytest.mark.asyncio
    async def test_build_rejects_missing_data_file(self, tmp_path):
        """Refuse to build if the data file doesn't exist."""
        data_path = tmp_path / "missing.json"
        store = _fake_store()
        emb = _fake_embeder()

        with pytest.raises(SystemExit):
            await build_index(data_path, store=store, embeder=emb, force=True)

    @pytest.mark.asyncio
    async def test_build_rejects_invalid_json(self, tmp_path):
        """Refuse to build if the data file is not valid JSON."""
        bad_path = tmp_path / "bad.json"
        bad_path.write_text("not json {{{", encoding="utf-8")
        store = _fake_store()
        emb = _fake_embeder()

        with pytest.raises(SystemExit):
            await build_index(bad_path, store=store, embeder=emb, force=True)

    @pytest.mark.asyncio
    async def test_build_rejects_non_list_json(self, tmp_path):
        """Refuse to build if JSON is not a list."""
        path = tmp_path / "obj.json"
        path.write_text('{"a": 1}', encoding="utf-8")
        store = _fake_store()
        emb = _fake_embeder()

        with pytest.raises(SystemExit):
            await build_index(path, store=store, embeder=emb, force=True)

    def test_main_accepts_force_flag(self, tmp_path):
        """CLI: python -m rag.build --force works."""
        data_path = _sample_data(tmp_path)
        store = _fake_store()
        emb = _fake_embeder()

        with patch("rag.build.VectorStore", return_value=store), \
             patch("rag.build.EmbeddingClient", return_value=emb), \
             patch("rag.build.DATA_PATH", data_path), \
             patch("sys.argv", ["rag.build", "--force"]):
            main()

        store.create_collection.assert_called_once()

    def test_main_default_no_force(self, tmp_path):
        """CLI without --force exits when collection exists."""
        data_path = _sample_data(tmp_path)
        store = _fake_store(has_collection=True)
        emb = _fake_embeder()

        with patch("rag.build.VectorStore", return_value=store), \
             patch("rag.build.EmbeddingClient", return_value=emb), \
             patch("rag.build.DATA_PATH", data_path), \
             patch("sys.argv", ["rag.build"]):
            with pytest.raises(SystemExit):
                main()


# ── factory tests ────────────────────────────────────────────────────────────


class TestBuildDocs:
    """build_docs: shared doc-schema builder used by builder.py and build.py."""

    def test_build_docs_matches_schema(self, tmp_path):
        """build_docs returns doc dicts matching the Milvus/retriever schema."""
        data_path = _sample_data(tmp_path)
        scripts = json.loads(data_path.read_text(encoding="utf-8"))

        docs, fallback = build_docs(scripts)

        assert len(docs) == 2
        for doc in docs:
            assert "text" in doc
            assert "citation_id" in doc
            assert "category" in doc
            assert "stage" in doc
            assert "insurance_type" in doc
            assert "version" in doc
            assert doc["version"] == "v1.0"

    def test_build_docs_fallback_doc_has_expected_keys(self, tmp_path):
        """Fallback doc includes text and citation_id."""
        data_path = _sample_data(tmp_path)
        scripts = json.loads(data_path.read_text(encoding="utf-8"))

        _, fallback = build_docs(scripts)

        assert "text" in fallback
        assert "citation_id" in fallback
        assert fallback["citation_id"] == "script_001"

    def test_build_docs_selects_fallback_by_stage(self, tmp_path):
        """When a script with stage='fallback' exists, it's selected as fallback."""
        data = [
            {
                "id": "s1", "category": "退保", "stage": "notice",
                "insurance_type": "重疾", "content": "退保后保障终止。",
                "citation": "script_001", "version": "v1.0",
            },
            {
                "id": "s2", "category": "兜底", "stage": "fallback",
                "insurance_type": "通用", "content": "客服将联系您。",
                "citation": "script_fallback_001", "version": "v1.0",
            },
        ]
        path = tmp_path / "with_fallback.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        scripts = json.loads(path.read_text(encoding="utf-8"))

        docs, fallback = build_docs(scripts)

        assert fallback["citation_id"] == "script_fallback_001"
        assert fallback["text"] == "客服将联系您。"
        assert len(docs) == 2

    def test_build_docs_defaults_version_to_v1(self, tmp_path):
        """When version field is missing from source, defaults to 'v1.0'."""
        data = [{
            "id": "s1", "category": "退保", "stage": "notice",
            "insurance_type": "重疾", "content": "test",
            "citation": "script_001",
        }]
        path = tmp_path / "no_version.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        scripts = json.loads(path.read_text(encoding="utf-8"))

        docs, _ = build_docs(scripts)
        assert docs[0]["version"] == "v1.0"