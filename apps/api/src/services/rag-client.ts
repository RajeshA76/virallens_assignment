import { openAsBlob } from "node:fs";
import path from "node:path";
import { env } from "../config/env.js";

/**
 * Client for the internal RAG service (apps/rag). It owns only chunks/vectors; the document
 * resource lives here. Every call carries the user id so the RAG side scopes its SQL too.
 */

export class RagError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

function headers(userId: string): Record<string, string> {
  return { "X-User-Id": userId, "X-Service-Token": env.RAG_SERVICE_TOKEN };
}

async function call<T>(userId: string, route: string, init: RequestInit, timeoutMs = 120_000): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${env.RAG_URL}${route}`, {
      ...init,
      headers: { ...headers(userId), ...init.headers },
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    throw new RagError(503, "rag_unreachable", "Processing service is unavailable");
  }
  const body = (await res.json().catch(() => null)) as
    | (T & { error?: { code: string; message: string } })
    | null;
  if (!res.ok) {
    throw new RagError(
      res.status,
      body?.error?.code ?? "rag_error",
      body?.error?.message ?? `RAG service error ${res.status}`,
    );
  }
  return body as T;
}

export interface IndexResult {
  document_id: string;
  version: number;
  chunk_count: number;
  page_count: number | null;
}

/** Send one file version to be parsed, chunked, embedded and indexed (replaces older chunks). */
export async function indexDocument(
  userId: string,
  documentId: string,
  version: number,
  absoluteFile: string,
): Promise<IndexResult> {
  const form = new FormData();
  form.set("version", String(version));
  form.set("file", await openAsBlob(absoluteFile), `upload${path.extname(absoluteFile)}`);
  return call<IndexResult>(userId, `/index/${documentId}`, { method: "PUT", body: form }, env.RAG_INDEX_TIMEOUT_MS);
}

export async function deleteIndex(userId: string, documentId: string): Promise<void> {
  await call(userId, `/index/${documentId}`, { method: "DELETE" });
}

export interface RagDocRef {
  id: string;
  version: number;
  name: string;
}

export interface RagAnswer {
  status: "answered" | "not_found";
  answer: string;
  reason: string | null;
  citations: {
    marker: number;
    chunk_id: string;
    document_id: string;
    document_name: string;
    version: number;
    page_start: number | null;
    page_end: number | null;
    section_path: string;
    quote: string;
  }[];
}

export async function ask(userId: string, question: string, documents: RagDocRef[]): Promise<RagAnswer> {
  return call<RagAnswer>(userId, "/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, documents }),
  });
}
