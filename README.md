# Document Q&A

Upload your documents (PDF, DOCX, PPTX, HTML, Markdown) and ask questions in plain language.
Every answer cites the exact passage, page and document version it came from, and the app says
"I couldn't find this in your documents" rather than guess. Everything runs on your machine:
parsing, OCR, search and the answer model.

```
Browser ─▶ Next.js web (:3000) ─▶ Express API (:4000) ─▶ RAG service, Python (:8001) ─▶ Ollama (:11434)
                                          └──────────── Postgres + pgvector (:5433) ◀───┘
```

For the design, the rules and why the code is shaped this way, see [CLAUDE.md](CLAUDE.md).

## 1. Install the tools

| Tool | Version | Check |
|---|---|---|
| [Node.js](https://nodejs.org) | 22 or newer | `node --version` |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) (manages Python 3.12) | any recent | `uv --version` |
| [Docker](https://docs.docker.com/get-docker/) with Compose | any recent | `docker compose version` |
| [Ollama](https://ollama.com/download) | any recent | `ollama --version` |

On Windows, run everything inside WSL 2.

## 2. First-time setup

Run these from the repository root.

**Install dependencies**

```bash
npm install                              # web, API, shared types
(cd apps/rag && uv sync)                 # Python RAG service (creates apps/rag/.venv)
```

**Download the answer model** (about 2.5 GB; Ollama must be running)

```bash
ollama pull qwen3:4b-instruct-2507-q4_K_M
```

**Create the env files**

```bash
cp apps/api/.env.example apps/api/.env
cp apps/rag/.env.example apps/rag/.env
cp apps/web/.env.example apps/web/.env.local
```

Then set the same secret in both of these, so the API and the RAG service trust each other:

```bash
openssl rand -hex 32                     # copy the output
# apps/api/.env  ->  RAG_SERVICE_TOKEN=<the secret>
# apps/rag/.env  ->  SERVICE_TOKEN=<the secret>
```

**Optional: download the parsing and search models now.** Otherwise they download on the
first upload, which then takes a few extra minutes. This also allows running fully offline
(then set `OFFLINE=true` in `apps/rag/.env`).

```bash
(cd apps/rag && uv run python scripts/download_models.py)
```

## 3. Run the app

Each time, from the repository root:

```bash
docker compose up -d       # 1. start Postgres first (keeps running in the background)
npm run dev                # 2. start the RAG service, the API and the web app together
```

Then open **http://localhost:3000** (http://127.0.0.1:3000 works too).

Ready when the terminal shows `Application startup complete` (RAG), `API listening on
http://localhost:4000` (API) and `Ready` (web). The first start creates the database tables on its own.

To stop: press **Ctrl+C** in the `npm run dev` terminal. Postgres keeps running; stop it with
`docker compose stop` when you're done. Your documents are kept either way.

## 4. Use it

1. **Upload** a document. It shows *processing*, then *ready* (a few seconds for a short file,
   a few minutes for a long scanned PDF).
2. **Ask** a question. Answers take about 20-60 seconds with the local model. Click a `[n]`
   marker to see the quote, page, section and version it came from.
3. Tick documents to search only those, or leave all unticked to search everything.
4. **Replace** uploads a new version: answers only ever come from the latest one.
   **Delete** removes the file, its index and any answers that cited it.
5. **Clear chat** empties the question list.

The app uses a development login: everyone using it acts as `demo-user` (set
`NEXT_PUBLIC_USER_ID` in `apps/web/.env.local`). It refuses to run with `NODE_ENV=production`
until real authentication replaces `apps/api/src/middleware/auth.ts`.

## 5. Use the API directly (optional)

```bash
# upload
curl -H 'X-User-Id: demo-user' -F file=@my.pdf http://localhost:4000/api/documents
# check status (repeat until "ready")
curl -H 'X-User-Id: demo-user' http://localhost:4000/api/documents/<id>
# ask
curl -H 'X-User-Id: demo-user' -H 'Content-Type: application/json' \
     -d '{"question": "What is the notice period?"}' http://localhost:4000/api/ask
```

## 6. Checks

```bash
npm run typecheck          # TypeScript, all workspaces
npm run lint
npm run test:rag           # Python unit tests
npm run build              # production build of API and web
```

With the app running, `cd apps/rag && uv run python -m rag.eval.run_eval --answers` runs the
golden question set in `apps/rag/samples/golden.json` against it.

## Troubleshooting

| What you see | Cause and fix |
|---|---|
| The page stays on "loading" | The API isn't running. Check the `npm run dev` terminal; usually Postgres is down (next row). |
| `ECONNREFUSED 127.0.0.1:5433` or `connection to server ... port 5433 failed` | Postgres isn't running. `docker compose up -d`, then restart `npm run dev`. Don't Ctrl+C a foreground `docker compose up`, or run `docker compose down`, while the app runs. |
| `EADDRINUSE` / port already in use | Another `npm run dev` is still running. Stop it first; run only one. |
| "Answering is temporarily unavailable" | Ollama isn't running or the model isn't pulled: `ollama list`, then `ollama pull qwen3:4b-instruct-2507-q4_K_M`. |
| A document shows *failed* | The reason is shown with it (e.g. no text could be extracted). Use **Replace** with the same or a fixed file, or `POST /api/documents/<id>/reindex`. |
| Answers didn't change after editing the RAG parsing code | Existing documents keep their old index: re-index them (`POST /api/documents/<id>/reindex`). |
| "Blocked cross-origin request" in the web log | You opened the app from a host other than `localhost`/`127.0.0.1`. Add it to `allowedDevOrigins` in `apps/web/next.config.ts` and to `CORS_ORIGIN` in `apps/api/.env`. |

## Project layout

```
apps/web      Next.js frontend
apps/api      Express API: documents, files in apps/api/media, questions
apps/rag      Python RAG service: parsing, search, answers with verified citations
packages/shared  request/response types used by web and API
docker-compose.yml  Postgres 17 + pgvector
```
