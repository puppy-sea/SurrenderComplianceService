"""RAG pipeline factory — single source of truth for QA pipeline assembly.

Both ``graph/builder.py`` (online path) and ``rag/build.py`` (offline index)
need the same doc schema, embedding client, fallback selection, and pipeline
components. Changing any of these in two places risks drift; this module is
the single call site.

Usage::

    from rag.factory import create_qa_pipeline

    retriever, assembler = create_qa_pipeline(api_key="sk-...")
"""
from __future__ import annotations

import json
from pathlib import Path

from rag.embeder import EmbeddingClient
from rag.qa import QAAssembler
from rag.retrievers import HybridRetriever
from rag.store import VectorStore

# Default data path — relative to project root
_DATA_PATH: Path = Path(__file__).parent.parent / "data" / "compliance_scripts.json"


def _load_scripts(data_path: Path | None = None) -> list[dict]:
    """Load compliance scripts JSON and return the raw list."""
    path = data_path or _DATA_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def build_docs(scripts: list[dict] | None = None,
               data_path: Path | None = None) -> tuple[list[dict], dict]:
    """Build doc dicts and fallback doc from script records.

    Args:
        scripts: Raw script list (loaded from *data_path* if None).
        data_path: Path to compliance_scripts.json (default: data/).

    Returns:
        (docs, fallback_doc) where *docs* is a list of dicts matching the
        Milvus/retriever schema and *fallback_doc* is the fallback template.
    """
    if scripts is None:
        scripts = _load_scripts(data_path)

    docs = [
        {
            "text": s["content"],
            "citation_id": s["citation"],
            "category": s.get("category", ""),
            "stage": s.get("stage", ""),
            "insurance_type": s.get("insurance_type", ""),
            "version": s.get("version", "v1.0"),
        }
        for s in scripts
    ]

    fallback = next((s for s in scripts if s.get("stage") == "fallback"), scripts[0])
    fallback_doc = {
        "text": fallback.get("content", ""),
        "citation_id": fallback.get("citation", "script_fallback_001"),
    }

    return docs, fallback_doc


def create_qa_pipeline(api_key: str,
                       data_path: Path | None = None,
                       ) -> tuple[HybridRetriever, QAAssembler]:
    """Create the RAG QA pipeline: HybridRetriever + QAAssembler.

    This is the single function both ``graph/builder.py`` and ``rag/build.py``
    call to avoid duplicating schema, model, and fallback logic.

    Args:
        api_key: DashScope API key for the embedding client.
        data_path: Optional override for compliance_scripts.json location.

    Returns:
        (retriever, assembler) ready for notice generation.
    """
    scripts = _load_scripts(data_path)
    docs, fallback_doc = build_docs(scripts)

    store = VectorStore()
    embeder = EmbeddingClient(api_key=api_key)

    retriever = HybridRetriever(store=store, docs=docs, embeder=embeder)
    assembler = QAAssembler(fallback_script=fallback_doc)

    return retriever, assembler