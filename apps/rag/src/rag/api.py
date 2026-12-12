"""RAG HTTP API (FastAPI): an internal service called only by the Express API.

Run:  uv run rag-api          (or: uv run uvicorn rag.api:app --port 8001 --reload)

Express owns documents (metadata row + original file in its media folder). This service owns
only the derived index: chunks and vectors in the `rag` schema, each linked to its document
row with ON DELETE CASCADE.

Every request carries:
  X-Service-Token: <shared secret>   proves the caller is our Express API
  X-User-Id:       <user id>         every read/write is scoped to this user in SQL

Endpoints
  GET    /health
  PUT    /index/{document_id}   multipart: file, version  -> parse, chunk, embed, replace index
  DELETE /index/{document_id}   remove the document's chunks/vectors
  POST   /search                {query, documents:[{id,version,name}], limit?}  no LLM
  POST   /ask                   {question, documents:[{id,version,name}]}       answer + citations
  POST   /parse                 multipart: file -> chunk preview, nothing stored (dev only)

`documents` is the list of document versions Express says are current and ready for this user:
nothing outside it is ever searched.

Errors use the monorepo's ApiError shape {"error": {"code", "message"}}; 500s never include
internals or document content.
"""

from __future__ import annotations

import hmac
import logging
import tempfile
import uuid
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Annotated, Iterator

from fastapi import Depends, FastAPI, File, Form, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from rag.config import get_settings
from rag.generate.llm import LLMNotConfigured, LLMUnavailable
from rag.ingest.formats import SUPPORTED_SUFFIXES
from rag.ingest.pipeline import (DocumentGone, IngestError, StaleVersion, delete_index,
                                 index_document)
from rag.retrieve.types import DocRef

log = logging.getLogger("rag.api")

MAX_UPLOAD_BYTES = 100 * 1024 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from rag.db import init_db

    if get_settings().env == "production" and not get_settings().service_token:
        raise RuntimeError("SERVICE_TOKEN must be set in production")
    init_db()
    yield


app = FastAPI(title="rag", lifespan=lifespan)


# --- errors ------------------------------------------------------------------------------------


class HttpError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


@app.exception_handler(HttpError)
async def _http_error(_req: Request, exc: HttpError):
    return _error(exc.status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def _validation_error(_req: Request, exc: RequestValidationError):
    fields = ", ".join(".".join(str(p) for p in e["loc"][1:]) or "body" for e in exc.errors())
    return _error(400, "validation_error", f"Invalid request: {fields}")


@app.exception_handler(Exception)
async def _unhandled(_req: Request, exc: Exception):
    log.error("unhandled error: %s", type(exc).__name__)  # no message: it may contain content
    return _error(500, "internal_error", "Internal server error")


# --- caller identity ---------------------------------------------------------------------------


def current_user(
    x_user_id: Annotated[str | None, Header()] = None,
    x_service_token: Annotated[str | None, Header()] = None,
) -> str:
    expected = get_settings().service_token
    if expected and not (x_service_token and hmac.compare_digest(x_service_token, expected)):
        raise HttpError(401, "unauthorized", "Invalid service token")
    if not x_user_id or len(x_user_id) > 200:
        raise HttpError(401, "unauthorized", "Missing X-User-Id")
    return x_user_id


User = Annotated[str, Depends(current_user)]


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HttpError(400, "validation_error", "Invalid document id") from None


@contextmanager
def _saved_upload(file: UploadFile) -> Iterator[Path]:
    """Spool an upload to a temp file that is always deleted."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise HttpError(415, "unsupported_file", "Unsupported file type")
    with tempfile.TemporaryDirectory(prefix="rag-upload-") as tmp:
        path = Path(tmp) / f"upload{suffix}"
        size = 0
        with path.open("wb") as out:
            while block := file.file.read(1 << 20):
                size += len(block)
                if size > MAX_UPLOAD_BYTES:
                    raise HttpError(413, "file_too_large", "File is too large")
                out.write(block)
        yield path


class DocRefIn(BaseModel):
    id: str
    version: int = Field(ge=1)
    name: str = Field(default="", max_length=300)


def _doc_refs(docs: list[DocRefIn]) -> list[DocRef]:
    return [DocRef(_uuid(d.id), d.version, d.name) for d in docs]


# --- endpoints ---------------------------------------------------------------------------------
# Sync `def` handlers run in FastAPI's threadpool, so slow parsing/embedding doesn't block.


@app.get("/health")
def health():
    return {"status": "ok"}


@app.put("/index/{document_id}")
def put_index(
    user_id: User,
    document_id: str,
    file: Annotated[UploadFile, File()],
    version: Annotated[int, Form(ge=1)],
):
    doc_id = _uuid(document_id)
    with _saved_upload(file) as path:
        try:
            result = index_document(user_id, doc_id, version, path)
        except IngestError as exc:
            raise HttpError(422, "ingest_failed", str(exc)) from None
        except StaleVersion:
            raise HttpError(409, "stale_version", "A newer version is already indexed") from None
        except DocumentGone:
            raise HttpError(404, "document_not_found", "Document no longer exists") from None
    return result.__dict__


@app.delete("/index/{document_id}")
def remove_index(user_id: User, document_id: str):
    return {"deleted_chunks": delete_index(user_id, _uuid(document_id))}


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    documents: list[DocRefIn] = Field(max_length=1000)
    limit: int = Field(default=5, ge=1, le=20)


@app.post("/search")
def search_chunks(user_id: User, body: SearchRequest):
    from rag.retrieve.search import search

    results = search(user_id, body.query, _doc_refs(body.documents), limit=body.limit)
    return {
        "results": [
            {
                "chunk_id": c.chunk_id,
                "document_id": c.document_id,
                "document_name": c.document_name,
                "version": c.version,
                "kind": c.kind,
                "section_path": c.section_path,
                "page_start": c.page_start,
                "page_end": c.page_end,
                "content": c.content,
                "scores": {k: round(v, 4) for k, v in c.scores.items()},
            }
            for c in results
        ]
    }


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    documents: list[DocRefIn] = Field(max_length=1000)


@app.post("/ask")
def ask(user_id: User, body: AskRequest):
    from rag.generate.answer import answer_question

    try:
        return answer_question(user_id, body.question, _doc_refs(body.documents)).to_dict()
    except LLMNotConfigured:
        raise HttpError(503, "llm_not_configured", "Answering is not configured") from None
    except LLMUnavailable:
        raise HttpError(503, "llm_unavailable", "The answer model is unavailable, try again") from None


@app.post("/parse")
def parse_preview(_user_id: User, file: Annotated[UploadFile, File()]):
    """Dev tool: see how a file is parsed and chunked. Stores nothing. Disabled in production."""
    if get_settings().env == "production":
        raise HttpError(404, "not_found", "Not found")
    from rag.ingest.chunk import chunk_elements
    from rag.ingest.parse import parse_document

    s = get_settings()
    with _saved_upload(file) as path:
        elements, pages = parse_document(path)
    chunks = chunk_elements(elements, s.chunk_max_words, s.chunk_overlap_sentences)
    return {
        "page_count": pages,
        "element_count": len(elements),
        "chunks": [
            {"index": c.index, "kind": c.kind, "section_path": c.section_path,
             "page_start": c.page_start, "page_end": c.page_end, "content": c.content}
            for c in chunks
        ],
    }


def run() -> None:
    """Entry point for `uv run rag-api`."""
    import uvicorn

    s = get_settings()
    uvicorn.run("rag.api:app", host=s.host, port=s.port, reload=s.env == "development")
