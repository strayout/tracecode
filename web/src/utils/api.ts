/** Resolve API and SSE URLs cleanly across Vite dev, FastAPI web, offline single-file, and Tauri 2 desktop. */

export const DEFAULT_TAURI_API_BASE = "http://127.0.0.1:8799";

export function isTauriRuntime(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as unknown as Record<string, unknown>;
  return Boolean(w.__TAURI_INTERNALS__ || w.__TAURI__);
}

export function apiUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  if (isTauriRuntime()) {
    return `${DEFAULT_TAURI_API_BASE}${normalized}`;
  }
  return normalized;
}
