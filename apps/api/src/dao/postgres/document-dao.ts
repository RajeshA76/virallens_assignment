import type { DocumentStatus } from "@app/shared";
import type pg from "pg";
import type { Document, DocumentDao, FileVersion, IndexOutcome, NewDocument } from "../types.js";

interface DocumentRow {
  id: string;
  user_id: string;
  name: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  version: number;
  storage_path: string;
  status: DocumentStatus;
  error: string | null;
  page_count: number | null;
  chunk_count: number | null;
  created_at: Date;
  updated_at: Date;
}

function toDocument(r: DocumentRow): Document {
  return {
    id: r.id,
    userId: r.user_id,
    name: r.name,
    mimeType: r.mime_type,
    sizeBytes: r.size_bytes,
    sha256: r.sha256,
    version: r.version,
    storagePath: r.storage_path,
    status: r.status,
    error: r.error,
    pageCount: r.page_count,
    chunkCount: r.chunk_count,
    createdAt: r.created_at,
    updatedAt: r.updated_at,
  };
}

const UNIQUE_VIOLATION = "23505";

/**
 * Postgres implementation. Deleting a row also deletes the RAG chunks/vectors in the same
 * transaction: rag.chunks references documents(id) ON DELETE CASCADE.
 */
export class PostgresDocumentDao implements DocumentDao {
  constructor(private readonly pool: pg.Pool) {}

  private async many(sql: string, params: unknown[]): Promise<Document[]> {
    const { rows } = await this.pool.query<DocumentRow>(sql, params);
    return rows.map(toDocument);
  }

  private async one(sql: string, params: unknown[]): Promise<Document | null> {
    return (await this.many(sql, params))[0] ?? null;
  }

  list(userId: string) {
    return this.many("SELECT * FROM documents WHERE user_id = $1 ORDER BY created_at DESC", [userId]);
  }

  get(userId: string, id: string) {
    return this.one("SELECT * FROM documents WHERE id = $1 AND user_id = $2", [id, userId]);
  }

  listReady(userId: string, ids?: string[]) {
    return this.many(
      `SELECT * FROM documents
       WHERE user_id = $1 AND status = 'ready' AND ($2::uuid[] IS NULL OR id = ANY($2::uuid[]))`,
      [userId, ids ?? null],
    );
  }

  create(d: NewDocument) {
    return this.one(
      `INSERT INTO documents (id, user_id, name, mime_type, size_bytes, sha256, version, storage_path, status)
       VALUES ($1, $2, $3, $4, $5, $6, 1, $7, 'processing')
       ON CONFLICT (user_id, name) DO NOTHING
       RETURNING *`,
      [d.id, d.userId, d.name, d.mimeType, d.sizeBytes, d.sha256, d.storagePath],
    );
  }

  replaceFile(userId: string, id: string, fromVersion: number, f: FileVersion) {
    return this.one(
      `UPDATE documents
       SET version = version + 1, mime_type = $4, size_bytes = $5, sha256 = $6, storage_path = $7,
           status = 'processing', error = NULL, page_count = NULL, chunk_count = NULL,
           updated_at = now()
       WHERE id = $1 AND user_id = $2 AND version = $3
       RETURNING *`,
      [id, userId, fromVersion, f.mimeType, f.sizeBytes, f.sha256, f.storagePath],
    );
  }

  markForReindex(userId: string, id: string) {
    return this.one(
      `UPDATE documents
       SET status = 'processing', error = NULL, page_count = NULL, chunk_count = NULL, updated_at = now()
       WHERE id = $1 AND user_id = $2
       RETURNING *`,
      [id, userId],
    );
  }

  async rename(userId: string, id: string, name: string) {
    try {
      return await this.one(
        "UPDATE documents SET name = $3, updated_at = now() WHERE id = $1 AND user_id = $2 RETURNING *",
        [id, userId, name],
      );
    } catch (err) {
      if ((err as { code?: string }).code === UNIQUE_VIOLATION) return "conflict" as const;
      throw err;
    }
  }

  delete(userId: string, id: string) {
    return this.one("DELETE FROM documents WHERE id = $1 AND user_id = $2 RETURNING *", [id, userId]);
  }

  async setIndexOutcome(userId: string, id: string, version: number, o: IndexOutcome) {
    if (o.status === "ready") {
      await this.pool.query(
        `UPDATE documents SET status = 'ready', error = NULL, page_count = $3, chunk_count = $4,
                updated_at = now()
         WHERE id = $1 AND version = $2 AND user_id = $5`,
        [id, version, o.pageCount, o.chunkCount, userId],
      );
    } else {
      await this.pool.query(
        "UPDATE documents SET status = 'failed', error = $3, updated_at = now() WHERE id = $1 AND version = $2 AND user_id = $4",
        [id, version, o.error, userId],
      );
    }
  }

  listProcessing() {
    return this.many("SELECT * FROM documents WHERE status = 'processing' ORDER BY updated_at", []);
  }

  async allIds() {
    const { rows } = await this.pool.query<{ id: string }>("SELECT id FROM documents");
    return new Set(rows.map((r) => r.id));
  }
}
