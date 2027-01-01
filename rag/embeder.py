"""EmbeddingClient — DashScope text-embedding wrapper.

Thin wrapper around ``dashscope.TextEmbedding``. Batch embedding only;
single-text use is a list of one.
"""
from __future__ import annotations

import dashscope


class EmbeddingClient:
    """DashScope text-embedding client (text-embedding-v3 by default).

    Usage::

        client = EmbeddingClient(api_key="sk-...")
        vectors = client.embed(["text1", "text2", "text3"])
        # vectors: list[list[float]], same order as input
    """

    def __init__(self, api_key: str, model: str = "text-embedding-v3"):
        self.api_key = api_key
        self.model = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts synchronously via DashScope.

        Returns a list of float vectors, same length and order as *texts*.
        Empty input returns empty list without calling DashScope.
        """
        if not texts:
            return []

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