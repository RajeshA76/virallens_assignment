# CLAUDE.md

## Problem Statement

People keep important information in documents: contracts, policies, manuals, reports. Finding
one answer means reading through all of them. We want an app where anyone can upload their
documents and ask questions in plain language.

### What early users told us

- "I make real decisions based on these answers. A wrong answer is worse than no
  answer, and I need to see where each answer came from."
- "My documents are private. Nobody else should ever see them, or anything taken from
  them."
- "I often upload a newer version of a document. I can't have answers coming from the old
  one."
- "My files are long PDFs full of tables, not neat text."
- "Half my documents were written by other people. I don't always know what's in them."
- "When I delete something, I expect it to be gone."

## Tech Stack

TypeScript everywhere (strict mode), except the RAG service. npm workspaces monorepo.

- **Frontend** — `apps/web`: Next.js (App Router, `src/` dir), Tailwind CSS v4. This Next.js
  version is newer than most training data; read `apps/web/AGENTS.md` and
  `node_modules/next/dist/docs/` before writing Next-specific code.
- **Backend** — `apps/api`: Express 5, zod for validation, run with `tsx` in dev, bundled with `tsup`.
- **RAG** — `apps/rag`: Python 3.12 (uv), FastAPI. Internal-only service (port 8001) that the
  Express API calls; never called from the browser. Docling (parsing/OCR/tables), local
  embeddings + reranker (sentence-transformers), LiteLLM for answer generation — default a
  local Ollama model (`ollama_chat/qwen3:4b-instruct-2507-q4_K_M`), swappable via `LLM_MODEL` without code changes. Can run fully offline (`OFFLINE=true`, models in `apps/rag/models`). Not an npm workspace.
- **Database** — Postgres 17 + pgvector via `docker compose up -d` at the repo root (port 5433).

### Document ownership (keep this split)

- Express owns the **documents resource**: metadata row in `public.documents` (via the DAO in
  `apps/api/src/dao`) and the original file in `apps/api/media/<userId>/<documentId>/v<n><ext>`.
- RAG owns only the **derived index**: `rag.chunks` (text + vectors), each row FK ->
  `documents(id) ON DELETE CASCADE`. Deleting a document = Express deletes the row (cascade
  removes vectors), calls RAG `DELETE /index/:id` (DB-agnostic safety net), removes the folder.
- Upload/replace: Express stores file + row (`processing`), a background job sends the file to
  RAG `PUT /index/:id`, then marks `ready`/`failed`. Questions: Express passes RAG the exact
  `{id, version}` list of the user's `ready` documents; nothing else is searchable.
- **Shared** — `packages/shared`: API contract types used by both apps (TS source, no build step;
  Next compiles it via `transpilePackages`, tsup bundles it into the API).

## Architecture

The design specified for this app; the code follows it. Keep it when changing anything.

### Principle: Express is the single source of truth

Express and its database decide every fact about a document. The Python RAG service only does
work inside the limits Express gives it. The LLM's reply is never trusted for any fact; it
supplies only wording.

| Fact | Decided by | Never taken from |
|---|---|---|
| Which documents exist, and whose | `public.documents` (Express DAO) | RAG, LLM |
| Which version is current, and its status | `version`, `status` columns (Express) | RAG, LLM |
| What may be searched for a question | Express: the user's `ready` rows, as exact `{id, version}` | RAG, LLM |
| Document name shown with a citation | Express row (`ask.ts` maps names from its own rows) | LLM |
| Page, section, version of a citation | The stored `rag.chunks` row the citation points to | LLM |
| Whether a quote is real | The stored chunk text, compared on the server | LLM |
| The answer's wording | LLM, only after every check passes | — |

The LLM returns only an answer text, a source number (1..n among the passages it was given)
and a quote. The server maps the number to a stored chunk and takes every detail from that
row. A quote that isn't in that chunk, or a number or value not in the cited sources, is
dropped or the answer is refused.

### Express flow and what Python has

- **Express (`apps/api`)** — every user-facing route, validation (zod), identity
  (`X-User-Id`), the `documents` table through the DAO, the original files in `media/`, the
  background indexing queue and its outcome (`ready`/`failed`), and the list of
  `{id, version}` each question may use. Ask route: load the user's `ready` rows, call RAG
  `/ask` with exactly those, return the citations with names from its own rows.
- **Python RAG (`apps/rag`)** — no user-facing routes and no document records of its own. It
  turns a file Express sends into chunks and vectors (`PUT /index/:id`), deletes them
  (`DELETE /index/:id`), and answers over exactly the `{id, version}` list it is given
  (`POST /ask`). It keeps no files, and stores nothing but `rag.chunks`.

### Database structure

`public.documents` — owned and written only by Express (`dao/postgres/migrate.ts`):

| Column | Meaning |
|---|---|
| `id` uuid PK | Document id, generated by Express |
| `user_id` text | Owner; every query filters on it |
| `name` text | Display name, unique per user (`UNIQUE (user_id, name)`) |
| `mime_type`, `size_bytes`, `sha256` | The current file (sha256 skips re-indexing identical uploads) |
| `version` int | Current version, +1 on every replace |
| `storage_path` text | Current file, relative to `MEDIA_ROOT` |
| `status` text | `processing` / `ready` / `failed`; only `ready` is searchable |
| `error` text | User-facing reason when `failed` (never document text) |
| `page_count`, `chunk_count` | From the last successful index |
| `created_at`, `updated_at` | Timestamps |

`rag.chunks` — written only by RAG, derived from the file (`apps/rag/src/rag/schema.sql`):

| Column | Meaning |
|---|---|
| `id` uuid PK | Chunk id (what a citation points to) |
| `document_id` uuid | FK → `documents(id) ON DELETE CASCADE` |
| `user_id` text, `version` int | Owner and the document version this chunk came from |
| `chunk_index`, `kind` | Reading order; `text` or `table` |
| `section_path`, `page_start`, `page_end` | Heading path and pages shown in citations |
| `content` text | The passage (tables as Markdown); quotes are verified against it |
| `embedding` vector(384) | For vector search (HNSW index) |
| `tsv` tsvector | Generated from heading path + content, for full-text search |

```
Browser ── Next.js web (:3000) ──HTTP + X-User-Id──▶ Express API (:4000)
                                                     │  owns documents: row + original file
                                                     │  media/<userId>/<documentId>/v<n><ext>
                                                     ▼  X-Service-Token + X-User-Id
                                        RAG service, FastAPI (127.0.0.1:8001, internal only)
                                                     │  owns the derived index only
                                                     ├──▶ LiteLLM ──▶ Ollama (:11434), local model
                                                     ▼
                    Postgres 17 + pgvector (:5433): public.documents (Express)
                                                    rag.chunks (RAG, FK ON DELETE CASCADE)
```

The browser only ever talks to Express. Parsing, OCR, embeddings and reranking always run
locally; the answer model is local by default, so no document text leaves the machine.

### Flows

- **Upload** — Express validates the file (pdf, docx, pptx, html, md; up to 100 MB), stores it as
  `v1`, inserts the row as `processing`, returns 202. An in-process queue (one job at a time,
  resumed on restart) sends it to RAG `PUT /index/:id`, then marks the row `ready` or `failed`.
- **Ingest (RAG)** — Docling parses: layout, reading order, OCR for scanned pages, table
  structure (accurate mode). Text is cleaned of hidden characters. Chunks never cross a
  heading, carry their heading path and pages, and are about 220 words with one sentence of
  overlap. Tables stay whole or split by rows with the header repeated; footnotes go under
  their own heading, per page. Embeddings come from `bge-small-en-v1.5`. One transaction,
  locked per document, checks the document belongs to the user, rejects an older version than
  the one indexed, then replaces all its chunks.
- **Replace** — same bytes: nothing happens. New bytes: version + 1, `processing`, old file
  deleted. Questions skip the document until the new version is `ready`; if it fails, its
  chunks are cleared.
- **Ask** — Express sends RAG the exact `{id, version}` of the user's `ready` documents.
  Retrieval:
  1. Postgres full-text and pgvector search, 40 candidates each, limited to those versions and
     this user;
  2. reciprocal rank fusion (k = 60);
  3. the top 30 rescored by the `bge-reranker-base` cross-encoder, tables row by row.

  If the best score is below 0.03, the question is refused without calling the model, unless
  the documents are short enough (2,500 words or fewer) to read in full. Summary questions
  instead get each document's opening passages plus a section outline. Up to 6 passages go to
  the model, escaped, with instruction-like sentences removed. The model must return JSON:
  an answer with `[n]` markers and an exact quote per citation.
- **Verify** — a citation counts only if its quote is in the cited chunk. Every number, email,
  link and code in the answer must appear in a verified source. With no verified citation,
  the answer is "I couldn't find this in your documents." A rejected answer gets one retry
  with the reason. A hard-to-read one (whole quotes pasted in, longer than asked) gets one
  rewrite, kept only if it passes every check again.
- **Delete** — Express deletes the row (the cascade removes the vectors in the same
  transaction), calls RAG `DELETE /index/:id`, and removes the document's folder. At startup it
  removes folders with no row.

### Requirement → design

| Early users said | Design |
|---|---|
| A wrong answer is worse than none; show the source | Refuse at three points: low retrieval score, model says not found, no verified citation. Quotes and numbers are checked on the server. Every answer shows document, version, page, section and quote. |
| My documents are private | Every query filters by `user_id` in SQL, in both Express and RAG. RAG listens only on 127.0.0.1 and needs a service token. Models run locally. Logs and 500 errors never contain document text. |
| Answers can't come from an old version | Only exact `{id, version}` pairs of `ready` documents are searchable. The index holds one version per document, and a stale indexing job is rejected. |
| Long PDFs full of tables | Docling OCR and table structure. Table-aware chunking; tables are reranked row by row and given to the model one line per row. |
| Documents written by other people | Hidden characters removed, instruction-like text neutralised and never citable, source text escaped, the prompt treats sources as untrusted. |
| Deleted means gone | Hard delete of row, vectors (cascade plus explicit delete) and every file version. Answers that cite a deleted or replaced document are hidden in the UI. |

## Structure

```
apps/
  api/                 Express backend (port 4000, routes under /api)
    src/
      index.ts         server entry
      app.ts           express app factory (middleware, routers)
      config/env.ts    zod-validated env vars
      routes/          routers, mounted in routes/index.ts (documents, ask, health)
      middleware/      error handling (HttpError, notFound, errorHandler); auth (dev stub)
      dao/             data access: types.ts (interfaces) + postgres/ (impl, migrations)
      services/        media storage, RAG client, background indexing queue
    media/             uploaded originals (gitignored)
  web/                 Next.js frontend (port 3000)
    src/
      app/             App Router pages/layouts
      components/      React components
      lib/api.ts       typed fetch client for the API
  rag/                 Python RAG service (FastAPI, port 8001)
    src/rag/
      api.py           HTTP endpoints (the only interface; auth via X-Service-Token + X-User-Id)
      ingest/          parse (Docling) -> chunk -> embed -> replace a document's chunks
      retrieve/        Postgres FTS + pgvector -> RRF fusion -> cross-encoder rerank
      generate/        prompt, LiteLLM call, citation verification, refusal
      eval/            golden-set evaluation (dev script, drives the running APIs)
      schema.sql       rag schema (applied on RAG startup, after Express's migration)
    scripts/           make_samples.py (test PDFs), download_models.py (offline models)
packages/
  shared/src/          types shared between api and web
tsconfig.base.json     shared strict compiler options
```

## Setup

Prerequisites: Node >= 22, [uv](https://docs.astral.sh/uv/) (Python 3.12), Docker, and
[Ollama](https://ollama.com) for the default local answer model.

First time (from repo root):

1. `npm install`
2. `cd apps/rag && uv sync && cd ../..`
3. `ollama pull qwen3:4b-instruct-2507-q4_K_M`
4. Env files: copy `apps/api/.env.example` -> `apps/api/.env`, `apps/rag/.env.example` ->
   `apps/rag/.env`, `apps/web/.env.example` -> `apps/web/.env.local`. Set the same random secret
   as `RAG_SERVICE_TOKEN` (API) and `SERVICE_TOKEN` (RAG).
5. Optional, for offline use: `cd apps/rag && uv run python scripts/download_models.py`, then
   `OFFLINE=true`. Otherwise Docling/embedding/reranker models download on first use.

Every time:

1. `docker compose up -d` — Postgres must be up **before** `npm run dev`; the API and RAG exit
   on startup if they can't reach port 5433, and the page then loads forever.
2. `npm run dev` — RAG (8001), API (4000), web (3000).
3. Open http://localhost:3000 (http://127.0.0.1:3000 also works: it is allowed in
   `allowedDevOrigins` and in the API's `CORS_ORIGIN`).

The web app acts as `NEXT_PUBLIC_USER_ID` (default `demo-user`). To test with curl, send
`X-User-Id: <id>` to the API, e.g. upload with
`curl -H 'X-User-Id: test' -F file=@doc.pdf localhost:4000/api/documents`, poll
`GET /api/documents/:id` until `ready`, then `POST /api/ask {"question": "..."}`.

Gotchas:

- Don't stop Postgres (`docker compose down`, Ctrl+C on a foreground `docker compose up`) while
  the app runs. Run only one `npm run dev`: a second one fails on busy ports.
- Changing anything in `apps/rag/src/rag/ingest/` (parsing, chunking) does not touch documents
  already indexed: `POST /api/documents/:id/reindex` each one.
- A local 4B model is slow: ~20-60 s per answer. Answers that fail verification or need a
  rewrite cost one extra model call.

## Commands (from repo root)

- `npm run dev` — run RAG + API + web together (`dev:rag` / `dev:api` / `dev:web` for one)
- `npm run typecheck` — typecheck all workspaces
- `npm run build` — production build of API and web
- `npm run lint`
- `docker compose up -d` — Postgres + pgvector (needed by API and RAG)
- `npm run dev:rag` — run the RAG API only
- `npm run test:rag` — RAG unit tests (pytest)

Env: `apps/rag/.env` (see `.env.example`), `apps/api/.env` (see `.env.example`; `CORS_ORIGIN`
is a comma-separated list), `apps/web/.env.local` (`NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_USER_ID`).

## Conventions

- Add any request/response type both sides use to `packages/shared`.
- API errors always use the `ApiError` shape; throw `HttpError` from route handlers.
- 500 responses must never include internal details or document content.
- Every query, ingest and delete is scoped by `user_id` in SQL (Express DAO and RAG), never
  filtered afterwards. Deletes are hard deletes: row, vectors and files.
- Routes/services use `daos.*` only; SQL lives in `dao/postgres`. Migrations are append-only.
- `middleware/auth.ts` is a dev stub (X-User-Id header) and refuses to run in production;
  replace it with real auth before deploying.
- Never log document text or put it in error messages.
- RAG answers must cite chunks whose quotes are verified server-side; otherwise refuse.
- Only document text can be cited. Text the service writes itself (the overview "Outline")
  is `Candidate.citable = False`: the model may read it, never quote it.
- Every citation shown must belong to an `[n]` marker in the answer; any length the user
  asks for ("in two sentences") is followed.
- After any change to `ingest/`, `retrieve/` or `generate/`: run `npm run test:rag`, re-index a
  real document, and re-ask real questions (see below). Unit tests alone missed every
  problem listed there.

## Where we got stuck, and the prompts that fixed it

How this was fixed: write a prompt that names the requirement, give a real document and real
questions, read each answer against the document, then ask for the fixes.

1. **Checking the app against this file.** Prompt: *"check the claude.md does my application
   adheres to that. for checking i can give document and questions"*. A full code audit found
   that RAG indexing (`ingest/pipeline.py`) and `setIndexOutcome` didn't filter by `user_id`,
   and that answers stayed on screen after their document was deleted. Prompt: *"fix it if it
   is affect the requirements in claude.md"* — every RAG ingest/delete query and the outcome
   update now filter by `user_id`; indexing first checks the document belongs to the caller
   (tested: another user indexing the same id gets `document_not_found`, chunks unchanged); the
   Ask panel hides answers that cite a deleted document or an older version.

2. **Answer quality on a real PDF (the hardest part).** Prompt: *"use this pdf
   (attention.pdf). q1) describe this pdf in two sentences? q2) what is the architecture used?
   q3) what is attention in two sentences?"*. All answers passed verification, but reading them
   against the paper showed:
   - a citation quoting the app's own "Outline" text, not the PDF;
   - "two sentences" ignored (5 sentences);
   - a citation card no sentence pointed to;
   - the authors' footnote labelled as "Abstract";
   - "self-attention" given as the definition of "attention".

   Prompt: *"yes make the fixes"* — Outline not citable, requested length followed (prompt
   plus one rewrite if too long), citations without a marker dropped, footnotes under their
   own heading. The re-run then showed a stray `}` and quotes pasted into the answer, and
   footnotes merged across pages ("pp. 1-8"). Prompt: *"fix it"* — JSON leftovers stripped,
   pasted quotes trigger one rewrite (kept only if it still passes every check), footnotes
   split per page. Lesson: quote/number checks prove a quote exists, not that the sentence
   using it is right; always read real answers.

3. **"Application keeps loading."** Prompts: a pasted `npm run dev` log, then *"application
   keeps loading not working"*, *"still it is loading phase"*, *"it is not working still"*.
   Two causes, one after the other:
   - Postgres had been stopped, so the API and RAG exited at startup (`ECONNREFUSED
     127.0.0.1:5433`);
   - the browser opened the app as `127.0.0.1`. Next blocked its dev scripts (403) so the page
     never started, and the API's CORS allowed only `localhost`.

   Fixed with `allowedDevOrigins: ["127.0.0.1"]` and a comma-separated `CORS_ORIGIN` listing
   both. Lesson: read the server log for the browser's requests (`Blocked cross-origin`)
   instead of assuming which URL is open.

4. **Small UI request.** Prompt: *"i want a button to clear the chat"* — "Clear chat" in the
   Ask panel header.

Still open:
- Commands aren't verified. "How do I drain a node?" on the CKA guide produced `k drain
  node<node> --ignore-daemonsets`, merged from two real commands. Commands and quoted text in
  answers should be required to appear verbatim in a cited passage.
- Whether each sentence matches the passage it cites isn't checked: a true fact can be cited
  to the neighbouring section. Fixing that needs a slower per-sentence check.
