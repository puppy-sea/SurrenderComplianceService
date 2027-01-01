"""EmbeddingClient — DashScope text-embedding wrapper.

Thin wrapper around ``dashscope.TextEmbedding``. Batch embedding only;
single-text use is a list of one.

Async API: ``embed()`` is async, wrapping the synchronous DashScope SDK
call in ``asyncio.to_thread`` to avoid blocking the event loop.
When DashScope is unavailable (no API key / client not initialized),
returns zero-placeholder vectors of dimension 1024 — safe for tests
and offline builds.
"""
from __future__ import annotations

import asyncio

import dashscope

# Placeholder dimension when DashScope is unavailable
_PLACEHOLDER_DIM: int = 1024


class EmbeddingClient:
    """DashScope text-embedding client (text-embedding-v3 by default).

    Usage::

        client = EmbeddingClient(api_key="sk-...")
        vectors = await client.embed(["text1", "text2", "text3"])
        # vectors: list[list[float]], same order as input
    """

    def __init__(self, api_key: str, model: str = "text-embedding-v3"):
        self.api_key = api_key
        self.model = model

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts asynchronously via DashScope.

        Wraps the synchronous ``dashscope.TextEmbedding.call`` in
        ``asyncio.to_thread`` to keep the event loop free.

        Returns a list of float vectors, same length and order as *texts*.
        Empty input returns empty list without calling DashScope.

        When *api_key* is empty (DashScope not initialized), returns
        zero-filled placeholder vectors — safe for offline builds and tests.
        """
        if not texts:
            return []

        if not self.api_key:
            return [[0.0] * _PLACEHOLDER_DIM for _ in texts]

        return await asyncio.to_thread(self._embed_sync, texts)

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        """Synchronous DashScope call — runs in a thread via asyncio.to_thread."""
        response = dashscope.TextEmbedding.call(
            model=self.model,
            input=texts,
            api_key=self.api_key,
            text_type="document",
        )
        if response.get("status_code") != 200:
            raise RuntimeError(
                f"DashScope embedding failed: code={response.get('status_code')} "
                f"message={response.get('message', 'unknown')}"
            )
        embeddings = response["output"]["embeddings"]
        return [e["embedding"] for e in embeddings]