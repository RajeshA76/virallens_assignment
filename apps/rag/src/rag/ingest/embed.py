"""Local embeddings (bootdev SemanticSearch.generate_embedding), loaded once per process."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from sentence_transformers import SentenceTransformer

from rag.config import get_settings, hf_cache_dir

# bge models are trained with this instruction on the query side only.
_BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


@lru_cache
def get_model() -> SentenceTransformer:
    return SentenceTransformer(get_settings().embed_model, cache_folder=hf_cache_dir())


def embed_passages(texts: list[str]) -> np.ndarray:
    if not texts:
        return np.zeros((0, get_settings().embed_dim), dtype=np.float32)
    return get_model().encode(
        texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False
    )


def embed_query(text: str) -> np.ndarray:
    if not text.strip():
        raise ValueError("Query must not be empty")
    prefix = _BGE_QUERY_PREFIX if "bge" in get_settings().embed_model.lower() else ""
    return get_model().encode(prefix + text, normalize_embeddings=True)
