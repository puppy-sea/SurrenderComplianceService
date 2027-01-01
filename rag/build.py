"""RAG build — offline index CLI (``python -m rag.build [--force]``).

Design (plan §Task 4):
- Load compliance_scripts.json → embed → create collection → upsert
- Without ``--force``, refuse to overwrite an existing collection
- With ``--force``, drop the old collection first
- Online path (QAAssembler) does NOT hold a rebuild method — rebuild is CLI-only
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from rag.embeder import EmbeddingClient
from rag.store import VectorStore

# Default data path — relative to project root
DATA_PATH: Path = Path(__file__).parent.parent / "data" / "compliance_scripts.json"

COLLECTION_NAME: str = "compliance_scripts"


async def build_index(data_path: Path, store: VectorStore | None = None,
                    embeder: EmbeddingClient | None = None,
                    force: bool = False) -> int:
    """Offline-only: load JSON → embed → create collection → upsert → verify.

    Args:
        data_path: Path to the compliance scripts JSON file.
        store: VectorStore instance (created fresh if None).
        embeder: EmbeddingClient instance (created fresh if None).
        force: If True, drop and recreate existing collection.

    Returns:
        Number of documents indexed.

    Raises:
        SystemExit: On validation errors (missing file, bad JSON, etc.).
    """
    # ── validation ──
    if not data_path.exists():
        print(f"Error: data file not found at {data_path}", file=sys.stderr)
        sys.exit(1)

    try:
        raw = data_path.read_text(encoding="utf-8")
        scripts = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"Error: invalid JSON in {data_path}: {exc}", file=sys.stderr)
        sys.exit(1)

    if not isinstance(scripts, list):
        print(f"Error: expected a JSON array, got {type(scripts).__name__}", file=sys.stderr)
        sys.exit(1)

    if not scripts:
        print("Error: empty scripts array — nothing to index", file=sys.stderr)
        sys.exit(1)

    # ── store / embeder ──
    if store is None:
        store = VectorStore()
    if embeder is None:
        embeder = EmbeddingClient(api_key="")

    # ── force gate ──
    if store.has_collection(COLLECTION_NAME):
        if not force:
            print(
                f"Collection '{COLLECTION_NAME}' already exists. "
                f"Use --force to rebuild.",
                file=sys.stderr,
            )
            sys.exit(1)
        print(f"Dropping existing collection '{COLLECTION_NAME}'...")
        store.drop_collection(COLLECTION_NAME)

    # ── embed ──
    texts = [s["content"] for s in scripts]
    print(f"Embedding {len(texts)} scripts...")
    embeddings = await embeder.embed(texts)
    dim = len(embeddings[0])

    # ── create + upsert ──
    print(f"Creating collection '{COLLECTION_NAME}' with dimension {dim}...")
    store.create_collection(COLLECTION_NAME, dim=dim)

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

    count = store.upsert(COLLECTION_NAME, docs, embeddings)
    print(f"Inserted {count} documents into '{COLLECTION_NAME}'.")

    # ── verify ──
    verify_results = store.search(
        COLLECTION_NAME,
        query_vector=embeddings[0],
        top_k=3,
    )
    if not verify_results:
        print("Error: verification search returned no results — index may be empty.",
              file=sys.stderr)
        sys.exit(1)

    print(f"Verification OK: found {len(verify_results)} results for top-k query.")
    print(f"Build complete: {count} documents indexed.")
    return count


def main() -> None:
    """CLI entry point: ``python -m rag.build [--force]``."""
    force = "--force" in sys.argv
    asyncio.run(build_index(DATA_PATH, force=force))