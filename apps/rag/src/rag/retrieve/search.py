"""Full retrieval: keyword + vector -> RRF (bootdev) -> cross-encoder."""

from __future__ import annotations

from rag.config import get_settings
from rag.retrieve.hybrid import rrf_fuse
from rag.retrieve.keyword import keyword_search
from rag.retrieve.rerank import rerank
from rag.retrieve.types import Candidate, DocRef
from rag.retrieve.vector import vector_search


def search(user_id: str, query: str, docs: list[DocRef], limit: int | None = None) -> list[Candidate]:
    s = get_settings()
    limit = limit or s.context_k
    kw = keyword_search(user_id, query, docs, s.candidate_k)
    vec = vector_search(user_id, query, docs, s.candidate_k)
    fused = rrf_fuse(kw, vec, k=s.rrf_k, limit=s.rerank_k)
    return rerank(query, fused, limit)
