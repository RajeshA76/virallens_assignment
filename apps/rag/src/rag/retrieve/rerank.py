"""Cross-encoder reranking (replaces bootdev's per-document LLM reranking: local, fast, and no
document text sent to a provider just to sort results)."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import torch
from sentence_transformers import CrossEncoder

from rag.config import get_settings, hf_cache_dir
from rag.ingest.chunk import retrieval_text, table_to_text
from rag.retrieve.types import Candidate


@lru_cache
def get_reranker() -> CrossEncoder:
    return CrossEncoder(get_settings().rerank_model, cache_folder=hf_cache_dir())


def _passages(c: Candidate) -> list[str]:
    """Texts to score for one candidate. A table is scored row by row (best row wins): one
    relevant row in a big table would otherwise be diluted by all the others."""
    if c.kind != "table":
        return [retrieval_text(c.kind, c.section_path, c.content)]
    rows = [r for r in table_to_text(c.content).splitlines() if r.strip()]
    prefix = f"{c.section_path}\n" if c.section_path else ""
    return [prefix + r for r in rows] or [retrieval_text(c.kind, c.section_path, c.content)]


def rerank(query: str, candidates: list[Candidate], limit: int) -> list[Candidate]:
    if not candidates:
        return []
    owners: list[int] = []
    pairs: list[tuple[str, str]] = []
    for i, c in enumerate(candidates):
        for passage in _passages(c):
            owners.append(i)
            pairs.append((query, passage))
    # Explicit sigmoid: relevance probabilities in 0..1, so a fixed refusal threshold means
    # the same thing whatever the model's default activation is.
    scores = np.asarray(
        get_reranker().predict(pairs, activation_fn=torch.nn.Sigmoid(), show_progress_bar=False),
        dtype=np.float64,
    )
    best = [0.0] * len(candidates)
    for i, score in zip(owners, scores):
        best[i] = max(best[i], float(score))
    for c, score in zip(candidates, best):
        c.scores["rerank"] = score
    return sorted(candidates, key=lambda c: c.scores["rerank"], reverse=True)[:limit]
