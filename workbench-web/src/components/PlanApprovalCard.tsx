import { Play, ShieldCheck, SlidersHorizontal } from "lucide-react";

interface PlanApprovalCardProps {
  disabled: boolean;
  onExecuteAuto: () => void;
  onExecuteHitl: () => void;
  onRefine: () => void;
}

export function PlanApprovalCard({
  disabled,
  onExecuteAuto,
  onExecuteHitl,
  onRefine,
}: PlanApprovalCardProps) {
  return (
    <div className="plan-card">
      <div className="plan-card-copy">
        <div className="plan-card-title">Plan ready for execution</div>
        <div className="plan-card-sub">
          Read-only exploration completed cleanly. Choose how to proceed with code edits.
        </div>
      </div>
      <div className="plan-card-actions">
        <button
          type="button"
          className="btn-primary-terra"
          disabled={disabled}
          onClick={onExecuteAuto}
        >
          <Play size={13} />
          Execute Plan (Auto-edit)
        </button>
        <button
          type="button"
          className="btn-ghost-border"
          disabled={disabled}
          onClick={onExecuteHitl}
        >
          <ShieldCheck size={13} />
          Execute with HITL Approval
        </button>
        <button
          type="button"
          className="btn-subtle"
          disabled={disabled}
          onClick={onRefine}
        >
          <SlidersHorizontal size={13} />
          Refine Plan
        </button>
      </div>
    </div>
  );
}
