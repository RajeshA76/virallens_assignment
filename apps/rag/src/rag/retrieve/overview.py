"""Overview questions ("what is this document about?", "summarize this").

Similarity search looks for the one passage that answers a specific question; for a summary there
is no such passage. Instead, take each document's opening passages in reading order plus its
section outline, which is what a person skims to answer the same question.
"""

from __future__ import annotations

import re

from rag.db import connection
from rag.retrieve.types import ALLOWED_CHUNKS, CANDIDATE_COLUMNS, Candidate, DocRef, row_to_candidate, scope_params

_OVERVIEW = re.compile(
    r"\b(summari[sz]e|summary|overview|outline|tl;?dr|gist|main (points|topics|ideas)|key (points|terms|takeaways)"
    r"|what (is|are) (this|these|the) (document|doc|file|pdf|agreement|contract|policy|report)s?( all)? about"
    r"|what does (this|the) (document|doc|file|pdf|agreement|contract|policy|report) (say|cover|contain)"
    r"|describe (this|the) (document|doc|file|pdf|agreement|contract|policy|report))\b",
    re.IGNORECASE,
)


def is_overview_question(question: str) -> bool:
    return bool(_OVERVIEW.search(question))


_SQL = f"""
SELECT {CANDIDATE_COLUMNS}, c.chunk_index
{ALLOWED_CHUNKS}
ORDER BY c.document_id, c.chunk_index
"""


def overview_sources(user_id: str, docs: list[DocRef], limit: int) -> list[Candidate]:
    """Opening passages of each document (split evenly), each followed by an outline of the
    document's sections so the model knows what the rest covers."""
    if not docs:
        return []
    with connection() as conn:
        rows = conn.execute(_SQL, scope_params(user_id, docs)).fetchall()
    names = {d.id: d.name for d in docs}
    by_doc: dict[str, list[dict]] = {}
    for row in rows:
        by_doc.setdefault(row["document_id"], []).append(row)

    per_doc = max(1, limit // max(1, len(by_doc)))
    out: list[Candidate] = []
    for doc_rows in by_doc.values():
        for row in doc_rows[:per_doc]:
            cand = row_to_candidate(row, names)
            cand.scores["overview"] = 1.0
            out.append(cand)
        sections = []
        for row in doc_rows:
            if row["section_path"] and row["section_path"] not in sections:
                sections.append(row["section_path"])
        if sections:
            first = doc_rows[0]
            outline = row_to_candidate(first, names)
            outline.chunk_id = first["chunk_id"]
            outline.kind = "text"
            outline.section_path = "Outline"
            outline.page_start, outline.page_end = doc_rows[0]["page_start"], doc_rows[-1]["page_end"]
            outline.content = "Sections of this document: " + "; ".join(sections) + "."
            outline.scores["overview"] = 1.0
            outline.citable = False
            out.append(outline)
    return out[: limit + len(by_doc)]


def whole_documents(user_id: str, docs: list[DocRef], max_words: int) -> list[Candidate] | None:
    """Every passage of the documents in reading order, or None if together they exceed
    max_words (then the question has to be answered from retrieved passages)."""
    if not docs:
        return None
    with connection() as conn:
        rows = conn.execute(_SQL, scope_params(user_id, docs)).fetchall()
    if not rows or sum(len(r["content"].split()) for r in rows) > max_words:
        return None
    names = {d.id: d.name for d in docs}
    return [row_to_candidate(r, names) for r in rows]
