import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Code2,
  FilePenLine,
  Terminal,
  Wrench,
  XCircle,
} from "lucide-react";
import type { ToolCall, ToolResult } from "../types";
import { formatMs, parseAstOutput } from "../utils/format";

interface ToolCallCardProps {
  call: ToolCall;
  result?: ToolResult;
}

export function ToolCallCard({ call, result }: ToolCallCardProps) {
  const [expanded, setExpanded] = useState(
    call.name === "replace_in_file" || call.name === "run_tests" || call.name === "search_ast" || !result?.ok
  );

  const ok = result ? result.ok : true;
  const pathArg = typeof call.arguments?.path === "string" ? call.arguments.path : "";
  const queryArg = typeof call.arguments?.query === "string" ? call.arguments.query : "";
  const symbolArg = typeof call.arguments?.symbol === "string" ? call.arguments.symbol : "";

  const argSummary = pathArg || symbolArg || queryArg || "";

  const renderIcon = () => {
    if (call.name === "replace_in_file") return <FilePenLine size={14} />;
    if (call.name === "run_tests") return <Terminal size={14} />;
    if (call.name === "search_ast") return <Code2 size={14} />;
    return <Wrench size={14} />;
  };

  const renderBody = () => {
    if (call.name === "replace_in_file") {
      const oldText = String(call.arguments?.old_text ?? "");
      const newText = String(call.arguments?.new_text ?? "");
      return (
        <>
          <div className="replace-grid">
            <div className="replace-pane old">
              <div className="replace-pane-head">- old_text ({pathArg || "file"})</div>
              <pre>{oldText || "(空)"}</pre>
            </div>
            <div className="replace-pane new">
              <div className="replace-pane-head">+ new_text ({pathArg || "file"})</div>
              <pre>{newText || "(空)"}</pre>
            </div>
          </div>
          {result && (
            <div
              className="code-block"
              style={{
                background: result.ok ? "var(--green-soft)" : "var(--red-soft)",
                borderColor: result.ok ? "var(--green-border)" : "var(--red-border)",
                color: result.ok ? "#124A37" : "#8E2C1D",
              }}
            >
              {result.ok ? result.output : result.error || result.output}
            </div>
          )}
        </>
      );
    }

    if (call.name === "run_tests") {
      const out = result ? (result.ok ? result.output : result.error || result.output) : "(等待执行)";
      const exitMatch = out.match(/exit[=:\s]+(\d+)/i);
      const exitCode = exitMatch ? exitMatch[1] : result?.ok ? "0" : "1";
      return (
        <>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
            <span className="mono" style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
              pytest {typeof call.arguments?.target === "string" ? call.arguments.target : "(visible suite)"}
            </span>
            <span className={`badge ${result?.ok ? "badge-green" : "badge-red"} badge-mono`}>
              exit={exitCode}
            </span>
          </div>
          <pre className="terminal-block">{out || "(无输出)"}</pre>
        </>
      );
    }

    if (call.name === "search_ast") {
      const rows = result?.ok ? parseAstOutput(result.output) : [];
      return (
        <>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            <span className="badge badge-blue badge-mono">path: {pathArg || "."}</span>
            {symbolArg && <span className="badge badge-blue badge-mono">symbol: {symbolArg}</span>}
            <span className="badge badge-mono tabular">{rows.length} symbols</span>
          </div>
          {rows.length > 0 ? (
            <div className="ast-list">
              {rows.map((r, idx) => (
                <div key={idx} className="ast-row">
                  <span style={{ color: "var(--blue)", overflow: "hidden", textOverflow: "ellipsis" }}>
                    {r.file}
                  </span>
                  <span className="tabular" style={{ color: "var(--ink-subtle)" }}>
                    L{r.range}
                  </span>
                  <span style={{ paddingLeft: r.indent ? 14 : 0, color: "var(--ink)" }}>{r.signature}</span>
                </div>
              ))}
            </div>
          ) : (
            <pre className="code-block">
              {result ? (result.ok ? result.output || "(无匹配符号)" : result.error || result.output) : ""}
            </pre>
          )}
        </>
      );
    }

    return (
      <>
        <div>
          <div className="section-kicker" style={{ marginBottom: 4 }}>
            Arguments
          </div>
          <pre className="code-block">{JSON.stringify(call.arguments ?? {}, null, 2)}</pre>
        </div>
        {result && (
          <div>
            <div className="section-kicker" style={{ marginBottom: 4 }}>
              {result.ok ? "Output" : "Error"}
            </div>
            <pre
              className="code-block"
              style={
                result.ok
                  ? undefined
                  : {
                      background: "var(--red-soft)",
                      borderColor: "var(--red-border)",
                      color: "#8E2C1D",
                    }
              }
            >
              {result.ok ? result.output || "(空输出)" : result.error || result.output}
            </pre>
          </div>
        )}
      </>
    );
  };

  return (
    <div className="tool-card">
      <div
        className="tool-card-head"
        style={{ cursor: "pointer" }}
        onClick={() => setExpanded((v) => !v)}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          <span style={{ color: call.name === "search_ast" ? "var(--blue)" : "var(--ink)" }}>
            {renderIcon()}
          </span>
          <span className="mono" style={{ fontWeight: 700, fontSize: 12.5 }}>
            {call.name}
          </span>
          {argSummary && (
            <span
              className="mono"
              style={{
                fontSize: 11.5,
                color: "var(--ink-muted)",
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {argSummary}
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0, flexWrap: "wrap", justifyContent: "flex-end" }}>
          {result?.permission_source && (
            <span className="badge badge-blue badge-mono" title={result.permission_wait_ms ? `permission wait: ${Math.round(result.permission_wait_ms)}ms` : undefined}>
              perm: {result.permission_source}
            </span>
          )}
          {result?.artifact_path && (
            <span className="badge badge-mono" title={`Offloaded artifact: ${result.artifact_path}`}>
              artifact
            </span>
          )}
          {result?.truncated && (
            <span className="badge badge-amber">
              <AlertTriangle size={11} />
              输出截断
            </span>
          )}
          {result && (
            <span className="mono tabular" style={{ fontSize: 11, color: "var(--ink-subtle)" }}>
              {formatMs(result.duration_ms)}
            </span>
          )}
          {result &&
            (ok ? (
              <span className="badge badge-green">
                <CheckCircle2 size={11} />
                OK
              </span>
            ) : (
              <span className="badge badge-red">
                <XCircle size={11} />
                FAIL
              </span>
            ))}
        </div>
      </div>

      {expanded && <div className="tool-card-body">{renderBody()}</div>}
    </div>
  );
}
