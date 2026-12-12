"""Vector search with pgvector (replaces bootdev's Python loop over cosine_similarity)."""

from rag.db import connection
from rag.ingest.embed import embed_query
from rag.retrieve.types import (ALLOWED_CHUNKS, CANDIDATE_COLUMNS, Candidate, DocRef,
                                row_to_candidate, scope_params)

_SQL = f"""
SELECT {CANDIDATE_COLUMNS}, 1 - (c.embedding <=> %(qvec)s) AS score
{ALLOWED_CHUNKS}
ORDER BY c.embedding <=> %(qvec)s
LIMIT %(limit)s
"""


def vector_search(user_id: str, query: str, docs: list[DocRef], limit: int) -> list[Candidate]:
    if not docs:
        return []
    qvec = embed_query(query)
    with connection() as conn:
        # The HNSW index is shared by all users; without iterative scan, filtering after the
        # index walk can return fewer than `limit` rows.
        conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        rows = conn.execute(
            _SQL, {**scope_params(user_id, docs), "qvec": qvec, "limit": limit}
        ).fetchall()
    names = {d.id: d.name for d in docs}
    results = []
    for rank, row in enumerate(rows, start=1):
        cand = row_to_candidate(row, names)
        cand.scores["vector"] = float(row["score"])
        cand.ranks["vector"] = rank
        results.append(cand)
    return results
