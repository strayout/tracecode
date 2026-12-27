import { useRef, useState } from "react";
import { Download, FlaskConical, Loader2, RotateCw } from "lucide-react";
import { apiUrl, readErrorDetail } from "../utils/api";
import { downloadTextFile } from "../utils/format";
import "./PatchVerification.css";

type Evidence = { cases: Record<string, "passed" | "failed" | "skipped" | "missing"> };
const caseLabel = (state?: string) => ({passed: '通过', failed: '失败', skipped: '跳过', missing: '缺失'}[state ?? ''] ?? '未收集');

const verdicts = {
  fixed: "已修复失败的测试",
  clean: "验证通过，原项目测试已全部通过",
  failed: "应用补丁后仍有测试失败",
  inconclusive: "测试结果不完整",
};
export type VerificationReport = {
  before: Evidence;
  after: Evidence;
  fixed: string[];
  missing: string[];
  regressions: string[];
  target: string;
  verdict: keyof typeof verdicts;
  snapshot_sha256: string;
  patch_sha256: string;
};

function counts({ cases }: Evidence) {
  const all = Object.values(cases);
  return all.filter(x => x === "passed").length + "/" + all.length;
}

export function PatchVerification({ runId, projectId, disabled, busy, setBusy, report, setReport }: {
  runId: string;
  projectId: string;
  disabled: boolean;
  busy: boolean;
  setBusy: (value: boolean) => void;
  report: VerificationReport | null;
  setReport: (value: VerificationReport | null) => void;
}) {
  const [error, setError] = useState("");
  const pending = useRef(false);

  async function verify() {
    if (disabled || busy || pending.current) return;
    pending.current = true;
    setBusy(true);
    setReport(null);
    setError("");
    try {
      const res = await fetch(apiUrl("/api/runs/" + encodeURIComponent(runId) + "/verify"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId }),
      });
      if (!res.ok) throw new Error(await readErrorDetail(res));
      setReport(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "验证未能执行。");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="patch-check" aria-label="补丁验证" aria-busy={busy}>
      <div className="patch-check-head">
        <FlaskConical size={14} />
        <strong>隔离验证</strong>
        <button className="btn-ghost-sm" type="button" onClick={verify} disabled={disabled || busy}>
          {busy ? <Loader2 size={12} className="spin" /> : report && <RotateCw size={12} />}
          {busy ? "验证中…" : report ? "重新验证" : "验证补丁"}
        </button>
      </div>
      <div role="status">
        {error && <span className="patch-error">{error}</span>}
        {!error && !report && (busy
          ? "正在独立容器中分别测试修改前后的代码…"
          : "在 Docker 中对比原项目与补丁副本，不调用模型，也不写入项目。")}
        {report && (
          <>
            <div className="patch-verdict" data-verdict={report.verdict}>{verdicts[report.verdict]}</div>
            <div>应用前将核对项目快照和补丁是否与报告一致。</div>
            <div className="patch-summary tabular">
              <span>{counts(report.before)} → {counts(report.after)} 通过</span>
              <button type="button" className="btn-subtle-sm" onClick={() =>
                downloadTextFile(runId + ".verification.json", JSON.stringify(report, null, 2))}>
                <Download size={12} /> 导出报告
              </button>
            </div>
            <details>
              <summary>{report.fixed.length} 修复 · {report.regressions.length} 退化 · {report.missing.length} 缺失</summary>
              <div className="patch-cases mono">
                <p>pytest {report.target || "（全部）"} · 快照 {report.snapshot_sha256.slice(0, 10)}</p>
                {Array.from(new Set([...Object.keys(report.before.cases), ...Object.keys(report.after.cases)]))
                  .filter(k => report.before.cases[k] !== report.after.cases[k] || report.after.cases[k] === "failed")
                  .map(k => <p key={k}>{k}<br />{caseLabel(report.before.cases[k])} → {caseLabel(report.after.cases[k])}</p>)}
              </div>
            </details>
          </>
        )}
      </div>
    </section>
  );
}
