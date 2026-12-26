"""Lightweight pure-Python TF-IDF cosine similarity index (zero external deps, Termux-friendly)."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "have", "has", "had", "not", "but", "you", "your", "our", "all", "can",
        "will", "into", "about", "what", "when", "where", "how", "why", "who",
        "hai", "hain", "tha", "thi", "kar", "karo", "krna", "kya", "mein", "aur",
        "se", "ko", "ki", "ka", "ke", "par", "bhi", "nahi", "ek", "ye", "wo",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9_+#]+", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    """Tokenize text into normalized lowercase terms excluding stopwords."""
    tokens = [t.lower() for t in _TOKEN_RE.findall(text or "")]
    return [t for t in tokens if len(t) >= 2 and t not in _STOPWORDS]


class SemanticIndex:
    """In-memory TF-IDF semantic retriever over arbitrary keyed documents."""

    def __init__(self) -> None:
        self._docs: dict[str, list[str]] = {}
        self._df: Counter[str] = Counter()
        self._tfidf: dict[str, dict[str, float]] = {}
        self._norms: dict[str, float] = {}
        self._dirty = False

    def clear(self) -> None:
        self._docs.clear()
        self._df.clear()
        self._tfidf.clear()
        self._norms.clear()
        self._dirty = False

    def add(self, doc_id: str, text: str) -> None:
        tokens = tokenize(text)
        if doc_id in self._docs:
            self.remove(doc_id)
        self._docs[doc_id] = tokens
        for term in set(tokens):
            self._df[term] += 1
        self._dirty = True

    def remove(self, doc_id: str) -> None:
        tokens = self._docs.pop(doc_id, None)
        if tokens is None:
            return
        for term in set(tokens):
            self._df[term] -= 1
            if self._df[term] <= 0:
                del self._df[term]
        self._tfidf.pop(doc_id, None)
        self._norms.pop(doc_id, None)
        self._dirty = True

    def rebuild(self) -> None:
        total_docs = len(self._docs)
        self._tfidf.clear()
        self._norms.clear()
        if total_docs == 0:
            self._dirty = False
            return

        for doc_id, tokens in self._docs.items():
            if not tokens:
                self._tfidf[doc_id] = {}
                self._norms[doc_id] = 0.0
                continue
            tf = Counter(tokens)
            vec: dict[str, float] = {}
            sq_sum = 0.0
            length = float(len(tokens))
            for term, count in tf.items():
                df = self._df.get(term, 1)
                idf = math.log((1.0 + total_docs) / (1.0 + df)) + 1.0
                weight = (count / length) * idf
                vec[term] = weight
                sq_sum += weight * weight
            self._tfidf[doc_id] = vec
            self._norms[doc_id] = math.sqrt(sq_sum)
        self._dirty = False

    def bulk_load(self, items: Iterable[tuple[str, str]]) -> None:
        self.clear()
        for doc_id, text in items:
            tokens = tokenize(text)
            self._docs[doc_id] = tokens
            for term in set(tokens):
                self._df[term] += 1
        self.rebuild()

    def search(self, query: str, top_k: int = 5, min_score: float = 0.05) -> list[tuple[str, float]]:
        if not self._docs:
            return []
        if self._dirty:
            self.rebuild()

        q_tokens = tokenize(query)
        if not q_tokens:
            return []

        total_docs = len(self._docs)
        q_tf = Counter(q_tokens)
        q_vec: dict[str, float] = {}
        q_sq = 0.0
        for term, count in q_tf.items():
            df = self._df.get(term, 0)
            if df == 0:
                continue
            idf = math.log((1.0 + total_docs) / (1.0 + df)) + 1.0
            w = (count / float(len(q_tokens))) * idf
            q_vec[term] = w
            q_sq += w * w

        q_norm = math.sqrt(q_sq)
        if q_norm == 0.0:
            return []

        scores: list[tuple[str, float]] = []
        for doc_id, d_vec in self._tfidf.items():
            d_norm = self._norms.get(doc_id, 0.0)
            if d_norm == 0.0:
                continue
            dot = sum(w * d_vec.get(term, 0.0) for term, w in q_vec.items())
            if dot <= 0.0:
                continue
            sim = dot / (q_norm * d_norm)
            if sim >= min_score:
                scores.append((doc_id, sim))

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores[:top_k]


def text_similarity(a: str, b: str) -> float:
    """Fast Jaccard similarity between normalized token sets for deduplication."""
    set_a = set(tokenize(a))
    set_b = set(tokenize(b))
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / float(len(set_a | set_b))
