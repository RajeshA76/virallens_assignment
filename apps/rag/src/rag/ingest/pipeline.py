"""Index and un-index documents owned by the Express API.

`index_document` parses, chunks and embeds one version of a document (slow, no transaction held),
then in one transaction replaces whatever chunks that document had. A document therefore only
ever has the chunks of one version in the index, and a reader sees either the old set or the new
set, never a mix. A stale job (older version than what's indexed) is rejected.

The file is read from a temp path and not kept: the original lives in Express's media folder.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import psycopg

from rag.config import get_settings
from rag.db import connection
from rag.ingest.chunk import Chunk, Element, chunk_elements
from rag.ingest.formats import SUPPORTED_SUFFIXES

log = logging.getLogger(__name__)

ParseFn = Callable[[Path], tuple[Iterable[Element], int]]


class IngestError(Exception):
    """The document can't be indexed (safe, user-facing message; no document content)."""


class DocumentGone(Exception):
    """No document row with this id belongs to this user: deleted while it was being processed,
    or never this user's."""


class StaleVersion(Exception):
    """A newer version of this document is already indexed."""


@dataclass
class IndexResult:
    document_id: str
    version: int
    chunk_count: int
    page_count: int | None


def _default_parse(path: Path) -> tuple[Iterable[Element], int]:
    from rag.ingest.parse import parse_document  # heavy import, only when actually parsing

    return parse_document(path)


def index_document(
    user_id: str,
    document_id: str,
    version: int,
    path: Path,
    parse_fn: ParseFn | None = None,
) -> IndexResult:
    from rag.ingest.embed import embed_passages

    s = get_settings()
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise IngestError("Unsupported file type")

    try:
        elements, page_count = (parse_fn or _default_parse)(path)
    except Exception as exc:
        log.warning("parse failed for document %s v%s: %s", document_id, version, type(exc).__name__)
        raise IngestError("The document could not be read") from exc
    chunks = chunk_elements(elements, s.chunk_max_words, s.chunk_overlap_sentences)
    if not chunks:
        raise IngestError("No text could be extracted from this document")
    vectors = embed_passages([c.embedding_text() for c in chunks])

    try:
        with connection() as conn:
            # Serialise jobs for the same document.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (document_id,))
            # The document must exist and belong to this user. Without this, a caller could attach
            # chunks to someone else's document id (the FK only proves the id exists). FOR SHARE
            # holds off a concurrent delete until the new chunks are committed.
            owned = conn.execute(
                "SELECT 1 FROM public.documents WHERE id = %s AND user_id = %s FOR SHARE",
                (document_id, user_id),
            ).fetchone()
            if owned is None:
                raise DocumentGone()
            row = conn.execute(
                "SELECT max(version) AS v FROM rag.chunks WHERE document_id = %s AND user_id = %s",
                (document_id, user_id),
            ).fetchone()
            if row["v"] is not None and row["v"] > version:
                raise StaleVersion()
            conn.execute(
                "DELETE FROM rag.chunks WHERE document_id = %s AND user_id = %s", (document_id, user_id)
            )
            _insert_chunks(conn, user_id, document_id, version, chunks, vectors)
    except psycopg.errors.ForeignKeyViolation as exc:
        raise DocumentGone() from exc

    return IndexResult(document_id, version, len(chunks), page_count)


def _insert_chunks(conn, user_id, document_id, version, chunks: list[Chunk], vectors) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO rag.chunks (document_id, user_id, version, chunk_index, kind,
                                       section_path, page_start, page_end, content, embedding)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [
                (document_id, user_id, version, c.index, c.kind, c.section_path,
                 c.page_start, c.page_end, c.content, vec)
                for c, vec in zip(chunks, vectors)
            ],
        )


def delete_index(user_id: str, document_id: str) -> int:
    """Remove every chunk/vector of a document. Returns the number of chunks deleted.

    Deleting the document in Express already cascades here; this is for clearing the index of a
    document that still exists (e.g. its new version failed to process)."""
    with connection() as conn:
        cur = conn.execute(
            "DELETE FROM rag.chunks WHERE document_id = %s AND user_id = %s",
            (document_id, user_id),
        )
        return cur.rowcount
