"""Retrieval quality evaluator measuring Precision@K, Hit@K, and Mean Reciprocal Rank (MRR)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass
class RetrievalEvalCase:
    query: str
    expected_substrings: list[str]


@dataclass
class RetrievalEvalReport:
    cases: int
    top_k: int
    hit_at_k: float
    precision_at_k: float
    mrr: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "cases": self.cases,
            "top_k": self.top_k,
            "hit_at_k": round(self.hit_at_k, 3),
            "precision_at_k": round(self.precision_at_k, 3),
            "mrr": round(self.mrr, 3),
        }


def evaluate_retrieval(
    cases: list[RetrievalEvalCase],
    search_fn: Callable[[str, int], list[dict]],
    top_k: int = 3,
    text_field: str = "content",
) -> RetrievalEvalReport:
    if not cases:
        return RetrievalEvalReport(cases=0, top_k=top_k, hit_at_k=0.0, precision_at_k=0.0, mrr=0.0)

    hits = 0
    prec_sum = 0.0
    rr_sum = 0.0

    for case in cases:
        results = search_fn(case.query, top_k)
        expected = [s.lower() for s in case.expected_substrings if s]
        matched_ranks: list[int] = []
        for rank, item in enumerate(results, start=1):
            body = str(item.get(text_field, "")).lower()
            if any(exp in body for exp in expected):
                matched_ranks.append(rank)
        if matched_ranks:
            hits += 1
            rr_sum += 1.0 / matched_ranks[0]
        denom = max(1, min(top_k, len(results)))
        prec_sum += len(matched_ranks) / float(denom)

    n = float(len(cases))
    return RetrievalEvalReport(
        cases=len(cases),
        top_k=top_k,
        hit_at_k=hits / n,
        precision_at_k=prec_sum / n,
        mrr=rr_sum / n,
    )
