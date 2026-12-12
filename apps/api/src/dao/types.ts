import type { DocumentStatus } from "@app/shared";

/**
 * Data access contracts. Routes and services depend only on these interfaces and domain types,
 * never on a database driver, so a different database means a new implementation of these
 * interfaces (see dao/postgres) plus a case in dao/index.ts.
 *
 * Every method that reads or changes a user's data takes the user id: a document id alone never
 * grants access.
 */

export interface Document {
  id: string;
  userId: string;
  name: string;
  mimeType: string;
  sizeBytes: number;
  sha256: string;
  version: number;
  /** Relative to MEDIA_ROOT. */
  storagePath: string;
  status: DocumentStatus;
  error: string | null;
  pageCount: number | null;
  chunkCount: number | null;
  createdAt: Date;
  updatedAt: Date;
}

export interface NewDocument {
  id: string;
  userId: string;
  name: string;
  mimeType: string;
  sizeBytes: number;
  sha256: string;
  storagePath: string;
}

export interface FileVersion {
  mimeType: string;
  sizeBytes: number;
  sha256: string;
  storagePath: string;
}

export type IndexOutcome =
  | { status: "ready"; pageCount: number | null; chunkCount: number }
  | { status: "failed"; error: string };

export interface DocumentDao {
  list(userId: string): Promise<Document[]>;
  get(userId: string, id: string): Promise<Document | null>;
  /** Ready documents (current version), optionally restricted to `ids`. */
  listReady(userId: string, ids?: string[]): Promise<Document[]>;
  /** Creates at version 1, status `processing`. Returns null if the name is already taken. */
  create(doc: NewDocument): Promise<Document | null>;
  /**
   * Point the document at a new file version (version + 1, status `processing`). Optimistic:
   * returns null unless the document is still at `fromVersion`.
   */
  replaceFile(userId: string, id: string, fromVersion: number, file: FileVersion): Promise<Document | null>;
  /** Re-process the current version (status back to `processing`). Null if not found. */
  markForReindex(userId: string, id: string): Promise<Document | null>;
  /** Returns "conflict" if the user has another document with this name, null if not found. */
  rename(userId: string, id: string, name: string): Promise<Document | null | "conflict">;
  /** Hard delete. Returns the deleted document (for file/index cleanup) or null if not found. */
  delete(userId: string, id: string): Promise<Document | null>;
  /** Record an indexing outcome, only if the document is still at `version`. */
  setIndexOutcome(userId: string, id: string, version: number, outcome: IndexOutcome): Promise<void>;
  // The two below are startup maintenance and deliberately span users: no request reaches them,
  // and their results only re-queue jobs and remove orphaned folders; nothing is shown to a user.
  /** Documents of any user still `processing` (resumed at startup). */
  listProcessing(): Promise<Document[]>;
  /** Every document id (startup sweep of orphaned media folders). */
  allIds(): Promise<Set<string>>;
}

export interface Daos {
  documents: DocumentDao;
  /** Prepare the store (e.g. run migrations). */
  init(): Promise<void>;
  close(): Promise<void>;
}
