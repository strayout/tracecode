import { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Code2,
  Compass,
  FilePenLine,
  FileText,
  Loader2,
  Plug,
  Search,
  Terminal,
  Wrench,
  XCircle,
} from "lucide-react";
import type { ToolCall, ToolResult } from "../types";
import {
  formatMs,
  isDedupedReadOutput,
  parsePytestOutcome,
  summarizeToolArg,
  toolDisplayMeta,
} from "../utils/format";

interface ToolPillProps {
  call: ToolCall;
  result?: ToolResult;
  running?: boolean;
  parallel?: boolean;
}

export function ToolPill({ call, result, running = false, parallel = false }: ToolPillProps) {
  const [expanded, setExpanded] = useState(false);

  const meta = toolDisplayMeta(call.name);
  const argPreview = summarizeToolArg(call.name, call.arguments);
  const isTestTool = call.name === "run_tests" || call.name === "pytest";
  const outputText = result ? (result.ok ? result.output : result.error || result.output) : "";
  const pytestOutcome = isTestTool && result ? parsePytestOutcome(outputText) : null;
  const deduped = !isTestTool && result ? isDedupedReadOutput(outputText) : false;

  const isError = isTestTool
    ? pytestOutcome?.state === "fail" || pytestOutcome?.state === "timeout"
    : Boolean(result && !result.ok);

  const renderIcon = () => {
    if (running) return <Loader2 size={12} className="spin" />;
    if (call.name === "read_file" || call.name === "view_file" || call.name === "list_files") {
      return <FileText size={12} />;
    }
    if (call.name === "search_text" || call.name === "grep_search" || call.name === "find_files") {
      return <Search size={12} />;
    }
    if (meta.tone === "ast") return <Code2 size={12} />;
    if (meta.tone === "explore") return <Compass size={12} />;
    if (meta.tone === "edit") return <FilePenLine size={12} />;
    if (meta.tone === "test") return <Terminal size={12} />;
    if (meta.tone === "mcp") return <Plug size={12} />;
    return <Wrench size={12} />;
  };

  return (
    <div className={`tool-pill-wrap ${expanded ? "expanded" : ""} ${isError ? "is-error" : ""}`}>
      <button
        type="button"
        className={`tool-pill tone-${meta.tone}`}
        onClick={() => setExpanded((v) => !v)}
      >
        <span className="tool-pill-icon">{renderIcon()}</span>
        <span className="tool-pill-verb">{meta.verb}</span>
        {argPreview && <span className="tool-pill-arg mono">{argPreview}</span>}

        <span className="tool-pill-right">
          {parallel && <span className="meta-micro-chip">∥</span>}
          {deduped && <span className="meta-micro-chip chip-warm">Unchanged Dedup</span>}
          {pytestOutcome && pytestOutcome.state !== "unknown" && (
            <span
              className={`pytest-badge ${
                pytestOutcome.state === "pass" ? "pass" : "fail"
              } tabular`}
            >
              {pytestOutcome.label}
            </span>
          )}
          {result && (
            <span className="tool-pill-ms tabular">{formatMs(result.duration_ms)}</span>
          )}
          {running ? null : result ? (
            isError ? (
              <XCircle size={12} className="status-err-icon" />
            ) : (
              <CheckCircle2 size={12} className="status-ok-icon" />
            )
          ) : null}
          {expanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
        </span>
      </button>

      {expanded && (
        <div className="tool-pill-body">
          {call.name === "replace_in_file" ? (
            <div className="inline-edit-diff">
              <div className="inline-edit-pane old">
                <div className="inline-edit-head">
                  - old_text {typeof call.arguments?.path === "string" ? `· ${call.arguments.path}` : ""}
                </div>
                <pre>{String(call.arguments?.old_text ?? "") || "(empty)"}</pre>
              </div>
              <div className="inline-edit-pane new">
                <div className="inline-edit-head">
                  + new_text {typeof call.arguments?.path === "string" ? `· ${call.arguments.path}` : ""}
                </div>
                <pre>{String(call.arguments?.new_text ?? "") || "(empty)"}</pre>
              </div>
            </div>
          ) : call.name === "write_file" ? (
            <div className="tool-detail-section">
              <div className="tool-detail-label">
                File Content {typeof call.arguments?.path === "string" ? `· ${call.arguments.path}` : ""}
              </div>
              <pre className="tool-detail-pre">
                {String(call.arguments?.content ?? "").slice(0, 4000) || "(empty)"}
              </pre>
            </div>
          ) : (
            <div className="tool-detail-section">
              <div className="tool-detail-label">Arguments</div>
              <pre className="tool-detail-pre">
                {JSON.stringify(call.arguments ?? {}, null, 2)}
              </pre>
            </div>
          )}

          {result && (
            <div className="tool-detail-section">
              <div className="tool-detail-label">
                Output {result.truncated ? "(truncated)" : ""}
              </div>
              <pre
                className={`tool-detail-pre ${isTestTool ? "terminal" : ""} ${
                  isError ? "error-text" : ""
                }`}
              >
                {outputText || "(no output)"}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
