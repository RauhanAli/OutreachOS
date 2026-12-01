/**
 * Browser API client. All requests go to same-origin /api/v1 (proxied to FastAPI by next.config.ts), so the
 * httpOnly auth cookies are sent automatically. On a 401 the client tries one silent refresh, then retries once.
 */

export const API_BASE = "/api/v1";
const WS_KEY = "oos.workspace";

export class ApiError extends Error {
  status: number;
  code: string;
  details?: unknown;
  fieldErrors?: { field: string; message: string }[];

  constructor(status: number, code: string, message: string, details?: unknown, fieldErrors?: { field: string; message: string }[]) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.fieldErrors = fieldErrors;
  }
}

export function getWorkspaceId(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(WS_KEY);
}

export function setWorkspaceId(id: string | null) {
  if (typeof window === "undefined") return;
  if (id) window.localStorage.setItem(WS_KEY, id);
  else window.localStorage.removeItem(WS_KEY);
}

let refreshing: Promise<boolean> | null = null;

async function refreshSession(): Promise<boolean> {
  if (!refreshing) {
    refreshing = fetch(`${API_BASE}/auth/refresh`, { method: "POST", credentials: "include" })
      .then((r) => r.ok)
      .catch(() => false)
      .finally(() => {
        setTimeout(() => (refreshing = null), 0);
      });
  }
  return refreshing;
}

type Query = Record<string, string | number | boolean | null | undefined>;

export interface RequestOptions {
  method?: string;
  body?: unknown;
  query?: Query;
  /** Skip the X-Workspace-Id header (auth and public endpoints). */
  noWorkspace?: boolean;
  signal?: AbortSignal;
}

function buildUrl(path: string, query?: Query) {
  const url = `${API_BASE}${path}`;
  if (!query) return url;
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  }
  const s = qs.toString();
  return s ? `${url}?${s}` : url;
}

async function parseError(res: Response): Promise<ApiError> {
  let code = `http_${res.status}`;
  let message = res.statusText || "Request failed";
  let details: unknown;
  let fieldErrors: { field: string; message: string }[] | undefined;
  try {
    const data = await res.json();
    const d = data?.detail;
    if (d && typeof d === "object") {
      code = d.code ?? code;
      message = d.message ?? message;
      details = d.details;
      fieldErrors = d.errors;
    } else if (typeof d === "string") {
      message = d;
    }
  } catch {
    /* non-JSON error body */
  }
  if (res.status === 429 && code === `http_429`) message = "Too many requests. Please wait a moment and try again.";
  if (res.status >= 500 && code.startsWith("http_")) message = "Something went wrong on our side. Please try again.";
  return new ApiError(res.status, code, message, details, fieldErrors);
}

export async function api<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const doFetch = () => {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (opts.body !== undefined) headers["Content-Type"] = "application/json";
    const ws = getWorkspaceId();
    if (ws && !opts.noWorkspace) headers["X-Workspace-Id"] = ws;
    return fetch(buildUrl(path, opts.query), {
      method: opts.method ?? (opts.body !== undefined ? "POST" : "GET"),
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: "include",
      signal: opts.signal,
    });
  };

  let res = await doFetch();
  if (res.status === 401 && !path.startsWith("/auth/refresh") && !path.startsWith("/auth/login")) {
    if (await refreshSession()) res = await doFetch();
  }
  if (!res.ok) {
    const err = await parseError(res);
    if (res.status === 401 && typeof window !== "undefined" && window.location.pathname.startsWith("/app")) {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      window.location.href = `/login?next=${next}`;
    }
    throw err;
  }
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") ?? "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export const get = <T>(path: string, query?: Query) => api<T>(path, { query });
export const post = <T>(path: string, body: unknown = {}) => api<T>(path, { method: "POST", body });
export const patch = <T>(path: string, body: unknown) => api<T>(path, { method: "PATCH", body });
export const put = <T>(path: string, body: unknown) => api<T>(path, { method: "PUT", body });
export const del = <T = void>(path: string) => api<T>(path, { method: "DELETE" });

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Something went wrong";
}
