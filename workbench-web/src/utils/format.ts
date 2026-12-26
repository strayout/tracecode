export function formatInt(n: number | undefined | null): string {
  if (n === undefined || n === null || Number.isNaN(n)) return "—";
  return Math.round(n).toLocaleString("en-US");
}

export function formatCompactTokens(n: number | undefined | null): string {
  if (n === undefined || n === null || Number.isNaN(n)) return "0";
  if (n < 1000) return String(Math.round(n));
  if (n < 1_000_000) return `${(n / 1000).toFixed(1)}k`;
  return `${(n / 1_000_000).toFixed(2)}m`;
}

export function formatPct(ratio: number | undefined | null, digits = 0): string {
  if (ratio === undefined || ratio === null || Number.isNaN(ratio)) return "—";
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function formatCny(val: number | undefined | null, digits = 3): string {
  if (val === undefined || val === null || Number.isNaN(val)) return "—";
  return `¥${val.toFixed(digits)}`;
}

export function formatMs(ms: number | undefined | null): string {
  if (ms === undefined || ms === null || Number.isNaN(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function formatBytes(bytes: number | undefined | null): string {
  if (bytes === undefined || bytes === null || Number.isNaN(bytes)) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatRelativeTime(iso: string | undefined | null): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 30) return `${diffDay}d ago`;
  return new Date(ts).toLocaleDateString();
}

export function computeCacheHitRate(
  cachedPromptTokens: number | undefined | null,
  promptTokens: number | undefined | null
): number | null {
  if (!promptTokens || promptTokens <= 0) return null;
  if (cachedPromptTokens === undefined || cachedPromptTokens === null || cachedPromptTokens < 0) {
    return null;
  }
  return Math.max(0, Math.min(1, cachedPromptTokens / promptTokens));
}

export function compactionLabel(level: string): string {
  switch (level) {
    case "L1_offload":
      return "L1";
    case "L2_micro":
      return "L2";
    case "L3_summary":
      return "L3";
    case "L4_reactive":
      return "L4";
    default:
      return level.replace(/_.*$/, "") || level;
  }
}

export function downloadTextFile(filename: string, content: string): void {
  const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export function createClientRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `wb-${crypto.randomUUID()}`;
  }
  return `wb-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

export interface PytestOutcome {
  state: "pass" | "fail" | "timeout" | "unknown";
  exitCode: string | null;
  label: string;
}

/**
 * Strictly parse pytest status from real exit-code markers in tool output.
 * Never trust res.ok alone, because a nonzero pytest exit or timeout can still wrap text.
 */
export function parsePytestOutcome(output: string | undefined | null): PytestOutcome {
  const text = (output ?? "").trimStart();
  if (!text) return { state: "unknown", exitCode: null, label: "NO OUTPUT" };
  if (/^\[TIMEOUT\b/.test(text)) {
    return { state: "timeout", exitCode: "TIMEOUT", label: "TIMEOUT" };
  }
  const exitMatch = text.match(/^\[EXIT=(-?\d+)\b/);
  if (exitMatch) {
    const code = exitMatch[1];
    if (code === "0") {
      return { state: "pass", exitCode: "0", label: "PASS · EXIT 0" };
    }
    return { state: "fail", exitCode: code, label: `FAIL · EXIT ${code}` };
  }
  return { state: "unknown", exitCode: null, label: "UNVERIFIED" };
}

export function isDedupedReadOutput(output: string | undefined | null): boolean {
  if (!output) return false;
  return /\[(?:file_)?unchanged[:\s]|dedup(?:ed|licated)?|already in context|not modified since last read/i.test(
    output
  );
}

export interface ToolDisplayMeta {
  verb: string;
  tone: "read" | "edit" | "test" | "ast" | "explore" | "mcp" | "default";
}

export function toolDisplayMeta(toolName: string): ToolDisplayMeta {
  switch (toolName) {
    case "read_file":
    case "view_file":
    case "list_files":
    case "get_file_outline":
      return { verb: "Read", tone: "read" };
    case "search_text":
    case "grep_search":
    case "find_files":
      return { verb: "Search", tone: "read" };
    case "search_ast":
    case "get_symbol":
    case "ast_outline":
      return { verb: "AST", tone: "ast" };
    case "explore_subagent":
    case "explore_codebase":
    case "explore":
      return { verb: "Explore", tone: "explore" };
    case "replace_in_file":
    case "edit_file":
    case "apply_patch":
      return { verb: "Edit", tone: "edit" };
    case "write_file":
    case "create_file":
      return { verb: "Write", tone: "edit" };
    case "run_tests":
    case "pytest":
      return { verb: "Pytest", tone: "test" };
    default:
      if (toolName.startsWith("mcp_") || toolName.includes("__")) {
        return { verb: "MCP", tone: "mcp" };
      }
      return { verb: toolName, tone: "default" };
  }
}

export function summarizeToolArg(
  toolName: string,
  args: Record<string, unknown> | undefined
): string {
  if (!args) return "";
  if (typeof args.path === "string" && args.path) {
    const start = args.start_line;
    const end = args.end_line;
    if (typeof start === "number" && typeof end === "number") {
      return `${args.path} (${start}–${end})`;
    }
    return args.path;
  }
  if (typeof args.target === "string" && args.target) return args.target;
  if (typeof args.symbol === "string" && args.symbol) return args.symbol;
  if (typeof args.query === "string" && args.query) return `"${args.query}"`;
  if (typeof args.pattern === "string" && args.pattern) return `"${args.pattern}"`;
  if (typeof args.prompt === "string" && args.prompt) {
    return args.prompt.length > 64 ? `${args.prompt.slice(0, 64)}…` : args.prompt;
  }
  if (toolName === "run_tests") return "(default suite)";
  const keys = Object.keys(args);
  if (keys.length === 0) return "";
  const firstVal = args[keys[0]];
  const preview = typeof firstVal === "string" ? firstVal : JSON.stringify(firstVal);
  return `${keys[0]}: ${preview.length > 48 ? `${preview.slice(0, 48)}…` : preview}`;
}

export interface DiffLine {
  kind: "meta" | "hunk" | "add" | "del" | "ctx";
  text: string;
  oldNum: number | null;
  newNum: number | null;
}

export interface DiffFileSection {
  filename: string;
  additions: number;
  deletions: number;
  lines: DiffLine[];
}

export function parseUnifiedDiff(patchDiff: string): DiffFileSection[] {
  if (!patchDiff || !patchDiff.trim()) return [];
  const rawLines = patchDiff.replace(/\r\n/g, "\n").split("\n");
  const sections: DiffFileSection[] = [];
  let current: DiffFileSection | null = null;
  let oldLine = 0;
  let newLine = 0;

  for (const line of rawLines) {
    if (line.startsWith("diff --git ")) {
      if (current) sections.push(current);
      const match = line.match(/^diff --git a\/(.+?) b\/(.+)$/);
      const filename = match ? match[2] : line.replace("diff --git ", "");
      current = { filename, additions: 0, deletions: 0, lines: [] };
      current.lines.push({ kind: "meta", text: line, oldNum: null, newNum: null });
      continue;
    }

    if (!current) {
      current = { filename: "patch", additions: 0, deletions: 0, lines: [] };
    }

    if (
      line.startsWith("index ") ||
      line.startsWith("--- ") ||
      line.startsWith("+++ ") ||
      line.startsWith("new file mode") ||
      line.startsWith("deleted file mode")
    ) {
      if (line.startsWith("+++ b/")) {
        const path = line.slice(6).trim();
        if (path && current.filename === "patch") current.filename = path;
      }
      current.lines.push({ kind: "meta", text: line, oldNum: null, newNum: null });
      continue;
    }

    if (line.startsWith("@@")) {
      const m = line.match(/@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
      if (m) {
        oldLine = Number.parseInt(m[1], 10);
        newLine = Number.parseInt(m[2], 10);
      }
      current.lines.push({ kind: "hunk", text: line, oldNum: null, newNum: null });
      continue;
    }

    if (line.startsWith("+")) {
      current.additions += 1;
      current.lines.push({ kind: "add", text: line, oldNum: null, newNum: newLine });
      newLine += 1;
      continue;
    }

    if (line.startsWith("-")) {
      current.deletions += 1;
      current.lines.push({ kind: "del", text: line, oldNum: oldLine, newNum: null });
      oldLine += 1;
      continue;
    }

    if (line === "" && current.lines.length === 0) continue;
    current.lines.push({
      kind: "ctx",
      text: line,
      oldNum: oldLine > 0 ? oldLine : null,
      newNum: newLine > 0 ? newLine : null,
    });
    if (oldLine > 0) oldLine += 1;
    if (newLine > 0) newLine += 1;
  }

  if (current) sections.push(current);
  return sections;
}

export function extractTurnPrompt(
  explicitPrompt: string | undefined,
  tracePrompt: string | undefined,
  taskId: string
): string {
  if (explicitPrompt && explicitPrompt.trim()) return explicitPrompt.trim();
  if (tracePrompt && tracePrompt.trim()) return tracePrompt.trim();
  return taskId;
}

export function basenameFromPath(fullPath: string): string {
  const parts = fullPath.split(/[\\/]/).filter(Boolean);
  return parts.length > 0 ? parts[parts.length - 1] : fullPath;
}
