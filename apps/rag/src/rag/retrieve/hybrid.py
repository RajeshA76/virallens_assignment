"""Hybrid fusion, ported from bootdev's HybridSearch (rrf_search / weighted_search)."""

from __future__ import annotations

from rag.retrieve.types import Candidate


def rrf(rank: int | None, k: int) -> float:
    """Reciprocal rank fusion term (bootdev's `rff`): 0 when the retriever didn't return it."""
    if not rank:
        return 0.0
    return 1 / (k + rank)


def normalize(scores: list[float]) -> list[float]:
    """Min-max normalisation, unchanged from bootdev."""
    if not scores:
        return []
    lo, hi = min(scores), max(scores)
    if hi == lo:
        return [1.0] * len(scores)
    return [(s - lo) / (hi - lo) for s in scores]


def _merge(*result_lists: list[Candidate]) -> dict[str, Candidate]:
    combined: dict[str, Candidate] = {}
    for results in result_lists:
        for cand in results:
            if cand.chunk_id in combined:
                combined[cand.chunk_id].scores.update(cand.scores)
                combined[cand.chunk_id].ranks.update(cand.ranks)
            else:
                combined[cand.chunk_id] = cand
    return combined


def rrf_fuse(keyword: list[Candidate], vector: list[Candidate], k: int, limit: int) -> list[Candidate]:
    combined = _merge(keyword, vector)
    for cand in combined.values():
        cand.scores["rrf"] = rrf(cand.ranks.get("keyword"), k) + rrf(cand.ranks.get("vector"), k)
    return sorted(combined.values(), key=lambda c: c.scores["rrf"], reverse=True)[:limit]


def weighted_fuse(
    keyword: list[Candidate], vector: list[Candidate], alpha: float, limit: int
) -> list[Candidate]:
    """bootdev's hybrid_score: alpha * keyword + (1 - alpha) * semantic, on normalised scores."""
    for results, name in ((keyword, "keyword"), (vector, "vector")):
        for cand, norm in zip(results, normalize([c.scores[name] for c in results])):
            cand.scores[f"{name}_norm"] = norm
    combined = _merge(keyword, vector)
    for cand in combined.values():
        cand.scores["weighted"] = alpha * cand.scores.get("keyword_norm", 0.0) + (
            1 - alpha
        ) * cand.scores.get("vector_norm", 0.0)
    return sorted(combined.values(), key=lambda c: c.scores["weighted"], reverse=True)[:limit]
