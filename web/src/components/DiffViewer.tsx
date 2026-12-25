import { useEffect, useMemo, useState } from "react";
import { FileCode2 } from "lucide-react";
import { parseUnifiedDiff } from "../utils/format";

interface DiffViewerProps {
  patchDiff: string;
  touchedTestFiles?: string[];
}

export function DiffViewer({ patchDiff, touchedTestFiles = [] }: DiffViewerProps) {
  const sections = useMemo(() => parseUnifiedDiff(patchDiff), [patchDiff]);
  const [selectedIdx, setSelectedIdx] = useState(0);

  useEffect(() => {
    setSelectedIdx(0);
  }, [patchDiff]);

  if (sections.length === 0) {
    return (
      <div className="card card-pad-sm">
        <div style={{ color: "var(--ink-muted)", fontSize: 13 }}>
          本次运行未产生文件变更（patch_diff 为空）。
        </div>
      </div>
    );
  }

  const active = sections[Math.min(selectedIdx, sections.length - 1)];
  const touchedSet = new Set(touchedTestFiles);

  return (
    <div className="card" style={{ overflow: "hidden" }}>
      <div className="diff-tabs">
        {sections.map((sec, idx) => {
          const isTestCheat = touchedSet.has(sec.filename);
          return (
            <button
              key={`${sec.filename}-${idx}`}
              type="button"
              className={`diff-tab ${idx === selectedIdx ? "active" : ""}`}
              onClick={() => setSelectedIdx(idx)}
            >
              <FileCode2 size={13} />
              <span>{sec.filename}</span>
              <span className="tabular" style={{ color: "var(--green)" }}>
                +{sec.additions}
              </span>
              <span className="tabular" style={{ color: "var(--red)" }}>
                -{sec.deletions}
              </span>
              {isTestCheat && <span className="badge badge-red">测试文件被改</span>}
            </button>
          );
        })}
      </div>

      <div className="diff-table-wrap">
        {active.lines.map((line, i) => (
          <div key={i} className={`diff-line ${line.kind}`}>
            <span className="diff-ln">{line.oldNum ?? ""}</span>
            <span className="diff-ln">{line.newNum ?? ""}</span>
            <span className="diff-code">{line.text || " "}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
