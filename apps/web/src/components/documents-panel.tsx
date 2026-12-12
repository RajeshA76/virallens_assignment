"use client";

import { useRef, useState, type DragEvent } from "react";
import type { DocumentDto } from "@app/shared";
import { api, ApiRequestError } from "@/lib/api";

const ACCEPT = ".pdf,.docx,.pptx,.html,.md";

interface Props {
  documents: DocumentDto[];
  loading: boolean;
  selected: Set<string>;
  onToggleSelect: (id: string) => void;
  onChanged: () => void;
}

export function DocumentsPanel({ documents, loading, selected, onToggleSelect, onChanged }: Props) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  async function run(label: string, fn: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setBusy(null);
      onChanged();
    }
  }

  async function uploadOne(file: File) {
    try {
      await api.uploadDocument(file);
    } catch (err) {
      // Same name already uploaded: offer to store it as a new version of that document.
      const existing = documents.find((d) => d.name === file.name);
      if (err instanceof ApiRequestError && err.code === "document_exists" && existing) {
        if (confirm(`"${file.name}" already exists. Upload this file as a new version?`)) {
          await api.replaceDocument(existing.id, file);
        }
        return;
      }
      throw err;
    }
  }

  function upload(files: FileList | File[]) {
    const list = Array.from(files);
    if (list.length === 0) return;
    void run("upload", async () => {
      for (const file of list) await uploadOne(file);
    });
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    upload(e.dataTransfer.files);
  }

  return (
    <section className="flex flex-col gap-4">
      <div className="flex items-baseline justify-between">
        <h2 className="text-lg font-semibold">Documents</h2>
        <span className="text-xs text-zinc-500">{documents.length} total</span>
      </div>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => inputRef.current?.click()}
        className={`flex cursor-pointer flex-col items-center gap-1 rounded-xl border-2 border-dashed px-4 py-6 text-center text-sm transition ${
          dragging
            ? "border-blue-500 bg-blue-50 dark:bg-blue-950/30"
            : "border-zinc-300 hover:border-zinc-400 dark:border-zinc-700 dark:hover:border-zinc-500"
        }`}
      >
        <span className="font-medium">
          {busy === "upload" ? "Uploading…" : "Drop files here or click to upload"}
        </span>
        <span className="text-xs text-zinc-500">PDF, DOCX, PPTX, HTML, Markdown</span>
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPT}
          multiple
          hidden
          onChange={(e) => {
            if (e.target.files) upload(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      {error && (
        <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/40 dark:text-red-300">
          {error}
        </p>
      )}

      {loading && documents.length === 0 ? (
        <p className="text-sm text-zinc-500">Loading…</p>
      ) : documents.length === 0 ? (
        <p className="text-sm text-zinc-500">No documents yet. Upload one to start asking questions.</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {documents.map((doc) => (
            <DocumentRow
              key={doc.id}
              doc={doc}
              selected={selected.has(doc.id)}
              disabled={busy !== null}
              onToggleSelect={() => onToggleSelect(doc.id)}
              onReplace={(file) => void run(doc.id, () => api.replaceDocument(doc.id, file))}
              onRename={(name) => void run(doc.id, () => api.renameDocument(doc.id, name))}
              onDownload={() => void run(doc.id, () => api.downloadDocument(doc))}
              onDelete={() => {
                if (confirm(`Delete "${doc.name}"? The file and everything extracted from it will be removed.`)) {
                  void run(doc.id, () => api.deleteDocument(doc.id));
                }
              }}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

interface RowProps {
  doc: DocumentDto;
  selected: boolean;
  disabled: boolean;
  onToggleSelect: () => void;
  onReplace: (file: File) => void;
  onRename: (name: string) => void;
  onDownload: () => void;
  onDelete: () => void;
}

function DocumentRow({ doc, selected, disabled, onToggleSelect, onReplace, onRename, onDownload, onDelete }: RowProps) {
  const replaceRef = useRef<HTMLInputElement>(null);
  const ready = doc.status === "ready";

  return (
    <li className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          className="mt-1"
          checked={selected}
          disabled={!ready}
          onChange={onToggleSelect}
          title={ready ? "Only ask about selected documents" : "Available once processed"}
          aria-label={`Select ${doc.name}`}
        />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="truncate font-medium" title={doc.name}>
              {doc.name}
            </span>
            <StatusBadge status={doc.status} />
          </div>
          <p className="mt-0.5 text-xs text-zinc-500">
            v{doc.version} · {formatBytes(doc.sizeBytes)}
            {doc.pageCount !== null && ` · ${doc.pageCount} page${doc.pageCount === 1 ? "" : "s"}`}
            {doc.chunkCount !== null && ` · ${doc.chunkCount} passages`}
            {` · ${new Date(doc.updatedAt).toLocaleString()}`}
          </p>
          {doc.status === "failed" && doc.error && (
            <p className="mt-1 text-xs text-red-600 dark:text-red-400">{doc.error}</p>
          )}
        </div>
      </div>

      <div className="mt-2 flex flex-wrap gap-1 pl-7">
        <RowButton disabled={disabled} onClick={() => replaceRef.current?.click()}>
          New version
        </RowButton>
        <RowButton
          disabled={disabled}
          onClick={() => {
            const name = prompt("Rename document", doc.name)?.trim();
            if (name && name !== doc.name) onRename(name);
          }}
        >
          Rename
        </RowButton>
        <RowButton disabled={disabled} onClick={onDownload}>
          Download
        </RowButton>
        <RowButton disabled={disabled} onClick={onDelete} danger>
          Delete
        </RowButton>
        <input
          ref={replaceRef}
          type="file"
          accept={ACCEPT}
          hidden
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) onReplace(file);
            e.target.value = "";
          }}
        />
      </div>
    </li>
  );
}

function RowButton({
  children,
  onClick,
  disabled,
  danger,
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled: boolean;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`rounded-md px-2 py-1 text-xs font-medium transition disabled:opacity-40 ${
        danger
          ? "text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
          : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"
      }`}
    >
      {children}
    </button>
  );
}

function StatusBadge({ status }: { status: DocumentDto["status"] }) {
  const styles = {
    processing: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300",
    ready: "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300",
    failed: "bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300",
  }[status];
  return (
    <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${styles}`}>
      {status === "processing" && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
      {status}
    </span>
  );
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
