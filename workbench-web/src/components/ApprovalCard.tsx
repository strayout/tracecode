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
    <div className="approval-float" role="region" aria-label="Tool approval required">
      <div className="approval-head">
        <div className="approval-title-row">
          <span className="approval-icon">
            <ShieldAlert size={15} />
          </span>
          <div>
            <div className="approval-title">
              Approval Required · <span className="mono">{tc?.name ?? "tool"}</span>
              {pathArg && <span className="approval-path mono">{pathArg}</span>}
            </div>
            <div className="approval-reason">
              {approval.reason || `Step ${approval.step_index} requested permission to run this action.`}
            </div>
          </div>
        </div>
        <span className="badge-hitl tabular">Step {approval.step_index}</span>
      </div>

      <div className="approval-body">
        {isReplace ? (
          <div className="inline-edit-diff">
            <div className="inline-edit-pane old">
              <div className="inline-edit-head">- old_text</div>
              <pre>{String(args.old_text ?? "") || "(empty)"}</pre>
            </div>
            <div className="inline-edit-pane new">
              <div className="inline-edit-head">+ new_text</div>
              <pre>{String(args.new_text ?? "") || "(empty)"}</pre>
            </div>
          </div>
        ) : isWrite ? (
          <div className="tool-detail-section">
            <div className="tool-detail-label">
              Full Content Preview ({writeLineCount} lines)
            </div>
            <pre className="tool-detail-pre approval-write-pre">
              {writeContent || "(empty file)"}
            </pre>
          </div>
        ) : (
          <div className="tool-detail-section">
            <div className="tool-detail-label">Parameters (JSON)</div>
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
          placeholder="Optional note or instructions when rejecting…"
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
            Approve
          </button>
          <button
            type="button"
            className="btn-ghost-border"
            disabled={submitting}
            onClick={() => onReject(note.trim())}
          >
            <X size={14} />
            Reject{note.trim() ? " + Note" : ""}
          </button>
          <button
            type="button"
            className="btn-danger-soft"
            disabled={submitting}
            onClick={onAbort}
          >
            <AlertOctagon size={14} />
            Abort Run
          </button>
        </div>
      </div>
    </div>
  );
}
