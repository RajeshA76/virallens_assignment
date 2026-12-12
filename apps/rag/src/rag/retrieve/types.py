from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DocRef:
    """A document version the caller (Express) says is current and ready for this user."""

    id: str
    version: int
    name: str


@dataclass
class Candidate:
    chunk_id: str
    document_id: str
    document_name: str
    version: int
    kind: str
    section_path: str
    page_start: int | None
    page_end: int | None
    content: str
    scores: dict[str, float] = field(default_factory=dict)
    ranks: dict[str, int] = field(default_factory=dict)
    # False for text the service writes itself (the overview's section outline): the model may read
    # it, but it is not document text, so it can never be shown to the user as a verified quote.
    citable: bool = True


# Shared FROM/WHERE: only chunks of the exact (document, version) pairs Express passed in, and only
# this user's. Old versions, processing/failed documents and other users' chunks are never read.
CANDIDATE_COLUMNS = """
    c.id::text AS chunk_id, c.document_id::text AS document_id, c.version, c.kind,
    c.section_path, c.page_start, c.page_end, c.content
"""
ALLOWED_CHUNKS = """
    FROM rag.chunks c
    JOIN unnest(%(doc_ids)s::uuid[], %(versions)s::int[]) AS allowed(document_id, version)
      ON allowed.document_id = c.document_id AND allowed.version = c.version
    WHERE c.user_id = %(user_id)s
"""


def scope_params(user_id: str, docs: list[DocRef]) -> dict:
    return {
        "user_id": user_id,
        "doc_ids": [d.id for d in docs],
        "versions": [d.version for d in docs],
    }


def row_to_candidate(row: dict, names: dict[str, str]) -> Candidate:
    fields = {k: row[k] for k in Candidate.__dataclass_fields__ if k in row}
    return Candidate(document_name=names.get(row["document_id"], ""), **fields)
