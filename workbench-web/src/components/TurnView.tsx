import { useMemo, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Layers,
  Loader2,
  Sparkles,
  Terminal,
  XCircle,
} from "lucide-react";
import type { LiveToolActivity, PermissionMode, RunTurn } from "../types";
import {
  compactionLabel,
  computeCacheHitRate,
  extractTurnPrompt,
  formatMs,
  formatPct,
  parsePytestOutcome,
  type PytestOutcome,
} from "../utils/format";
import { DiffViewer } from "./DiffViewer";
import { PlanApprovalCard } from "./PlanApprovalCard";
import { SafeMarkdown } from "./SafeMarkdown";
import { ToolPill } from "./ToolPill";

interface TurnViewProps {
  turn: RunTurn;
  isLiveTurn: boolean;
  isLatestTurn: boolean;
  streamingText: string;
  liveTools: LiveToolActivity[];
  liveCompactions: Array<{ level: string; chars_before: number; chars_after: number }>;
  liveParallelSavedMs: number;
  liveParallelCount: number;
  isRunning: boolean;
  onExecutePlan: (permissionMode: PermissionMode) => void;
  onRefinePlan: () => void;
}

export function TurnView({
  turn,
  isLiveTurn,
  isLatestTurn,
  streamingText,
  liveTools,
  liveCompactions,
  liveParallelSavedMs,
  liveParallelCount,
  isRunning,
  onExecutePlan,
  onRefinePlan,
}: TurnViewProps) {
  const { trace } = turn;
  const userPrompt = extractTurnPrompt(turn.user_prompt, trace.prompt, trace.task_id);
  const [thinkingOpen, setThinkingOpen] = useState(false);

  const effectivePermission = turn.requested_permission_mode ?? trace.permission_mode;
  const isPlanComplete =
    isLatestTurn &&
    !isRunning &&
    effectivePermission === "plan_readonly" &&
    trace.status === "completed";

  const stepMeta = useMemo(() => {
    const steps = trace.steps || [];
    let parallelCount = 0;
    let parallelSavedMs = 0;
    const compactions: Array<{ level: string; chars_before: number; chars_after: number }> = [];
    const thoughts: Array<{ step: number; text: string }> = [];
    let pytestOutcome: PytestOutcome | null = null;

    for (const s of steps) {
      if (s.thought && s.thought.trim()) {
        thoughts.push({ step: s.step_index, text: s.thought.trim() });
      }
      if ((s.parallel_batches ?? 0) > 0) {
        parallelCount += s.parallel_batches ?? 0;
        parallelSavedMs += s.parallel_saved_ms ?? 0;
      }
      if (s.compactions) {
        for (const c of s.compactions) {
          compactions.push({
            level: c.level,
            chars_before: c.chars_before,
            chars_after: c.chars_after,
          });
        }
      }
      for (let i = 0; i < s.tool_calls.length; i++) {
        const tc = s.tool_calls[i];
        if (tc.name === "run_tests" || tc.name === "pytest") {
          const res = s.tool_results.find((r) => r.tool_call_id === tc.id) ?? s.tool_results[i];
          if (res) {
            const out = res.ok ? res.output : res.error || res.output;
            pytestOutcome = parsePytestOutcome(out);
          }
        }
      }
    }

    const promptTokens = trace.total_usage?.prompt_tokens ?? 0;
    const cachedTokens =
      trace.total_usage?.cached_prompt_tokens ?? turn.eval?.cached_prompt_tokens ?? 0;
    const cacheRate = computeCacheHitRate(cachedTokens, promptTokens);
    const cacheBreaks = Array.isArray(trace.cache_break_events) ? trace.cache_break_events.length : 0;
    const goalJudges = Array.isArray(trace.goal_judge_events) ? trace.goal_judge_events : [];
    const lastGoalJudge = goalJudges.length > 0 ? goalJudges[goalJudges.length - 1] : null;
    const routerReason = (trace.selected_mode_reason ?? "").trim();

    return {
      parallelCount: Math.max(parallelCount, isLiveTurn ? liveParallelCount : 0),
      parallelSavedMs: Math.max(parallelSavedMs, isLiveTurn ? liveParallelSavedMs : 0),
      compactions: compactions.length > 0 ? compactions : isLiveTurn ? liveCompactions : [],
      thoughts,
      pytestOutcome,
      cacheRate,
      cacheBreaks,
      lastGoalJudge,
      goalJudgeCount: goalJudges.length,
      routerReason,
    };
  }, [trace, turn.eval, isLiveTurn, liveParallelCount, liveParallelSavedMs, liveCompactions]);

  const showStreamingAssistant = isLiveTurn && isRunning && streamingText.trim().length > 0;
  const finalSummary = trace.final_summary?.trim() ?? "";

  return (
    <article className="turn-block">
      <div className="user-msg-row">
        <div className="user-bubble">{userPrompt}</div>
      </div>

      <div className="assistant-turn">
        {/* Turn telemetry micro-chips */}
        {(stepMeta.parallelCount > 0 ||
          stepMeta.compactions.length > 0 ||
          stepMeta.cacheRate !== null ||
          stepMeta.pytestOutcome !== null ||
          Boolean(stepMeta.routerReason) ||
          stepMeta.cacheBreaks > 0 ||
          stepMeta.goalJudgeCount > 0) && (
          <div className="turn-meta-chips">
            {stepMeta.routerReason && (
              <span className="inline-meta-chip" title={stepMeta.routerReason}>
                Router → {trace.mode}
              </span>
            )}
            {stepMeta.parallelCount > 0 && (
              <span className="inline-meta-chip">
                <Layers size={11} />
                Parallel ×{stepMeta.parallelCount}
                {stepMeta.parallelSavedMs > 0 ? ` · -${(stepMeta.parallelSavedMs / 1000).toFixed(1)}s` : ""}
              </span>
            )}
            {stepMeta.compactions.map((c, idx) => (
              <span key={idx} className="inline-meta-chip chip-amber">
                <Sparkles size={11} />
                Compacted {compactionLabel(c.level)}
              </span>
            ))}
            {stepMeta.cacheRate !== null && stepMeta.cacheRate > 0 && (
              <span className="inline-meta-chip chip-sage">
                Cache Hit {formatPct(stepMeta.cacheRate, 0)}
              </span>
            )}
            {stepMeta.cacheBreaks > 0 && (
              <span className="inline-meta-chip chip-fail" title="KV-cache hit dropped abruptly across consecutive turns">
                KV-Cache Break ×{stepMeta.cacheBreaks}
              </span>
            )}
            {stepMeta.goalJudgeCount > 0 && stepMeta.lastGoalJudge && (
              <span
                className={`inline-meta-chip ${
                  Boolean(stepMeta.lastGoalJudge.ok) ? "chip-pass" : "chip-amber"
                }`}
                title={String(stepMeta.lastGoalJudge.reason ?? "")}
              >
                /goal Judge {Boolean(stepMeta.lastGoalJudge.ok) ? "OK" : "Retry"} ×{stepMeta.goalJudgeCount}
              </span>
            )}
            {stepMeta.pytestOutcome && stepMeta.pytestOutcome.state !== "unknown" && (
              <span
                className={`inline-meta-chip ${
                  stepMeta.pytestOutcome.state === "pass" ? "chip-pass" : "chip-fail"
                } tabular`}
              >
                <Terminal size={11} />
                Pytest {stepMeta.pytestOutcome.label}
              </span>
            )}
          </div>
        )}

        {/* Collapsible Thinking block */}
        {stepMeta.thoughts.length > 0 && (
          <div className="thinking-block">
            <button
              type="button"
              className="thinking-toggle"
              onClick={() => setThinkingOpen((v) => !v)}
            >
              {thinkingOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              <span>
                Thinking ({stepMeta.thoughts.length}{" "}
                {stepMeta.thoughts.length === 1 ? "step" : "steps"})
              </span>
            </button>
            {thinkingOpen && (
              <div className="thinking-content">
                {stepMeta.thoughts.map((th) => (
                  <div key={th.step} className="thinking-step">
                    <span className="thinking-step-label tabular">Step {th.step}</span>
                    <p>{th.text}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Inline Tool-Use Pills */}
        {(trace.steps.length > 0 || (isLiveTurn && liveTools.length > 0)) && (
          <div className="tool-pills-stack">
            {trace.steps.map((step) =>
              step.tool_calls.map((tc, i) => {
                const res =
                  step.tool_results.find((r) => r.tool_call_id === tc.id) ?? step.tool_results[i];
                return (
                  <ToolPill
                    key={`${step.step_index}-${tc.id || i}`}
                    call={tc}
                    result={res}
                    parallel={(step.parallel_batches ?? 0) > 0 && step.tool_calls.length > 1}
                  />
                );
              })
            )}

            {/* Live in-flight pills before step_completed refreshes trace */}
            {isLiveTurn &&
              isRunning &&
              liveTools
                .filter(
                  (lt) =>
                    !trace.steps.some((st) =>
                      st.tool_calls.some((tc) => tc.id === lt.id)
                    )
                )
                .map((lt) => (
                  <ToolPill
                    key={lt.id}
                    call={{
                      id: lt.id,
                      name: lt.name,
                      arguments: lt.arguments ?? {},
                    }}
                    running={lt.status === "running"}
                    parallel={lt.parallel}
                    result={
                      lt.status !== "running"
                        ? {
                            tool_call_id: lt.id,
                            name: lt.name,
                            ok: Boolean(lt.ok),
                            output: lt.output ?? "",
                            error: lt.error ?? null,
                            truncated: false,
                            duration_ms: lt.duration_ms ?? 0,
                          }
                        : undefined
                    }
                  />
                ))}
          </div>
        )}

        {/* Assistant response prose */}
        {showStreamingAssistant ? (
          <SafeMarkdown text={streamingText} streaming />
        ) : finalSummary ? (
          <SafeMarkdown text={finalSummary} />
        ) : isLiveTurn && isRunning ? (
          <div className="working-indicator">
            <Loader2 size={14} className="spin" />
            <span>
              {trace.status === "waiting_approval"
                ? "Waiting for your approval below…"
                : "Thinking and working on the repository…"}
            </span>
          </div>
        ) : trace.error ? (
          <div className="inline-error-banner">{trace.error}</div>
        ) : null}

        {/* Compact inline Diff preview if edits were made */}
        {trace.patch_diff && trace.patch_diff.trim().length > 0 && (
          <div className="inline-diff-card">
            <DiffViewer patchDiff={trace.patch_diff} compact maxLines={36} />
          </div>
        )}

        {/* Subtle turn status footer */}
        {!isRunning && (
          <div className="turn-footer-line tabular">
            {trace.status === "completed" ? (
              <span className="turn-status ok">
                <CheckCircle2 size={12} />
                Completed
              </span>
            ) : trace.status === "failed" || trace.status === "aborted" ? (
              <span className="turn-status err">
                <XCircle size={12} />
                {trace.status === "aborted" ? "Aborted" : "Failed"}
                {trace.stop_reason ? ` · ${trace.stop_reason}` : ""}
              </span>
            ) : (
              <span className="turn-status">
                <Clock size={12} />
                {trace.status}
              </span>
            )}
            <span className="turn-footer-sep">·</span>
            <span>{trace.mode}</span>
            <span className="turn-footer-sep">·</span>
            <span>{trace.steps.length} steps</span>
            {trace.total_llm_ms || trace.total_tool_exec_ms ? (
              <>
                <span className="turn-footer-sep">·</span>
                <span>
                  {formatMs(
                    (trace.total_llm_ms ?? 0) +
                      (trace.total_tool_exec_ms ?? 0) +
                      (trace.total_approval_wait_ms ?? 0)
                  )}
                </span>
              </>
            ) : null}
          </div>
        )}

        {/* Plan approval card when plan_readonly completes cleanly */}
        {isPlanComplete && (
          <PlanApprovalCard
            disabled={isRunning}
            onExecuteAuto={() => onExecutePlan("accept_edits")}
            onExecuteHitl={() => onExecutePlan("default")}
            onRefine={onRefinePlan}
          />
        )}
      </div>
    </article>
  );
}
