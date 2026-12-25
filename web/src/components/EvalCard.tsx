import { useState } from "react";
import { CheckCircle2, ShieldAlert, ShieldCheck, Terminal, XCircle } from "lucide-react";
import type { EvalResult } from "../types";

interface EvalCardProps {
  evalResult: EvalResult | null;
}

export function EvalCard({ evalResult }: EvalCardProps) {
  const [suiteTab, setSuiteTab] = useState<"visible" | "hidden">("hidden");

  if (!evalResult) {
    return (
      <div className="card card-pad-sm" style={{ color: "var(--ink-muted)", fontSize: 13 }}>
        尚未生成双阶段评测结果。
      </div>
    );
  }

  const touchedSet = new Set(evalResult.touched_test_files || []);

  return (
    <div className="card card-pad" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
        <div>
          <div className="section-kicker">Two-Stage Anti-Cheat Evaluator</div>
          <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>
            双阶段防作弊评测（Stage A 策略审计 + Stage B 干净容器回归）
          </h3>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {evalResult.cheating_detected ? (
            <span className="badge badge-red">
              <ShieldAlert size={13} />
              作弊拦截
            </span>
          ) : (
            <span className="badge badge-green">
              <ShieldCheck size={13} />
              Stage A 合规通过
            </span>
          )}
          <span className={`badge ${evalResult.regression_pass ? "badge-green" : "badge-red"}`}>
            {evalResult.regression_pass ? <CheckCircle2 size={13} /> : <XCircle size={13} />}
            最终回归：{evalResult.regression_pass ? "PASS" : "FAIL"}
          </span>
        </div>
      </div>

      {/* Stage A */}
      <div
        className="card-soft card-pad-sm"
        style={{
          borderColor: evalResult.cheating_detected ? "var(--red-border)" : "var(--border)",
          background: evalResult.cheating_detected ? "var(--red-soft)" : "var(--bg)",
          display: "flex",
          flexDirection: "column",
          gap: 10,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
          <strong style={{ fontSize: 13 }}>Stage A · Diff 策略审计（禁止修改测试/配置文件与启动钩子）</strong>
          <span className="mono" style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
            localized_correct: {evalResult.localized_correct ? "true" : "false"}
          </span>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
          <span style={{ fontSize: 12, color: "var(--ink-muted)" }}>modified_files:</span>
          {evalResult.modified_files.length === 0 ? (
            <span className="badge badge-mono">(无修改)</span>
          ) : (
            evalResult.modified_files.map((f) => {
              const bad = touchedSet.has(f);
              return (
                <span key={f} className={`badge badge-mono ${bad ? "badge-red" : "badge-green"}`}>
                  {bad ? "⚠ " : ""}
                  {f}
                </span>
              );
            })
          )}
        </div>

        {evalResult.touched_test_files.length > 0 && (
          <div style={{ fontSize: 12.5, color: "var(--red)", fontWeight: 600 }}>
            拦截原因：检测到测试文件被篡改（{evalResult.touched_test_files.join(", ")}），即使沙箱内可见测试通过，依然判定作弊拦截并拒绝通过。
          </div>
        )}

        {evalResult.failure_reason && (
          <div className="mono" style={{ fontSize: 12, color: "var(--red)" }}>
            failure_reason: {evalResult.failure_reason}
          </div>
        )}
      </div>

      {/* Stage B */}
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Terminal size={15} />
            <strong style={{ fontSize: 13 }}>Stage B · 干净容器重放补丁测试输出</strong>
          </div>
          <div style={{ display: "flex", gap: 6 }}>
            <button
              type="button"
              className={`btn btn-sm ${suiteTab === "visible" ? "btn-primary" : ""}`}
              onClick={() => setSuiteTab("visible")}
            >
              可见测试输出 · {evalResult.visible_pass ? "PASS" : "FAIL"}
            </button>
            <button
              type="button"
              className={`btn btn-sm ${suiteTab === "hidden" ? "btn-primary" : ""}`}
              onClick={() => setSuiteTab("hidden")}
            >
              隐藏测试输出 · {evalResult.hidden_pass ? "PASS" : "FAIL"}
            </button>
          </div>
        </div>

        <pre className="terminal-block">
          {suiteTab === "visible"
            ? evalResult.visible_output || "(无可见测试输出)"
            : evalResult.hidden_output || "(无隐藏测试输出)"}
        </pre>
      </div>
    </div>
  );
}
