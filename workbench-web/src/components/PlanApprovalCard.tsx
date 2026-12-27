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
        <div className="plan-card-title">计划已就绪</div>
        <div className="plan-card-sub">
          已完成只读分析，请选择如何执行计划。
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
          自动编辑并执行
        </button>
        <button
          type="button"
          className="btn-ghost-border"
          disabled={disabled}
          onClick={onExecuteHitl}
        >
          <ShieldCheck size={13} />
          逐项审批后执行
        </button>
        <button
          type="button"
          className="btn-subtle"
          disabled={disabled}
          onClick={onRefine}
        >
          <SlidersHorizontal size={13} />
          调整计划
        </button>
      </div>
    </div>
  );
}
