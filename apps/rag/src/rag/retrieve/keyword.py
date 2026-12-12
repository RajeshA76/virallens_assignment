"""Keyword search with Postgres full-text search.

Replaces bootdev's pickled InvertedIndex + BM25: the index lives next to the chunks, so scoping
to a user's current documents and deleting a document need no rebuild. Like bootdev's
bm25_search, a chunk matches if it contains ANY query term (OR) and ranks higher the more it covers.
"""

from rag.db import connection
from rag.retrieve.types import (ALLOWED_CHUNKS, CANDIDATE_COLUMNS, Candidate, DocRef,
                                row_to_candidate, scope_params)

_SQL = f"""
SELECT {CANDIDATE_COLUMNS}, ts_rank_cd(c.tsv, %(tsq)s::tsquery, 32) AS score
{ALLOWED_CHUNKS}
  AND c.tsv @@ %(tsq)s::tsquery
ORDER BY score DESC
LIMIT %(limit)s
"""


def keyword_search(user_id: str, query: str, docs: list[DocRef], limit: int) -> list[Candidate]:
    if not docs:
        return []
    with connection() as conn:
        # plainto_tsquery stems and drops stopwords ('a' & 'b'); turn AND into OR like BM25.
        tsq = conn.execute(
            "SELECT replace(plainto_tsquery('english', %s)::text, ' & ', ' | ') AS tsq", (query,)
        ).fetchone()["tsq"]
        if not tsq:  # query was only stopwords/punctuation
            return []
        rows = conn.execute(
            _SQL, {**scope_params(user_id, docs), "tsq": tsq, "limit": limit}
        ).fetchall()
    names = {d.id: d.name for d in docs}
    results = []
    for rank, row in enumerate(rows, start=1):
        cand = row_to_candidate(row, names)
        cand.scores["keyword"] = float(row["score"])
        cand.ranks["keyword"] = rank
        results.append(cand)
    return results
