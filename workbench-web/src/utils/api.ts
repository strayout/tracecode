import type { HealthResponse } from "../types";

export const DEFAULT_TAURI_API_BASE = "http://127.0.0.1:8799";

function desktopBase(): string {
  const port = (window as Window & { __TRACECODE_PORT__?: number }).__TRACECODE_PORT__;
  return port === 18799 || port === 18800 ? `http://127.0.0.1:${port}` : DEFAULT_TAURI_API_BASE;
}

export function isTauriRuntime(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as unknown as Record<string, unknown>;
  return Boolean(w.__TAURI_INTERNALS__ || w.__TAURI__);
}

export function apiUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  if (isTauriRuntime()) {
    return `${desktopBase()}${normalized}`;
  }
  return normalized;
}

export function consoleUrl(): string {
  if (isTauriRuntime()) {
    return `${desktopBase()}/console`;
  }
  return "/console";
}

export function getTauriInvoke():
  | ((cmd: string, args?: Record<string, unknown>) => Promise<unknown>)
  | null {
  if (typeof window === "undefined") return null;
  const internals = (
    window as unknown as {
      __TAURI_INTERNALS__?: {
        invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
      };
    }
  ).__TAURI_INTERNALS__;
  return typeof internals?.invoke === "function" ? internals.invoke.bind(internals) : null;
}

export async function probeHealthWithRetries(
  isCancelled: () => boolean,
  maxAttempts = isTauriRuntime() ? 30 : 10
): Promise<HealthResponse | null> {
  if (!isTauriRuntime() && typeof window !== "undefined" && window.location.protocol === "file:") {
    return null;
  }

  for (let attempt = 1; attempt <= maxAttempts && !isCancelled(); attempt++) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 2500);
    try {
      const res = await fetch(apiUrl("/api/health"), { signal: controller.signal });
      if (res.ok) {
        const data = (await res.json()) as HealthResponse | null;
        if (data?.service === "tracecode" && data.status === "ok" &&
            (!isTauriRuntime() || (data.dynamic_escalation && data.model_profiles))) {
          return data;
        }
      }
    } catch {
      // Backend sidecar may still be warming up during cold start.
    } finally {
      window.clearTimeout(timer);
    }

    if (attempt < maxAttempts && !isCancelled()) {
      const delay = isTauriRuntime() ? 1000 : 500;
      await new Promise((resolve) => window.setTimeout(resolve, delay));
    }
  }

  return null;
}

export async function readErrorDetail(resp: Response): Promise<string> {
  try {
    const text = await resp.text();
    if (!text) return `HTTP ${resp.status}`;
    try {
      const parsed = JSON.parse(text) as { detail?: unknown; error?: unknown; message?: unknown };
      const msg = parsed.detail ?? parsed.error ?? parsed.message;
      if (typeof msg === "string" && msg.trim()) return msg;
      if (msg !== undefined) return JSON.stringify(msg);
    } catch {
      // Plain text body.
    }
    return text;
  } catch {
    return `HTTP ${resp.status}`;
  }
}
