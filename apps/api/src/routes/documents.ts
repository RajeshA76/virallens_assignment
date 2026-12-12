import fs from "node:fs/promises";
import path from "node:path";
import { Router, type RequestHandler } from "express";
import multer from "multer";
import { z } from "zod";
import type { DocumentDto, DocumentListResponse } from "@app/shared";
import { env } from "../config/env.js";
import { requireUser, userId } from "../middleware/auth.js";
import { HttpError } from "../middleware/error-handler.js";
import { daos } from "../dao/index.js";
import { enqueue } from "../services/indexing.js";
import { deleteIndex } from "../services/rag-client.js";
import { toDocumentDto } from "./dto.js";
import * as media from "../services/media.js";

/**
 * Documents resource. This API is the source of truth: the row holds the metadata, the original
 * file lives in MEDIA_ROOT, and the RAG index (chunks + vectors) is derived from it and linked to
 * the row with ON DELETE CASCADE.
 *
 *   GET    /api/documents             list
 *   POST   /api/documents             upload (multipart: file, [name])      -> 202, indexing
 *   GET    /api/documents/:id         metadata (poll `status` after upload)
 *   GET    /api/documents/:id/file    download the current original
 *   PATCH  /api/documents/:id         rename {name}
 *   PUT    /api/documents/:id         replace the file (new version)        -> 202, indexing
 *   POST   /api/documents/:id/reindex re-process the current file (e.g. after pipeline changes) -> 202
 *   DELETE /api/documents/:id         delete row + vectors (cascade) + files -> 204
 */
export const documentsRouter = Router();
documentsRouter.use(requireUser);

const upload = multer({
  dest: media.tmpUploadDir(),
  limits: { fileSize: env.MAX_UPLOAD_MB * 1024 * 1024, files: 1 },
});

/** multer for a single `file` field, with its errors mapped to ApiError responses. */
const singleFile: RequestHandler = (req, res, next) => {
  upload.single("file")(req, res, (err: unknown) => {
    if (err instanceof multer.MulterError) {
      return next(
        err.code === "LIMIT_FILE_SIZE"
          ? new HttpError(413, "file_too_large", `File exceeds ${env.MAX_UPLOAD_MB} MB`)
          : new HttpError(400, "invalid_upload", "Invalid upload"),
      );
    }
    next(err);
  });
};

const NameSchema = z.string().trim().min(1).max(255);
const IdSchema = z.uuid();

function parseId(raw: string | string[] | undefined): string {
  const r = IdSchema.safeParse(raw);
  if (!r.success) throw new HttpError(404, "not_found", "Document not found");
  return r.data;
}

interface ValidUpload {
  tmpPath: string;
  ext: string;
  mimeType: string;
  sizeBytes: number;
  sha256: string;
  originalName: string;
}

/**
 * Multer decodes multipart file names as Latin-1, so "Agreement · signed.pdf" arrives as
 * "Agreement Â· signed.pdf". Browsers send UTF-8: reinterpret the bytes, unless that produces
 * invalid UTF-8 (then the name really was Latin-1).
 */
function decodeFilename(name: string): string {
  const utf8 = Buffer.from(name, "latin1").toString("utf8");
  return utf8.includes("\uFFFD") ? name : utf8;
}

async function validateUpload(file: Express.Multer.File | undefined): Promise<ValidUpload> {
  if (!file) throw new HttpError(400, "validation_error", "A file is required (field `file`)");
  const ext = media.extensionOf(file.originalname);
  if (!ext) {
    await fs.rm(file.path, { force: true });
    throw new HttpError(
      415,
      "unsupported_file",
      `Unsupported file type. Supported: ${Object.keys(media.MIME_BY_EXT).join(", ")}`,
    );
  }
  if (file.size === 0) {
    await fs.rm(file.path, { force: true });
    throw new HttpError(400, "validation_error", "The file is empty");
  }
  return {
    tmpPath: file.path,
    ext,
    mimeType: media.MIME_BY_EXT[ext]!,
    sizeBytes: file.size,
    sha256: await media.sha256File(file.path),
    originalName: path.basename(decodeFilename(file.originalname)),
  };
}

async function getOwned(req: Parameters<RequestHandler>[0], res: Parameters<RequestHandler>[1]) {
  const row = await daos.documents.get(userId(res), parseId(req.params.id));
  if (!row) throw new HttpError(404, "not_found", "Document not found");
  return row;
}

documentsRouter.get("/", async (_req, res) => {
  const rows = await daos.documents.list(userId(res));
  const body: DocumentListResponse = { documents: rows.map(toDocumentDto) };
  res.json(body);
});

documentsRouter.post("/", singleFile, async (req, res) => {
  const uid = userId(res);
  const file = await validateUpload(req.file);
  try {
    const nameField: unknown = req.body?.name;
    const name = NameSchema.safeParse(nameField ?? file.originalName);
    if (!name.success) throw new HttpError(400, "validation_error", "Invalid document name");

    const id = media.newDocumentId();
    const storagePath = media.versionPath(uid, id, 1, file.ext);
    await media.moveIntoPlace(file.tmpPath, storagePath);

    const row = await daos.documents.create({
      id,
      userId: uid,
      name: name.data,
      mimeType: file.mimeType,
      sizeBytes: file.sizeBytes,
      sha256: file.sha256,
      storagePath,
    });
    if (!row) {
      await media.removeDocumentDir(uid, id);
      throw new HttpError(
        409,
        "document_exists",
        "You already have a document with this name. Replace it with PUT /api/documents/:id to upload a new version.",
      );
    }
    enqueue({ documentId: row.id, userId: uid, version: row.version });
    const body: DocumentDto = toDocumentDto(row);
    res.status(202).location(`/api/documents/${row.id}`).json(body);
  } finally {
    await fs.rm(file.tmpPath, { force: true }); // no-op once moved into place
  }
});

documentsRouter.get("/:id", async (req, res) => {
  const body: DocumentDto = toDocumentDto(await getOwned(req, res));
  res.json(body);
});

documentsRouter.get("/:id/file", async (req, res) => {
  const row = await getOwned(req, res);
  const downloadName = row.name.endsWith(path.extname(row.storagePath))
    ? row.name
    : `${row.name}${path.extname(row.storagePath)}`;
  res.type(row.mimeType);
  // Always a download: never render user-uploaded HTML in our origin.
  res.attachment(downloadName);
  res.sendFile(media.absolute(row.storagePath));
});

documentsRouter.patch("/:id", async (req, res) => {
  const id = parseId(req.params.id);
  const body = z.object({ name: NameSchema }).safeParse(req.body);
  if (!body.success) throw new HttpError(400, "validation_error", "Invalid document name");
  const row = await daos.documents.rename(userId(res), id, body.data.name);
  if (row === "conflict") throw new HttpError(409, "document_exists", "You already have a document with this name");
  if (!row) throw new HttpError(404, "not_found", "Document not found");
  const out: DocumentDto = toDocumentDto(row);
  res.json(out);
});

documentsRouter.put("/:id", singleFile, async (req, res) => {
  const uid = userId(res);
  const file = await validateUpload(req.file);
  try {
    const current = await getOwned(req, res);
    // Same bytes as the current version and it processed fine: nothing to do.
    if (file.sha256 === current.sha256 && current.status !== "failed") {
      const body: DocumentDto = toDocumentDto(current);
      res.status(200).json(body);
      return;
    }

    const nextVersion = current.version + 1;
    const storagePath = media.versionPath(uid, current.id, nextVersion, file.ext);
    await media.moveIntoPlace(file.tmpPath, storagePath);

    const row = await daos.documents.replaceFile(uid, current.id, current.version, {
      mimeType: file.mimeType,
      sizeBytes: file.sizeBytes,
      sha256: file.sha256,
      storagePath,
    });
    if (!row) {
      await media.removeFile(storagePath);
      throw new HttpError(409, "conflict", "The document changed or was deleted meanwhile; reload and retry");
    }
    // The old version is no longer referenced: delete its file now. Its chunks are never
    // searched again (questions only use the current, ready version) and are replaced when the
    // new version finishes indexing, or cleared if it fails.
    await media.removeFile(current.storagePath);

    enqueue({ documentId: row.id, userId: uid, version: row.version });
    const body: DocumentDto = toDocumentDto(row);
    res.status(202).json(body);
  } finally {
    await fs.rm(file.tmpPath, { force: true });
  }
});

documentsRouter.post("/:id/reindex", async (req, res) => {
  const uid = userId(res);
  const row = await daos.documents.markForReindex(uid, parseId(req.params.id));
  if (!row) throw new HttpError(404, "not_found", "Document not found");
  enqueue({ documentId: row.id, userId: uid, version: row.version });
  const body: DocumentDto = toDocumentDto(row);
  res.status(202).json(body);
});

documentsRouter.delete("/:id", async (req, res) => {
  const uid = userId(res);
  const row = await daos.documents.delete(uid, parseId(req.params.id));
  if (!row) throw new HttpError(404, "not_found", "Document not found");
  // 1. Metadata row is gone. With Postgres its chunks/vectors went in the same transaction
  //    (FK cascade). 2. Clear the index explicitly too, so deletion doesn't depend on which
  //    database the DAO uses (a no-op with the cascade). 3. Remove every file version.
  // If 2 or 3 fail, nothing points at the leftovers any more: no query can reach them, and the
  // startup sweep removes orphaned media folders.
  await deleteIndex(uid, row.id).catch((err: unknown) => {
    console.error(`failed to clear index for deleted document ${row.id}:`, (err as Error).name);
  });
  await media.removeDocumentDir(uid, row.id).catch((err: unknown) => {
    console.error(`failed to remove media for deleted document ${row.id}:`, (err as Error).name);
  });
  res.status(204).end();
});
