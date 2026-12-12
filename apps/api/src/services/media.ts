import { createHash, randomUUID } from "node:crypto";
import { createReadStream } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { env } from "../config/env.js";

/**
 * Original files live under MEDIA_ROOT:
 *   media/<userId>/<documentId>/v<version><ext>
 * One folder per document, so deleting a document is removing one folder. Path segments are
 * only server-generated ids and validated user ids, never user-supplied file names.
 */

const TMP_DIR = path.join(env.MEDIA_ROOT, ".tmp");

export const MIME_BY_EXT: Record<string, string> = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  ".html": "text/html",
  ".md": "text/markdown",
};

export function extensionOf(filename: string): string | null {
  const ext = path.extname(filename).toLowerCase();
  return ext in MIME_BY_EXT ? ext : null;
}

export async function ensureMediaDirs(): Promise<void> {
  await fs.mkdir(TMP_DIR, { recursive: true });
}

/** Where multer writes uploads before we know they're valid (same filesystem: rename is atomic). */
export function tmpUploadDir(): string {
  return TMP_DIR;
}

export function documentDir(userId: string, documentId: string): string {
  return path.join(userId, documentId);
}

export function versionPath(userId: string, documentId: string, version: number, ext: string): string {
  return path.join(documentDir(userId, documentId), `v${version}${ext}`);
}

export function absolute(relative: string): string {
  const abs = path.resolve(env.MEDIA_ROOT, relative);
  if (!abs.startsWith(env.MEDIA_ROOT + path.sep)) throw new Error("path escapes MEDIA_ROOT");
  return abs;
}

/** Move an uploaded temp file to its permanent relative path. */
export async function moveIntoPlace(tmpFile: string, relative: string): Promise<void> {
  const dest = absolute(relative);
  await fs.mkdir(path.dirname(dest), { recursive: true });
  await fs.rename(tmpFile, dest);
}

export async function removeFile(relative: string): Promise<void> {
  await fs.rm(absolute(relative), { force: true });
}

/** Remove a document's whole folder (every version). */
export async function removeDocumentDir(userId: string, documentId: string): Promise<void> {
  await fs.rm(absolute(documentDir(userId, documentId)), { recursive: true, force: true });
  // Drop the user folder too once it's empty.
  await fs.rmdir(absolute(userId)).catch(() => undefined);
}

export async function sha256File(file: string): Promise<string> {
  const hash = createHash("sha256");
  for await (const chunk of createReadStream(file)) hash.update(chunk as Buffer);
  return hash.digest("hex");
}

export function newDocumentId(): string {
  return randomUUID();
}

/**
 * Remove media folders whose document row no longer exists (e.g. the process died between
 * deleting the row and deleting the folder) and stale temp uploads. Run at startup.
 */
export async function sweepOrphans(existingIds: Set<string>): Promise<number> {
  let removed = 0;
  const users = await fs.readdir(env.MEDIA_ROOT, { withFileTypes: true }).catch(() => []);
  for (const user of users) {
    if (!user.isDirectory()) continue;
    if (user.name === ".tmp") {
      for (const f of await fs.readdir(TMP_DIR)) await fs.rm(path.join(TMP_DIR, f), { force: true });
      continue;
    }
    const userDir = path.join(env.MEDIA_ROOT, user.name);
    for (const doc of await fs.readdir(userDir, { withFileTypes: true })) {
      if (doc.isDirectory() && !existingIds.has(doc.name)) {
        await fs.rm(path.join(userDir, doc.name), { recursive: true, force: true });
        removed++;
      }
    }
    await fs.rmdir(userDir).catch(() => undefined);
  }
  return removed;
}
