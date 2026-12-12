// Types shared between the API and the web app (the API contract).
// Keep this package type-only / dependency-free.

export interface HealthResponse {
  status: "ok";
  uptime: number;
  timestamp: string;
}

export interface ApiError {
  error: {
    code: string;
    message: string;
  };
}

// --- Documents (resource owned by the API; file stored in its media folder) ---

export type DocumentStatus = "processing" | "ready" | "failed";

export interface DocumentDto {
  id: string;
  name: string;
  mimeType: string;
  sizeBytes: number;
  /** Increments each time the file is replaced. Only the current version is ever searched. */
  version: number;
  /** processing: being parsed/indexed; ready: searchable; failed: see `error`. */
  status: DocumentStatus;
  error: string | null;
  pageCount: number | null;
  chunkCount: number | null;
  createdAt: string;
  updatedAt: string;
}

export interface DocumentListResponse {
  documents: DocumentDto[];
}

export interface RenameDocumentRequest {
  name: string;
}

/** File extensions accepted by POST /api/documents and PUT /api/documents/:id. */
export type SupportedDocumentExtension = ".pdf" | ".docx" | ".pptx" | ".html" | ".md";

// --- Questions ---

export interface AskRequest {
  question: string;
  /** Restrict to these documents; default: all of the user's ready documents. */
  documentIds?: string[];
}

export interface Citation {
  /** The [n] marker used in the answer text. */
  marker: number;
  documentId: string;
  documentName: string;
  version: number;
  pageStart: number | null;
  pageEnd: number | null;
  sectionPath: string;
  /** Exact text from the document, verified server-side to appear in the cited passage. */
  quote: string;
}

export interface AskResponse {
  /** not_found: the documents don't support an answer; nothing is guessed. */
  status: "answered" | "not_found";
  answer: string;
  citations: Citation[];
}
