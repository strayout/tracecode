import { apiUrl, readErrorDetail } from "./api";

export type Profile = {
  id: string;
  name: string;
  base_url: string;
  model: string;
  api_mode: "auto" | "chat" | "responses";
  configured: boolean;
  input_rate: number | null;
  output_rate: number | null;
};
export type Catalog = { profiles: Profile[]; storage: "windows" | "memory" };
export type Result = {
  ok: boolean;
  profile_id: string;
  model: string;
  name: string;
  api_mode?: string;
  duration_ms: number;
  text?: string;
  error?: string;
  usage?: { prompt_tokens: number; completion_tokens: number; total_tokens: number };
  cost_cny?: number | null;
};

export async function profilesRequest<T>(path = "", body?: object, method = body ? "POST" : "GET"): Promise<T> {
  const response = await fetch(apiUrl("/api/model-profiles" + path), {
    method, cache: "no-store", redirect: "error",
    headers: { "X-TraceCode-Client": "workbench", "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
  });
  if (response.status === 404 && !path) throw new Error("当前服务不支持模型管理，请重启新版 TraceCode 服务。");
  if (!response.ok) throw new Error(await readErrorDetail(response));
  return response.json() as Promise<T>;
}

export function savedProfile(): string {
  try { return localStorage.getItem("tracecode.profile") || "default"; }
  catch { return "default"; }
}

export function rememberProfile(id: string) {
  try { localStorage.setItem("tracecode.profile", id); } catch { /* session only */ }
}
