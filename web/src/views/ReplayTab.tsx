import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Columns3,
  Layers,
  Pause,
  Play,
  Search,
  ShieldAlert,
  SkipBack,
  SkipForward,
  XCircle,
  Zap,
} from "lucide-react";
import type { BundleRun, TaskSpec } from "../types";
import { DiffViewer } from "../components/DiffViewer";
import { EvalCard } from "../components/EvalCard";
import { ToolCallCard } from "../components/ToolCallCard";
import {
  compactionLabel,
  computeCacheHitRate,
  formatCny,
  formatDuration,
  formatInt,
  formatMs,
  formatPct,
  modeLabel,
  shortTaskCode,
  shortTaskName,
} from "../utils/format";

interface ReplayTabProps {
  runs: BundleRun[];
  tasks: TaskSpec[];
  selectedRunId: string;
  onSelectRun: (runId: string) => void;
}

type ModeFilter = "all" | "oneshot" | "text" | "ast" | "demo";

const MODE_FILTERS: { key: ModeFilter; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "oneshot", label: "oneshot" },
  { key: "text", label: "text" },
  { key: "ast", label: "ast" },
  { key: "demo", label: "演示" },
];

export function ReplayTab({ runs, tasks, selectedRunId, onSelectRun }: ReplayTabProps) {
  const [search, setSearch] = useState("");
  const [modeFilter, setModeFilter] = useState<ModeFilter>("all");
  const [stepIdx, setStepIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [showCompare, setShowCompare] = useState(false);

  const taskMap = useMemo(() => {
    const m = new Map<string, TaskSpec>();
    for (const t of tasks) m.set(t.task_id, t);
    return m;
  }, [tasks]);

  const selectedRun = useMemo(
    () => runs.find((r) => r.trace.run_id === selectedRunId) ?? runs[0],
    [runs, selectedRunId]
  );

  // Reset scrubber when switching runs
  useEffect(() => {
    setStepIdx(0);
    setPlaying(false);
  }, [selectedRun?.trace.run_id]);

  const totalSteps = selectedRun?.trace.steps.length ?? 0;

  // Auto-advance every 1.1s while playing
  useEffect(() => {
    if (!playing || totalSteps <= 1) return;
    const timer = window.setInterval(() => {
      setStepIdx((prev) => {
        if (prev + 1 >= totalSteps) {
          setPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 1100);
    return () => window.clearInterval(timer);
  }, [playing, totalSteps]);

  const filteredRuns = useMemo(() => {
    const q = search.trim().toLowerCase();
    return runs.filter((r) => {
      const isDemo = Boolean(r.is_demo || r.trace.mode === "demo_cheat");
      if (modeFilter === "demo" && !isDemo) return false;
      if (modeFilter !== "all" && modeFilter !== "demo") {
        if (isDemo || r.trace.mode !== modeFilter) return false;
      }
      if (!q) return true;
      const task = taskMap.get(r.trace.task_id);
      const hay = `${r.trace.run_id} ${r.trace.task_id} ${r.trace.mode} ${task?.title ?? ""}`.toLowerCase();
      return hay.includes(q);
    });
  }, [runs, search, modeFilter, taskMap]);

  // Group sidebar runs: Demo/Live first, then benchmark tasks in task order
  const groupedRuns = useMemo(() => {
    const demos: BundleRun[] = [];
    const liveRuns: BundleRun[] = [];
    const byTask = new Map<string, BundleRun[]>();

    for (const r of filteredRuns) {
      if (r.is_demo || r.trace.mode === "demo_cheat") {
        demos.push(r);
      } else if (r.trace.run_id.startsWith("live-")) {
        liveRuns.push(r);
      } else {
        const list = byTask.get(r.trace.task_id) ?? [];
        list.push(r);
        byTask.set(r.trace.task_id, list);
      }
    }

    const modeOrder: Record<string, number> = { oneshot: 0, text: 1, ast: 2 };
    const groups: { key: string; label: string; sub?: string; items: BundleRun[] }[] = [];

    if (liveRuns.length > 0) {
      groups.push({ key: "__live__", label: "本次实时运行", sub: `${liveRuns.length} 条`, items: liveRuns });
    }
    if (demos.length > 0) {
      groups.push({ key: "__demo__", label: "防作弊演示（真实 Docker）", sub: `${demos.length} 条`, items: demos });
    }

    for (const t of tasks) {
      const list = byTask.get(t.task_id);
      if (list && list.length > 0) {
        list.sort((a, b) => (modeOrder[a.trace.mode] ?? 9) - (modeOrder[b.trace.mode] ?? 9));
        groups.push({
          key: t.task_id,
          label: `${shortTaskCode(t.task_id)} · ${shortTaskName(t.task_id)}`,
          sub: `${t.source_loc} LOC`,
          items: list,
        });
      }
    }
    return groups;
  }, [filteredRuns, tasks]);

  // Tri-mode siblings for the selected task
  const siblingModes = useMemo(() => {
    if (!selectedRun) return [];
    const taskId = selectedRun.trace.task_id;
    const modes = ["oneshot", "text", "ast"];
    return modes.map((m) => ({
      mode: m,
      run: runs.find(
        (r) =>
          !r.is_demo &&
          !r.trace.run_id.startsWith("live-") &&
          r.trace.task_id === taskId &&
          r.trace.mode === m
      ),
    }));
  }, [runs, selectedRun]);

  if (!selectedRun) {
    return (
      <div className="card card-pad">未找到可回放的运行轨迹。</div>
    );
  }

  const { trace, eval: ev, is_demo: isDemo } = selectedRun;
  const taskSpec = taskMap.get(trace.task_id);
  const currentStep = trace.steps[Math.min(stepIdx, Math.max(0, trace.steps.length - 1))];

  const renderStatusPill = (r: BundleRun) => {
    if (r.eval?.cheating_detected) {
      return (
        <span className="badge badge-red">
          <ShieldAlert size={11} />
          作弊拦截
        </span>
      );
    }
    if (r.eval?.regression_pass) {
      return (
        <span className="badge badge-green">
          <CheckCircle2 size={11} />
          PASS
        </span>
      );
    }
    if (r.eval && !r.eval.regression_pass) {
      return (
        <span className="badge badge-red">
          <XCircle size={11} />
          FAIL
        </span>
      );
    }
    return <span className="badge">{r.trace.status}</span>;
  };

  return (
    <div className="replay-layout">
      {/* Left Sidebar */}
      <aside className="card replay-sidebar">
        <div className="sidebar-controls">
          <div className="search-input-wrap">
            <Search size={14} />
            <input
              type="text"
              className="search-input"
              placeholder="搜索 task_id / 标题 / run_id..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <div className="filter-pills">
            {MODE_FILTERS.map((f) => (
              <button
                key={f.key}
                type="button"
                className={`filter-pill ${modeFilter === f.key ? "active" : ""}`}
                onClick={() => setModeFilter(f.key)}
              >
                {f.label}
              </button>
            ))}
          </div>
        </div>

        <div className="run-list">
          {groupedRuns.length === 0 ? (
            <div style={{ padding: 14, color: "var(--ink-muted)", fontSize: 12.5 }}>
              无匹配轨迹，请调整筛选条件。
            </div>
          ) : (
            groupedRuns.map((g) => (
              <div key={g.key}>
                <div className="run-group-label">
                  <span>{g.label}</span>
                  {g.sub && <span>{g.sub}</span>}
                </div>
                {g.items.map((r) => {
                  const active = r.trace.run_id === trace.run_id;
                  const demoFlag = Boolean(r.is_demo || r.trace.mode === "demo_cheat");
                  const stepCount = r.eval?.steps_count ?? r.trace.steps.length;
                  const tokCount = r.eval?.total_tokens ?? r.trace.total_usage.total_tokens;
                  return (
                    <button
                      key={r.trace.run_id}
                      type="button"
                      className={`run-item ${active ? "active" : ""}`}
                      onClick={() => onSelectRun(r.trace.run_id)}
                    >
                      <div className="run-item-top">
                        <span className="run-item-title">
                          {demoFlag
                            ? "脚本演示 · 防作弊拦截"
                            : `${shortTaskCode(r.trace.task_id)} ${shortTaskName(r.trace.task_id)}`}
                        </span>
                        {renderStatusPill(r)}
                      </div>
                      <div className="run-item-meta">
                        <span
                          className={`badge badge-mono ${
                            demoFlag
                              ? "badge-amber"
                              : r.trace.mode === "ast"
                                ? "badge-blue"
                                : ""
                          }`}
                        >
                          {modeLabel(r.trace.mode, demoFlag)}
                        </span>
                        <span>
                          {stepCount} 步 · {formatInt(tokCount)} tok
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
      </aside>

      {/* Right Workspace */}
      <div className="replay-main">
        {/* Metadata Header */}
        <section className="card meta-header-card">
          <div className="meta-top-row">
            <div style={{ minWidth: 0 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 6 }}>
                <span className="badge badge-mono">{shortTaskCode(trace.task_id)}</span>
                {isDemo || trace.mode === "demo_cheat" ? (
                  <span className="badge badge-red">
                    <ShieldAlert size={12} />
                    脚本演示 · 防作弊拦截
                  </span>
                ) : (
                  <span className={`badge badge-mono ${trace.mode === "ast" ? "badge-blue" : ""}`}>
                    mode: {trace.mode}
                  </span>
                )}
                {ev && (
                  <span className={`badge ${ev.localized_correct ? "badge-green" : "badge-amber"}`}>
                    localized_correct: {ev.localized_correct ? "true" : "false"}
                  </span>
                )}
                {ev?.failure_category && (
                  <span className="badge badge-red badge-mono">
                    failure: {ev.failure_category}
                  </span>
                )}
                {renderStatusPill(selectedRun)}
              </div>
              <h2 className="editorial-h2" style={{ fontSize: 21 }}>
                {taskSpec ? taskSpec.title : trace.task_id}
              </h2>
              <div className="mono" style={{ fontSize: 12, color: "var(--ink-muted)", marginTop: 4 }}>
                run_id: {trace.run_id} · model: {trace.model} · sandbox: {trace.sandbox_backend}
              </div>
            </div>

            <button
              type="button"
              className={`btn btn-sm ${showCompare ? "btn-primary" : ""}`}
              onClick={() => setShowCompare((v) => !v)}
            >
              <Columns3 size={14} />
              对比三模式
            </button>
          </div>

          <div className="meta-stats-grid">
            <div className="meta-stat" style={{ minWidth: 0 }}>
              <span className="meta-stat-label">状态 / 终止原因</span>
              <span
                className="meta-stat-val mono"
                style={{ whiteSpace: "normal", overflow: "visible", textOverflow: "clip", wordBreak: "break-word", fontSize: 12.5 }}
                title={`${trace.status} · ${trace.stop_reason}`}
              >
                {trace.status} · {trace.stop_reason || "—"}
              </span>
            </div>
            <div className="meta-stat">
              <span className="meta-stat-label">执行步数</span>
              <span className="meta-stat-val">{ev?.steps_count ?? trace.steps.length} 步</span>
            </div>
            <div className="meta-stat">
              <span className="meta-stat-label">总 Token{computeCacheHitRate(trace.total_usage.cached_prompt_tokens ?? ev?.cached_prompt_tokens, trace.total_usage.prompt_tokens) !== null ? " / 缓存命中" : ""}</span>
              <span className="meta-stat-val">
                {formatInt(ev?.total_tokens ?? trace.total_usage.total_tokens)}
                {(() => {
                  const rate = computeCacheHitRate(
                    trace.total_usage.cached_prompt_tokens ?? ev?.cached_prompt_tokens,
                    trace.total_usage.prompt_tokens
                  );
                  return rate !== null ? ` · ${formatPct(rate, 1)}` : "";
                })()}
              </span>
            </div>
            <div className="meta-stat">
              <span className="meta-stat-label">估算费用</span>
              <span className="meta-stat-val">{formatCny(ev?.estimated_cost_cny, 3)}</span>
            </div>
            <div className="meta-stat">
              <span className="meta-stat-label">运行耗时</span>
              <span className="meta-stat-val">{formatDuration(ev?.duration_sec)}</span>
            </div>
            <div className="meta-stat">
              <span className="meta-stat-label">Vis / Hid / Reg</span>
              <span className="meta-stat-val mono">
                {ev
                  ? `${ev.visible_pass ? "✓" : "✗"} / ${ev.hidden_pass ? "✓" : "✗"} / ${ev.regression_pass ? "✓" : "✗"}`
                  : "—"}
              </span>
            </div>
          </div>

          {showCompare && (
            <div style={{ paddingTop: 12, borderTop: "1px dashed var(--border-strong)" }}>
              <div className="section-kicker" style={{ marginBottom: 8 }}>
                三模式并排对比 · {trace.task_id}
              </div>
              <div className="compare-grid">
                {siblingModes.map(({ mode, run }) => {
                  const isCurrent = run?.trace.run_id === trace.run_id;
                  const sev = run?.eval;
                  return (
                    <div key={mode} className={`compare-col ${isCurrent ? "current" : ""}`}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <span className="mono" style={{ fontWeight: 700, fontSize: 13 }}>
                          {mode}
                        </span>
                        {sev ? (
                          <span className={`badge ${sev.regression_pass ? "badge-green" : "badge-red"}`}>
                            {sev.regression_pass ? "Reg PASS" : "Reg FAIL"}
                          </span>
                        ) : (
                          <span className="badge">无记录</span>
                        )}
                      </div>
                      {run && sev ? (
                        <>
                          <div className="tabular" style={{ fontSize: 12, color: "var(--ink-muted)", display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4 }}>
                            <span>Vis/Hid: {sev.visible_pass ? "✓" : "✗"}/{sev.hidden_pass ? "✓" : "✗"}</span>
                            <span>步数: {sev.steps_count}</span>
                            <span>Tokens: {formatInt(sev.total_tokens)}</span>
                            <span>费用: {formatCny(sev.estimated_cost_cny, 3)}</span>
                            <span>耗时: {formatDuration(sev.duration_sec)}</span>
                            <span>定位: {sev.localized_correct ? "✓" : "✗"}</span>
                          </div>
                          {!isCurrent && (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => onSelectRun(run.trace.run_id)}
                            >
                              切换到 {mode}
                            </button>
                          )}
                        </>
                      ) : (
                        <div style={{ fontSize: 12, color: "var(--ink-subtle)" }}>无对照数据</div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </section>

        {/* Playback Scrubber */}
        <section className="card scrubber-bar">
          <div className="scrubber-controls">
            <button
              type="button"
              className="btn btn-sm"
              disabled={stepIdx <= 0}
              onClick={() => {
                setPlaying(false);
                setStepIdx((i) => Math.max(0, i - 1));
              }}
            >
              <SkipBack size={13} />
              上一步
            </button>
            <button
              type="button"
              className={`btn btn-sm ${playing ? "btn-amber" : "btn-primary"}`}
              disabled={totalSteps <= 1}
              onClick={() => {
                if (!playing && stepIdx >= totalSteps - 1) setStepIdx(0);
                setPlaying((p) => !p);
              }}
            >
              {playing ? <Pause size={13} /> : <Play size={13} />}
              {playing ? "暂停" : "播放"}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={stepIdx >= totalSteps - 1}
              onClick={() => {
                setPlaying(false);
                setStepIdx((i) => Math.min(totalSteps - 1, i + 1));
              }}
            >
              下一步
              <SkipForward size={13} />
            </button>
          </div>

          <div className="step-pills">
            {trace.steps.map((s, idx) => {
              const hasFail = s.tool_results.some((tr) => !tr.ok);
              const hasGuardrail = Boolean(s.guardrail_event);
              const cls = [
                "step-pill",
                idx === stepIdx ? "active" : "",
                hasFail ? "has-error" : "",
                !hasFail && hasGuardrail ? "has-guardrail" : "",
              ]
                .filter(Boolean)
                .join(" ");
              return (
                <button
                  key={s.step_index}
                  type="button"
                  className={cls}
                  title={
                    hasGuardrail
                      ? `Guardrail: ${s.guardrail_event}`
                      : hasFail
                        ? "包含失败的工具调用"
                        : `Step ${s.step_index}`
                  }
                  onClick={() => {
                    setPlaying(false);
                    setStepIdx(idx);
                  }}
                >
                  S{s.step_index}
                  {hasGuardrail && <AlertTriangle size={11} />}
                </button>
              );
            })}
          </div>

          <span className="mono tabular" style={{ fontSize: 12, color: "var(--ink-muted)" }}>
            Step {totalSteps > 0 ? stepIdx + 1 : 0} / {totalSteps}
          </span>
        </section>

        {/* Active Step Inspector */}
        {currentStep ? (
          <section className="card card-pad" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <strong style={{ fontSize: 15 }}>Step {currentStep.step_index} 执行现场</strong>
                {currentStep.guardrail_event && (
                  <span className="badge badge-amber">
                    <AlertTriangle size={12} />
                    护栏触发：{currentStep.guardrail_event}
                  </span>
                )}
                {(currentStep.parallel_saved_ms ?? 0) > 0 && (
                  <span className="badge badge-parallel badge-mono">
                    <Zap size={11} />
                    并行省 {formatMs(currentStep.parallel_saved_ms)}
                  </span>
                )}
                {(currentStep.compactions ?? []).map((c, ci) => (
                  <span
                    key={ci}
                    className="badge badge-compaction badge-mono"
                    title={`${formatInt(c.chars_before)} → ${formatInt(c.chars_after)} chars`}
                  >
                    <Layers size={11} />
                    {compactionLabel(c.level)}
                  </span>
                ))}
              </div>
              <div className="mono tabular" style={{ fontSize: 11.5, color: "var(--ink-muted)", display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
                <span>耗时 {formatMs(currentStep.elapsed_ms)}</span>
                {(() => {
                  const llmMs = currentStep.llm_ms ?? 0;
                  const toolMs = currentStep.tool_exec_ms ?? 0;
                  const waitMs = currentStep.approval_wait_ms ?? 0;
                  const sum = llmMs + toolMs + waitMs;
                  if (sum <= 0) return null;
                  return (
                    <span
                      style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
                      title={`LLM ${formatMs(llmMs)} · Tool ${formatMs(toolMs)} · HITL ${formatMs(waitMs)}`}
                    >
                      <span className="latency-bar mini" style={{ width: 78 }}>
                        <span className="latency-seg-llm" style={{ width: `${(llmMs / sum) * 100}%` }} />
                        <span className="latency-seg-tool" style={{ width: `${(toolMs / sum) * 100}%` }} />
                        <span className="latency-seg-wait" style={{ width: `${(waitMs / sum) * 100}%` }} />
                      </span>
                      <span>
                        L:{formatMs(llmMs)} T:{formatMs(toolMs)}
                        {waitMs > 0 ? ` W:${formatMs(waitMs)}` : ""}
                      </span>
                    </span>
                  );
                })()}
                <span>
                  Token {formatInt(currentStep.usage.prompt_tokens)} in / {formatInt(currentStep.usage.completion_tokens)} out
                  {(() => {
                    const rate = computeCacheHitRate(
                      currentStep.usage.cached_prompt_tokens,
                      currentStep.usage.prompt_tokens
                    );
                    return rate !== null ? ` (cache ${formatPct(rate, 0)})` : "";
                  })()}
                </span>
                <span>上下文 {formatInt(currentStep.context_chars)} chars</span>
              </div>
            </div>

            {currentStep.thought ? (
              <div>
                <div className="section-kicker" style={{ marginBottom: 6 }}>
                  Assistant Thought / Response
                </div>
                <div className="thought-box">{currentStep.thought}</div>
              </div>
            ) : (
              <div style={{ fontSize: 12, color: "var(--ink-subtle)", fontStyle: "italic" }}>
                （本拍模型直接发起工具调用，未输出显式推理文本）
              </div>
            )}

            {currentStep.tool_calls.length > 0 && (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div className="section-kicker">
                  Tool Calls & Results ({currentStep.tool_calls.length})
                </div>
                {currentStep.tool_calls.map((tc, i) => {
                  const matched =
                    currentStep.tool_results.find((tr) => tr.tool_call_id === tc.id) ??
                    currentStep.tool_results[i];
                  return <ToolCallCard key={tc.id || i} call={tc} result={matched} />;
                })}
              </div>
            )}

            {stepIdx === totalSteps - 1 && trace.final_summary && trace.final_summary !== currentStep.thought && (
              <div>
                <div className="section-kicker" style={{ marginBottom: 6 }}>
                  Final Summary
                </div>
                <div className="thought-box" style={{ borderLeftColor: "var(--green)" }}>
                  {trace.final_summary}
                </div>
              </div>
            )}
          </section>
        ) : (
          <section className="card card-pad-sm" style={{ color: "var(--ink-muted)" }}>
            本次运行没有记录步骤。
          </section>
        )}

        {/* Colorized Unified Diff Viewer */}
        <section>
          <div className="section-head">
            <div>
              <div className="section-kicker">CAPTURED GIT PATCH</div>
              <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>
                沙箱产出的统一补丁（Unified Diff）
              </h3>
            </div>
            <span className="mono" style={{ fontSize: 12, color: "var(--ink-muted)" }}>
              修改文件数：{trace.modified_files.length}
            </span>
          </div>
          <DiffViewer
            patchDiff={trace.patch_diff}
            touchedTestFiles={ev?.touched_test_files ?? []}
          />
        </section>

        {/* Two-Stage Anti-Cheat Eval Card */}
        <EvalCard evalResult={ev} />
      </div>
    </div>
  );
}
