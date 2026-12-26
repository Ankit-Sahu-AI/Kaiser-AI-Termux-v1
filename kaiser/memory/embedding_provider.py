"""Optional pluggable embedding provider interface + pure-Python vector cosine retriever."""

from __future__ import annotations

import json
import math
import urllib.request
from abc import ABC, abstractmethod


class EmbeddingProvider(ABC):
    """Abstract interface for optional neural/API embedding providers."""

    name: str = "base"

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return embedding vectors aligned with input texts."""


class OpenAICompatEmbeddingProvider(EmbeddingProvider):
    """Zero-dependency HTTP client for OpenAI-compatible /embeddings endpoints (e.g. Ollama, OpenAI)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: int = 15,
    ) -> None:
        self.name = f"openai_compat:{model}"
        self.url = base_url.rstrip("/") + "/embeddings"
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = json.dumps({"model": self.model, "input": texts}).encode("utf-8")
        req = urllib.request.Request(self.url, data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = sorted(data.get("data") or [], key=lambda x: int(x.get("index", 0)))
        return [list(map(float, item["embedding"])) for item in items]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class VectorIndex:
    """In-memory vector store populated lazily when an EmbeddingProvider is enabled."""

    def __init__(self, provider: EmbeddingProvider) -> None:
        self.provider = provider
        self._vectors: dict[str, list[float]] = {}

    def clear(self) -> None:
        self._vectors.clear()

    def add(self, doc_id: str, text: str) -> bool:
        try:
            vecs = self.provider.embed([text])
            if vecs:
                self._vectors[doc_id] = vecs[0]
                return True
        except Exception:
            pass
        return False

    def remove(self, doc_id: str) -> None:
        self._vectors.pop(doc_id, None)

    def search(self, query: str, top_k: int = 5, min_score: float = 0.1) -> list[tuple[str, float]]:
        if not self._vectors or not query.strip():
            return []
        try:
            q_vecs = self.provider.embed([query])
            if not q_vecs:
                return []
            q_vec = q_vecs[0]
        except Exception:
            return []
        scored: list[tuple[str, float]] = []
        for doc_id, d_vec in self._vectors.items():
            sim = cosine_similarity(q_vec, d_vec)
            if sim >= min_score:
                scored.append((doc_id, sim))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]
