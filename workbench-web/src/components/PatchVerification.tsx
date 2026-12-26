import { useRef, useState } from "react";
import { Download, FlaskConical, Loader2, RotateCw } from "lucide-react";
import { apiUrl, readErrorDetail } from "../utils/api";
import { downloadTextFile } from "../utils/format";
import "./PatchVerification.css";

type Evidence = { cases: Record<string, "passed" | "failed" | "skipped" | "missing"> };
const verdicts = {
  fixed: "Failing tests fixed",
  clean: "Passed · baseline already green",
  failed: "Patch still fails tests",
  inconclusive: "Incomplete test evidence",
};
type Report = {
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

export function PatchVerification({ runId, projectId, disabled }: {
  runId: string;
  projectId: string;
  disabled: boolean;
}) {
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);

  async function verify() {
    if (pending.current) return;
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
      setError(err instanceof Error ? err.message : "Could not run verification.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="patch-check" aria-label="Patch verification" aria-busy={busy}>
      <div className="patch-check-head">
        <FlaskConical size={14} />
        <strong>Clean verification</strong>
        <button className="btn-ghost-sm" type="button" onClick={verify} disabled={disabled || busy}>
          {busy ? <Loader2 size={12} className="spin" /> : report && <RotateCw size={12} />}
          {busy ? "Testing…" : report ? "Run again" : "Verify patch"}
        </button>
      </div>
      <div role="status">
        {error && <span className="patch-error">{error}</span>}
        {!error && !report && (busy
          ? "Running pytest before and after the patch in separate containers…"
          : "Compare the current project with its patched copy in Docker. No model calls or project writes.")}
        {report && (
          <>
            <div className="patch-verdict" data-verdict={report.verdict}>{verdicts[report.verdict]}</div>
            <div className="patch-summary tabular">
              <span>{counts(report.before)} → {counts(report.after)} passed</span>
              <button type="button" className="btn-subtle-sm" onClick={() =>
                downloadTextFile(runId + ".verification.json", JSON.stringify(report, null, 2))}>
                <Download size={12} /> Evidence
              </button>
            </div>
            <details>
              <summary>{report.fixed.length} fixed · {report.regressions.length} regressed · {report.missing.length} lost</summary>
              <div className="patch-cases mono">
                <p>pytest {report.target || "(all)"} · snapshot {report.snapshot_sha256.slice(0, 10)}</p>
                {Array.from(new Set([...Object.keys(report.before.cases), ...Object.keys(report.after.cases)]))
                  .filter(k => report.before.cases[k] !== report.after.cases[k] || report.after.cases[k] === "failed")
                  .map(k => <p key={k}>{k}<br />{report.before.cases[k] ?? "absent"} → {report.after.cases[k] ?? "absent"}</p>)}
              </div>
            </details>
          </>
        )}
      </div>
    </section>
  );
}
