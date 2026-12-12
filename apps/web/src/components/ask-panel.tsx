"use client";

import { useRef, useState, type FormEvent } from "react";
import type { AskResponse, Citation, DocumentDto } from "@app/shared";
import { api } from "@/lib/api";

interface Turn {
  id: number;
  question: string;
  scope: string;
  response?: AskResponse;
  error?: string;
}

interface Props {
  documents: DocumentDto[];
  selected: Set<string>;
  onClearSelection: () => void;
}

export function AskPanel({ documents, selected, onClearSelection }: Props) {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [pending, setPending] = useState(false);
  const nextId = useRef(0);

  const readyCount = documents.filter((d) => d.status === "ready").length;
  const selectedNames = documents.filter((d) => selected.has(d.id)).map((d) => d.name);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void ask(question.trim());
  }

  async function ask(q: string) {
    if (!q || pending) return;

    const id = nextId.current++;
    const documentIds = selected.size > 0 ? [...selected] : undefined;
    const scope = selectedNames.length > 0 ? selectedNames.join(", ") : "all documents";
    setTurns((t) => [{ id, question: q, scope }, ...t]);
    setQuestion("");
    setPending(true);
    try {
      const response = await api.ask({ question: q, documentIds });
      setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, response } : turn)));
    } catch (err) {
      const error = err instanceof Error ? err.message : "Something went wrong";
      setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, error } : turn)));
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">Ask</h2>
        {turns.length > 0 && (
          <button
            type="button"
            // An answer still in flight finds no turn to update and is simply dropped.
            onClick={() => setTurns([])}
            className="rounded-lg border border-zinc-300 px-3 py-1 text-xs font-medium text-zinc-700 transition hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            Clear chat
          </button>
        )}
      </div>

      <form onSubmit={onSubmit} className="flex flex-col gap-2">
        <div className="flex gap-2">
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={readyCount ? "e.g. What is the notice period for termination?" : "Upload a document first"}
            disabled={readyCount === 0}
            maxLength={2000}
            className="min-w-0 flex-1 rounded-lg border border-zinc-300 bg-transparent px-3 py-2 text-sm outline-none focus:border-blue-500 disabled:opacity-50 dark:border-zinc-700"
          />
          <button
            type="submit"
            disabled={pending || !question.trim() || readyCount === 0}
            className="rounded-lg bg-zinc-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-zinc-700 disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-300"
          >
            {pending ? "Thinking…" : "Ask"}
          </button>
        </div>
        <p className="text-xs text-zinc-500">
          {selectedNames.length > 0 ? (
            <>
              Searching only: {selectedNames.join(", ")} ·{" "}
              <button type="button" onClick={onClearSelection} className="underline">
                search all
              </button>
            </>
          ) : (
            `Searching all ${readyCount} ready document${readyCount === 1 ? "" : "s"}. Tick documents to narrow the search.`
          )}
        </p>
      </form>

      <div className="flex flex-col gap-4">
        {turns.map((turn) => (
          <TurnView key={turn.id} turn={turn} documents={documents} onAskAgain={(q) => void ask(q)} />
        ))}
      </div>
    </section>
  );
}

/**
 * Whether an answer still stands. It is derived from the user's documents as they are now: once a
 * cited document is deleted or replaced by a newer version, the answer (and the quotes taken from
 * it) is no longer shown.
 */
function staleness(r: AskResponse | undefined, documents: DocumentDto[]): "deleted" | "replaced" | null {
  if (r?.status !== "answered") return null;
  const current = new Map(documents.map((d) => [d.id, d.version]));
  if (r.citations.some((c) => !current.has(c.documentId))) return "deleted";
  if (r.citations.some((c) => current.get(c.documentId) !== c.version)) return "replaced";
  return null;
}

function TurnView({
  turn,
  documents,
  onAskAgain,
}: {
  turn: Turn;
  documents: DocumentDto[];
  onAskAgain: (question: string) => void;
}) {
  const [active, setActive] = useState<number | null>(null);
  const stale = staleness(turn.response, documents);
  const r = stale ? undefined : turn.response;

  return (
    <article className="rounded-xl border border-zinc-200 p-4 dark:border-zinc-800">
      <p className="font-medium">{turn.question}</p>
      <p className="mb-3 text-xs text-zinc-500">in {turn.scope}</p>

      {stale && (
        <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950/40 dark:text-amber-300">
          {stale === "deleted"
            ? "This answer used a document you deleted, so it has been removed."
            : "This answer came from an older version of a document, so it has been hidden."}{" "}
          <button type="button" onClick={() => onAskAgain(turn.question)} className="underline">
            Ask again
          </button>
        </p>
      )}

      {!r && !stale && !turn.error && <p className="animate-pulse text-sm text-zinc-500">Searching your documents…</p>}

      {turn.error && <p className="text-sm text-red-600 dark:text-red-400">{turn.error}</p>}

      {r?.status === "not_found" && (
        <p className="rounded-lg bg-zinc-100 px-3 py-2 text-sm text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300">
          {r.answer} <span className="text-zinc-500">Nothing is guessed when the documents don&apos;t say.</span>
        </p>
      )}

      {r?.status === "answered" && (
        <>
          <p className="text-sm leading-relaxed">
            <AnswerText text={r.answer} citations={r.citations} onCite={setActive} />
          </p>
          <ol className="mt-4 flex flex-col gap-2">
            {r.citations.map((c) => (
              <CitationCard key={c.marker} citation={c} highlighted={active === c.marker} />
            ))}
          </ol>
        </>
      )}
    </article>
  );
}

/** Render "[n]" markers as clickable chips pointing at their citation card. */
function AnswerText({
  text,
  citations,
  onCite,
}: {
  text: string;
  citations: Citation[];
  onCite: (marker: number) => void;
}) {
  const known = new Set(citations.map((c) => c.marker));
  return text.split(/(\[\d+\])/).map((part, i) => {
    const m = /^\[(\d+)\]$/.exec(part);
    if (!m) return <span key={i}>{part}</span>;
    const n = Number(m[1]);
    if (!known.has(n)) return null;
    return (
      <button
        key={i}
        type="button"
        onClick={() => onCite(n)}
        className="mx-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded bg-blue-100 px-1 align-super text-[10px] font-semibold text-blue-700 hover:bg-blue-200 dark:bg-blue-900/50 dark:text-blue-300"
        aria-label={`Source ${n}`}
      >
        {n}
      </button>
    );
  });
}

function CitationCard({ citation: c, highlighted }: { citation: Citation; highlighted: boolean }) {
  const pages =
    c.pageStart === null ? null : c.pageStart === c.pageEnd ? `p. ${c.pageStart}` : `pp. ${c.pageStart}–${c.pageEnd}`;
  return (
    <li
      className={`rounded-lg border px-3 py-2 text-sm transition ${
        highlighted ? "border-blue-400 bg-blue-50 dark:bg-blue-950/30" : "border-zinc-200 dark:border-zinc-800"
      }`}
    >
      <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-zinc-500">
        <span className="font-semibold text-blue-700 dark:text-blue-300">[{c.marker}]</span>
        <span className="font-medium text-zinc-800 dark:text-zinc-200">{c.documentName}</span>
        <span>v{c.version}</span>
        {pages && <span>{pages}</span>}
        {c.sectionPath && <span className="truncate">· {c.sectionPath}</span>}
      </div>
      <blockquote className="mt-1 border-l-2 border-zinc-300 pl-2 text-zinc-700 italic dark:border-zinc-600 dark:text-zinc-300">
        “{c.quote}”
      </blockquote>
    </li>
  );
}
