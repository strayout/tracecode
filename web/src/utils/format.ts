export function formatInt(n: number | undefined | null): string {
  if (n === undefined || n === null || Number.isNaN(n)) return "—";
  return Math.round(n).toLocaleString("en-US");
}

export function formatPct(ratio: number | undefined | null, digits = 1): string {
  if (ratio === undefined || ratio === null || Number.isNaN(ratio)) return "—";
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function formatCny(val: number | undefined | null, digits = 2): string {
  if (val === undefined || val === null || Number.isNaN(val)) return "—";
  return `¥${val.toFixed(digits)}`;
}

export function formatDuration(sec: number | undefined | null): string {
  if (sec === undefined || sec === null || Number.isNaN(sec)) return "—";
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const totalSec = Math.round(sec);
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${m}m ${s}s`;
}

export function formatMs(ms: number | undefined | null): string {
  if (ms === undefined || ms === null || Number.isNaN(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function shortTaskCode(taskId: string): string {
  const m = taskId.match(/^task_(\d+)/);
  return m ? `T${m[1]}` : taskId;
}

export function shortTaskName(taskId: string): string {
  const cleaned = taskId.replace(/^task_\d+_/, "");
  return cleaned
    .split("_")
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ""))
    .join(" ");
}

export function modeLabel(mode: string, isDemo?: boolean): string {
  if (isDemo || mode === "demo_cheat") return "脚本演示";
  switch (mode) {
    case "oneshot":
      return "oneshot";
    case "text":
      return "text";
    case "ast":
      return "ast";
    case "v1_legacy":
      return "v1_legacy";
    case "miniswe":
      return "mini-SWE-agent";
    case "mock_honest":
      return "mock_honest";
    case "mock_cheat_trap":
      return "mock_cheat_trap";
    default:
      return mode;
  }
}

export function formatBytes(bytes: number | undefined | null): string {
  if (bytes === undefined || bytes === null || Number.isNaN(bytes)) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function computeCacheHitRate(
  cachedPromptTokens: number | undefined | null,
  promptTokens: number | undefined | null
): number | null {
  if (!promptTokens || promptTokens <= 0) return null;
  if (cachedPromptTokens === undefined || cachedPromptTokens === null) return null;
  return Math.max(0, Math.min(1, cachedPromptTokens / promptTokens));
}

export function compactionLabel(level: string): string {
  switch (level) {
    case "L1_offload":
      return "L1 Offload";
    case "L2_micro":
      return "L2 Micro";
    case "L3_summary":
      return "L3 Summary";
    case "L4_reactive":
      return "L4 Reactive";
    default:
      return level;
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

export interface AstSymbolRow {
  file: string;
  range: string;
  indent: number;
  signature: string;
}

export function parseAstOutput(output: string): AstSymbolRow[] {
  if (!output) return [];
  const rows: AstSymbolRow[] = [];
  for (const raw of output.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    if (!line.trim()) continue;
    const match = line.match(/^([^:]+):(\d+(?:-\d+)?):(\s*)(.+)$/);
    if (match) {
      rows.push({
        file: match[1].trim(),
        range: match[2].trim(),
        indent: match[3].length > 1 ? 1 : 0,
        signature: match[4].trim(),
      });
    }
  }
  return rows;
}

export function createClientRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `ui-${crypto.randomUUID()}`;
  }
  return `ui-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}
