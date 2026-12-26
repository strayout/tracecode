import { useEffect, useMemo, useState } from "react";
import { FileCode2 } from "lucide-react";
import { parseUnifiedDiff } from "../utils/format";

interface DiffViewerProps {
  patchDiff: string;
  compact?: boolean;
  maxLines?: number;
}

export function DiffViewer({ patchDiff, compact = false, maxLines }: DiffViewerProps) {
  const sections = useMemo(() => parseUnifiedDiff(patchDiff), [patchDiff]);
  const [selectedIdx, setSelectedIdx] = useState(0);

  useEffect(() => {
    setSelectedIdx(0);
  }, [patchDiff]);

  if (sections.length === 0) {
    return (
      <div className="empty-subtle-box">
        No file changes recorded yet for this run.
      </div>
    );
  }

  const active = sections[Math.min(selectedIdx, sections.length - 1)];
  const visibleLines =
    maxLines && active.lines.length > maxLines ? active.lines.slice(0, maxLines) : active.lines;
  const hiddenCount = active.lines.length - visibleLines.length;

  return (
    <div className={`diff-shell ${compact ? "compact" : ""}`}>
      <div className="diff-file-tabs">
        {sections.map((sec, idx) => (
          <button
            key={`${sec.filename}-${idx}`}
            type="button"
            className={`diff-file-tab ${idx === selectedIdx ? "active" : ""}`}
            onClick={() => setSelectedIdx(idx)}
            title={sec.filename}
          >
            <FileCode2 size={12} />
            <span className="diff-file-name">{sec.filename}</span>
            <span className="diff-stat-add tabular">+{sec.additions}</span>
            <span className="diff-stat-del tabular">-{sec.deletions}</span>
          </button>
        ))}
      </div>

      <div className="diff-scroll">
        {visibleLines.map((line, i) => (
          <div key={i} className={`diff-row ${line.kind}`}>
            <span className="diff-gutter tabular">{line.oldNum ?? ""}</span>
            <span className="diff-gutter tabular">{line.newNum ?? ""}</span>
            <span className="diff-code">{line.text || " "}</span>
          </div>
        ))}
        {hiddenCount > 0 && (
          <div className="diff-truncated-note">
            … {hiddenCount} more lines (open Changes inspector for full diff)
          </div>
        )}
      </div>
    </div>
  );
}
