import type { DocumentDto } from "@app/shared";
import type { Document } from "../dao/index.js";

/** Domain -> API contract. Internal fields (userId, sha256, storagePath) never leave the API. */
export function toDocumentDto(d: Document): DocumentDto {
  return {
    id: d.id,
    name: d.name,
    mimeType: d.mimeType,
    sizeBytes: d.sizeBytes,
    version: d.version,
    status: d.status,
    error: d.error,
    pageCount: d.pageCount,
    chunkCount: d.chunkCount,
    createdAt: d.createdAt.toISOString(),
    updatedAt: d.updatedAt.toISOString(),
  };
}
