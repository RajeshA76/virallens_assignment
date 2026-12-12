import type {
  ApiError,
  AskRequest,
  AskResponse,
  DocumentDto,
  DocumentListResponse,
  HealthResponse,
} from "@app/shared";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:4000";

/**
 * No authentication yet: every request acts as one fixed user. The API's dev auth stub reads
 * this header. Replace with real auth (cookies/session) when the API gets it.
 */
export const USER_ID = process.env.NEXT_PUBLIC_USER_ID ?? "demo-user";

export class ApiRequestError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("X-User-Id", USER_ID);
  // FormData sets its own multipart Content-Type (with boundary); only JSON bodies need one.
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");

  let res: Response;
  try {
    res = await fetch(`${API_URL}/api${path}`, { ...init, headers });
  } catch {
    throw new ApiRequestError(0, "network_error", "Can't reach the server. Is the API running?");
  }
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as ApiError | null;
    throw new ApiRequestError(
      res.status,
      body?.error.code ?? "unknown_error",
      body?.error.message ?? `Request failed (${res.status})`,
    );
  }
  return res;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json() as Promise<T>;
}

function fileForm(file: File): FormData {
  const form = new FormData();
  form.set("file", file);
  return form;
}

export const api = {
  health: () => json<HealthResponse>("/health"),

  listDocuments: () => json<DocumentListResponse>("/documents").then((r) => r.documents),
  uploadDocument: (file: File) =>
    json<DocumentDto>("/documents", { method: "POST", body: fileForm(file) }),
  replaceDocument: (id: string, file: File) =>
    json<DocumentDto>(`/documents/${id}`, { method: "PUT", body: fileForm(file) }),
  renameDocument: (id: string, name: string) =>
    json<DocumentDto>(`/documents/${id}`, { method: "PATCH", body: JSON.stringify({ name }) }),
  deleteDocument: async (id: string) => {
    await send(`/documents/${id}`, { method: "DELETE" });
  },
  /** The download needs the user header, so fetch it and hand the browser a blob. */
  downloadDocument: async (doc: DocumentDto) => {
    const blob = await (await send(`/documents/${doc.id}/file`)).blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = doc.name;
    a.click();
    URL.revokeObjectURL(url);
  },

  ask: (req: AskRequest) => json<AskResponse>("/ask", { method: "POST", body: JSON.stringify(req) }),
};
