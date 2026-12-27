import { useState } from "react";
import { AlertOctagon, Check, ShieldAlert, X } from "lucide-react";
import type { ApprovalRequest } from "../types";

interface ApprovalCardProps {
  approval: ApprovalRequest;
  submitting: boolean;
  onApprove: () => void;
  onReject: (note: string) => void;
  onAbort: () => void;
}

export function ApprovalCard({
  approval,
  submitting,
  onApprove,
  onReject,
  onAbort,
}: ApprovalCardProps) {
  const [note, setNote] = useState("");
  const tc = approval.tool_call;
  const args = tc?.arguments ?? {};
  const pathArg = typeof args.path === "string" ? args.path : "";

  const isReplace = tc?.name === "replace_in_file";
  const isWrite = tc?.name === "write_file";
  const writeContent = isWrite ? String(args.content ?? "") : "";
  const writeLineCount = isWrite ? writeContent.replace(/\r\n/g, "\n").split("\n").length : 0;

  return (
    <div className="approval-float" role="region" aria-label="工具操作待审批">
      <div className="approval-head">
        <div className="approval-title-row">
          <span className="approval-icon">
            <ShieldAlert size={15} />
          </span>
          <div>
            <div className="approval-title">
              等待批准 · <span className="mono">{tc?.name ?? "tool"}</span>
              {pathArg && <span className="approval-path mono">{pathArg}</span>}
            </div>
            <div className="approval-reason">
              {approval.reason || `第 ${approval.step_index} 步需要你的授权。`}
            </div>
          </div>
        </div>
        <span className="badge-hitl tabular">第 {approval.step_index} 步</span>
      </div>

      <div className="approval-body">
        {isReplace ? (
          <div className="inline-edit-diff">
            <div className="inline-edit-pane old">
              <div className="inline-edit-head">− 修改前</div>
              <pre>{String(args.old_text ?? "") || "（空）"}</pre>
            </div>
            <div className="inline-edit-pane new">
              <div className="inline-edit-head">+ 修改后</div>
              <pre>{String(args.new_text ?? "") || "（空）"}</pre>
            </div>
          </div>
        ) : isWrite ? (
          <div className="tool-detail-section">
            <div className="tool-detail-label">
              完整内容预览（{writeLineCount} 行）
            </div>
            <pre className="tool-detail-pre approval-write-pre">
              {writeContent || "（空文件）"}
            </pre>
          </div>
        ) : (
          <div className="tool-detail-section">
            <div className="tool-detail-label">参数（JSON）</div>
            <pre className="tool-detail-pre approval-write-pre">
              {JSON.stringify(args, null, 2)}
            </pre>
          </div>
        )}
      </div>

      <div className="approval-actions">
        <input
          type="text"
          className="approval-note-input"
          placeholder="拒绝时可填写原因或补充说明…"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          disabled={submitting}
        />
        <div className="approval-btn-group">
          <button
            type="button"
            className="btn-primary-terra"
            disabled={submitting}
            onClick={onApprove}
          >
            <Check size={14} />
            批准
          </button>
          <button
            type="button"
            className="btn-ghost-border"
            disabled={submitting}
            onClick={() => onReject(note.trim())}
          >
            <X size={14} />
            拒绝{note.trim() ? " 并反馈" : ""}
          </button>
          <button
            type="button"
            className="btn-danger-soft"
            disabled={submitting}
            onClick={onAbort}
          >
            <AlertOctagon size={14} />
            终止任务
          </button>
        </div>
      </div>
    </div>
  );
}
