import { daos } from "../dao/index.js";
import { absolute } from "./media.js";
import { deleteIndex, indexDocument, RagError } from "./rag-client.js";

/**
 * In-process indexing queue. Parsing is CPU/GPU heavy, so jobs run one at a time.
 * A job names the exact version it indexes; if the document was replaced or deleted in the
 * meantime, the job is skipped (and the RAG service rejects stale versions as well).
 *
 * Durable enough for a single API instance: the queue is rebuilt from rows still in
 * `processing` on startup. Multiple instances would need a shared queue.
 */

interface Job {
  documentId: string;
  userId: string;
  version: number;
}

const queue: Job[] = [];
let running = false;

const RETRIES = 3;

export function enqueue(job: Job): void {
  queue.push(job);
  void drain();
}

async function drain(): Promise<void> {
  if (running) return;
  running = true;
  try {
    for (let job = queue.shift(); job; job = queue.shift()) {
      await runJob(job).catch((err: unknown) => {
        console.error(`indexing job crashed for ${job?.documentId}:`, (err as Error).name);
      });
    }
  } finally {
    running = false;
  }
}

async function runJob(job: Job): Promise<void> {
  const row = await daos.documents.get(job.userId, job.documentId);
  if (!row || row.version !== job.version || row.status !== "processing") return; // superseded

  for (let attempt = 1; ; attempt++) {
    try {
      const res = await indexDocument(job.userId, job.documentId, job.version, absolute(row.storagePath));
      await daos.documents.setIndexOutcome(job.userId, job.documentId, job.version, {
        status: "ready",
        pageCount: res.page_count,
        chunkCount: res.chunk_count,
      });
      return;
    } catch (err) {
      if (!(err instanceof RagError)) throw err;
      if (err.code === "document_not_found" || err.code === "stale_version") return; // deleted / superseded
      if (err.status >= 500 && attempt < RETRIES) {
        await new Promise((r) => setTimeout(r, 2000 * attempt));
        continue;
      }
      // The document can't be processed (or the service stayed down). Clear any chunks of an
      // older version so nothing stale remains, and tell the user why.
      await deleteIndex(job.userId, job.documentId).catch(() => undefined);
      await daos.documents.setIndexOutcome(job.userId, job.documentId, job.version, {
        status: "failed",
        error: err.status === 422 ? err.message : "Processing service is unavailable; re-upload to retry",
      });
      return;
    }
  }
}

/** Re-queue documents left in `processing` by a previous run. */
export async function resumePending(): Promise<number> {
  const rows = await daos.documents.listProcessing();
  for (const r of rows) enqueue({ documentId: r.id, userId: r.userId, version: r.version });
  return rows.length;
}
