"use client";

import { useCallback, useEffect, useState } from "react";
import type { DocumentDto } from "@app/shared";
import { api } from "@/lib/api";
import { AskPanel } from "./ask-panel";
import { DocumentsPanel } from "./documents-panel";

const POLL_MS = 2000;

export function Workspace() {
  const [documents, setDocuments] = useState<DocumentDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const apply = useCallback((docs: DocumentDto[]) => {
    setDocuments(docs);
    setLoadError(null);
    setLoading(false);
    // Drop selections that are gone or no longer ready (deleted, re-processing, failed).
    const ready = new Set(docs.filter((d) => d.status === "ready").map((d) => d.id));
    setSelected((s) => new Set([...s].filter((id) => ready.has(id))));
  }, []);

  const fail = useCallback((err: unknown) => {
    setLoadError(err instanceof Error ? err.message : "Failed to load documents");
    setLoading(false);
  }, []);

  const refresh = useCallback(() => api.listDocuments().then(apply, fail), [apply, fail]);

  useEffect(() => {
    // Initial load; state is only set when the request settles.
    void api.listDocuments().then(apply, fail);
  }, [apply, fail]);

  // Poll while anything is still being processed, so status flips to ready/failed on its own.
  const processing = documents.some((d) => d.status === "processing");
  useEffect(() => {
    if (!processing) return;
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [processing, refresh]);

  function toggleSelect(id: string) {
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="flex flex-col gap-6">
      {loadError && (
        <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/40 dark:text-red-300">
          {loadError}
        </p>
      )}
      <div className="grid gap-8 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <DocumentsPanel
          documents={documents}
          loading={loading}
          selected={selected}
          onToggleSelect={toggleSelect}
          onChanged={() => void refresh()}
        />
        <AskPanel documents={documents} selected={selected} onClearSelection={() => setSelected(new Set())} />
      </div>
    </div>
  );
}
