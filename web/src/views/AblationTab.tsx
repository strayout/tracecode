import { useMemo, useState } from "react";
import { ArrowUpRight, CheckCircle2, XCircle } from "lucide-react";
import { HoldoutPanel } from "./HoldoutPanel";
import type {
  BenchmarkSummary,
  Boltons513Evidence,
  BundleRun,
  ModeSummary,
  RouterCalibrationSummary,
  TaskSpec,
  UpstreamSuiteEvidence,
  V2EvalSummary,
  V2SuiteSummary,
  V31VsV32Comparison,
  V3EvalSummary,
  V3SubagentAccounting,
} from "../types";
import {
  formatCny,
  formatDuration,
  formatInt,
  formatMs,
  formatPct,
  modeLabel,
  shortTaskCode,
  shortTaskName,
} from "../utils/format";

interface AblationTabProps {
  summary: BenchmarkSummary;
  v2Eval?: V2EvalSummary | null;
  v3Eval?: V3EvalSummary | null;
  v3SubagentAccounting?: V3SubagentAccounting | null;
  routerGate?: RouterCalibrationSummary | null;
  boltonsEvidence?: Boltons513Evidence | null;
  upstreamSuite?: UpstreamSuiteEvidence | null;
  v31VsV32?: V31VsV32Comparison | null;
  tasks: TaskSpec[];
  runs: BundleRun[];
  onJumpToRun: (runId: string) => void;
}

const MODES = ["oneshot", "text", "ast"] as const;

export function AblationTab({
  summary,
  v2Eval,
  v3Eval,
  v3SubagentAccounting,
  routerGate,
  boltonsEvidence,
  upstreamSuite,
  v31VsV32,
  tasks,
  runs,
  onJumpToRun,
}: AblationTabProps) {
  const [hoveredTaskIdx, setHoveredTaskIdx] = useState<number | null>(null);
  const [onlyFailures, setOnlyFailures] = useState(false);
  const upstreamRows = [
    ...(boltonsEvidence?.rounds.flatMap(rd => rd.runs.map(run => ({
      id: boltonsEvidence.task_id,
      repository: "https://github.com/mahmoud/boltons",
      source: "https://github.com/mahmoud/boltons/pull/513",
      label: `${boltonsEvidence.license} · R${rd.round} (${rd.max_steps}/${formatInt(rd.max_tokens)})`,
      run,
    }))) ?? []),
    ...(upstreamSuite?.tasks.flatMap(t => t.runs.map(run => ({
      id: t.task_id, repository: t.repository, source: t.pull_request,
      label: `${t.license} · ${formatInt(t.source_loc)} LOC`, run,
    }))) ?? []),
  ];
  const passed = upstreamRows.filter(({run}) => run.original_verdict.regression_pass);
  const solved = passed.filter(({run}) => run.completed_normally);
  const replays = [boltonsEvidence?.verified_replay, upstreamSuite?.verified_replay];
  const matched = replays.reduce((n, r) => n + (r?.verdicts_matched ?? 0), 0);
  const checked = replays.reduce((n, r) => n + (r?.verdicts_checked ?? 0), 0);

  // Build task_id -> mode -> BundleRun map (real benchmark runs only)
  const matrixMap = useMemo(() => {
    const map = new Map<string, Record<string, BundleRun>>();
    for (const r of runs) {
      if (r.is_demo || r.trace.mode === "demo_cheat" || r.trace.run_id.startsWith("live-")) continue;
      const entry = map.get(r.trace.task_id) ?? {};
      entry[r.trace.mode] = r;
      map.set(r.trace.task_id, entry);
    }
    return map;
  }, [runs]);

  const slice2Tasks = useMemo(
    () => tasks.filter((t) => /^task_\d+/.test(t.task_id)),
    [tasks]
  );

  const tokenPairs = useMemo(() => {
    return slice2Tasks.map((t) => {
      const m = matrixMap.get(t.task_id) ?? {};
      const textTok = m.text?.eval?.total_tokens ?? m.text?.trace.total_usage.total_tokens ?? 0;
      const astTok = m.ast?.eval?.total_tokens ?? m.ast?.trace.total_usage.total_tokens ?? 0;
      return {
        taskId: t.task_id,
        code: shortTaskCode(t.task_id),
        name: shortTaskName(t.task_id),
        textTok,
        astTok,
        delta: astTok - textTok,
        deltaPct: textTok > 0 ? ((astTok - textTok) / textTok) * 100 : 0,
      };
    });
  }, [slice2Tasks, matrixMap]);

  const maxToken = useMemo(() => {
    const rawMax = tokenPairs.reduce((mx, p) => Math.max(mx, p.textTok, p.astTok), 10000);
    return Math.ceil(rawMax / 10000) * 10000;
  }, [tokenPairs]);

  const overallAstDeltaPct = useMemo(() => {
    const textTotal = summary.by_mode.text?.total_tokens ?? 0;
    const astTotal = summary.by_mode.ast?.total_tokens ?? 0;
    return textTotal > 0 ? ((astTotal - textTotal) / textTotal) * 100 : 0;
  }, [summary]);

  // SVG Chart 1 geometry (Pass Rates)
  const c1W = 460;
  const c1H = 250;
  const c1PadL = 42;
  const c1PadR = 16;
  const c1PadT = 26;
  const c1PadB = 38;
  const c1PlotW = c1W - c1PadL - c1PadR;
  const c1PlotH = c1H - c1PadT - c1PadB;

  // SVG Chart 2 geometry (Per-task Tokens)
  const c2W = 680;
  const c2H = 250;
  const c2PadL = 48;
  const c2PadR = 16;
  const c2PadT = 30;
  const c2PadB = 38;
  const c2PlotW = c2W - c2PadL - c2PadR;
  const c2PlotH = c2H - c2PadT - c2PadB;

  const hoveredPair = hoveredTaskIdx !== null ? tokenPairs[hoveredTaskIdx] : null;
  const t04Idx = tokenPairs.findIndex((p) => p.taskId === "task_04_mini_template_engine");

  const compOneshotText = summary.comparisons["oneshot_vs_text"];
  const compTextAst = summary.comparisons["text_vs_ast"];

  return (
    <div>
      <HoldoutPanel />
      <div className="section-head" style={{ marginBottom: 16 }}>
        <div>
          <div className="section-kicker">CONTROLLED ABLATION DASHBOARD · 12 TASKS × 3 MODES</div>
          <h1 className="editorial-h2" style={{ fontSize: 24 }}>
            消融实验大盘：单轮 vs 多步文本 vs 多步 AST 符号检索
          </h1>
        </div>
        <span className="badge badge-mono tabular">
          model: {summary.models[0]} · {summary.runs_count} 真实运行
        </span>
      </div>

      {/* Charts Row */}
      <div className="charts-grid">
        {/* Chart 1: Grouped Bar Chart Pass Rates */}
        <section className="card chart-card">
          <div>
            <div className="section-kicker">CHART 01 · PASS RATE COMPARISON</div>
            <h3 style={{ margin: "3px 0 0", fontSize: 15.5, fontWeight: 700 }}>
              三模式通过率对比（Visible / Hidden / Regression）
            </h3>
          </div>

          <div className="chart-legend">
            <span>
              <i className="legend-dot" style={{ background: "#255E8A" }} />
              Visible Pass
            </span>
            <span>
              <i className="legend-dot" style={{ background: "#1B6B50" }} />
              Hidden Pass
            </span>
            <span>
              <i className="legend-dot" style={{ background: "#1A1917" }} />
              Regression Pass
            </span>
          </div>

          <svg
            viewBox={`0 0 ${c1W} ${c1H}`}
            style={{ width: "100%", height: "auto", display: "block" }}
            role="img"
            aria-label="三模式通过率对比柱状图"
          >
            {[0, 0.25, 0.5, 0.75, 1].map((tick) => {
              const y = c1PadT + c1PlotH * (1 - tick);
              return (
                <g key={tick}>
                  <line
                    x1={c1PadL}
                    x2={c1W - c1PadR}
                    y1={y}
                    y2={y}
                    stroke="#E2DDD3"
                    strokeDasharray={tick === 0 ? undefined : "3 3"}
                  />
                  <text
                    x={c1PadL - 6}
                    y={y + 4}
                    textAnchor="end"
                    fontSize="10.5"
                    fill="#837D73"
                    fontFamily="var(--font-mono)"
                  >
                    {Math.round(tick * 100)}%
                  </text>
                </g>
              );
            })}

            {MODES.map((mode, mIdx) => {
              const ms = summary.by_mode[mode];
              const groupW = c1PlotW / MODES.length;
              const groupX = c1PadL + mIdx * groupW;
              const barW = 26;
              const gap = 8;
              const startX = groupX + (groupW - (barW * 3 + gap * 2)) / 2;
              const bars = [
                { val: ms?.visible_pass_rate ?? 0, color: "#255E8A" },
                { val: ms?.hidden_pass_rate ?? 0, color: "#1B6B50" },
                { val: ms?.regression_pass_rate ?? 0, color: "#1A1917" },
              ];
              return (
                <g key={mode}>
                  {bars.map((b, bIdx) => {
                    const h = Math.max(0, b.val * c1PlotH);
                    const x = startX + bIdx * (barW + gap);
                    const y = c1PadT + c1PlotH - h;
                    return (
                      <g key={bIdx}>
                        <rect x={x} y={y} width={barW} height={h} rx={3} fill={b.color} />
                        <text
                          x={x + barW / 2}
                          y={y - 6}
                          textAnchor="middle"
                          fontSize="9.5"
                          fontWeight="600"
                          fill="#1A1917"
                          fontFamily="var(--font-mono)"
                        >
                          {formatPct(b.val, b.val === 1 ? 0 : 1)}
                        </text>
                      </g>
                    );
                  })}
                  <text
                    x={groupX + groupW / 2}
                    y={c1H - 12}
                    textAnchor="middle"
                    fontSize="12"
                    fontWeight="700"
                    fill="#1A1917"
                    fontFamily="var(--font-mono)"
                  >
                    {mode}
                  </text>
                </g>
              );
            })}
          </svg>
        </section>

        {/* Chart 2: Per-Task Paired Bar Chart text vs ast Tokens */}
        <section className="card chart-card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 10, flexWrap: "wrap" }}>
            <div>
              <div className="section-kicker">CHART 02 · PER-TASK TOKEN COST (TEXT VS AST)</div>
              <h3 style={{ margin: "3px 0 0", fontSize: 15.5, fontWeight: 700 }}>
                12 道任务 Token 消耗逐项对比（text vs ast）
              </h3>
            </div>
            <span className="badge badge-amber badge-mono tabular">
              总体增量 +{overallAstDeltaPct.toFixed(2)}%
            </span>
          </div>

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <div className="chart-legend">
              <span>
                <i className="legend-dot" style={{ background: "#5C574F" }} />
                text（纯文本检索）
              </span>
              <span>
                <i className="legend-dot" style={{ background: "#255E8A" }} />
                ast（启用 search_ast）
              </span>
            </div>
            <div
              className="mono tabular"
              style={{
                fontSize: 11.5,
                color: hoveredPair ? "var(--ink)" : "var(--ink-subtle)",
                background: hoveredPair ? "var(--surface-soft)" : "transparent",
                padding: hoveredPair ? "2px 8px" : "2px 0",
                borderRadius: 5,
              }}
            >
              {hoveredPair
                ? `${hoveredPair.code} ${hoveredPair.name}: text ${formatInt(hoveredPair.textTok)} vs ast ${formatInt(hoveredPair.astTok)} (${hoveredPair.delta >= 0 ? "+" : ""}${formatInt(hoveredPair.delta)}, ${hoveredPair.deltaPct >= 0 ? "+" : ""}${hoveredPair.deltaPct.toFixed(1)}%)`
                : "悬停柱组查看单题差值 · T04 省 6,436 tok"}
            </div>
          </div>

          <svg
            viewBox={`0 0 ${c2W} ${c2H}`}
            style={{ width: "100%", height: "auto", display: "block" }}
            role="img"
            aria-label="12道任务 text 与 ast Token 消耗对比图"
          >
            {[0, 0.25, 0.5, 0.75, 1].map((ratio) => {
              const val = Math.round(maxToken * ratio);
              const y = c2PadT + c2PlotH * (1 - ratio);
              return (
                <g key={ratio}>
                  <line
                    x1={c2PadL}
                    x2={c2W - c2PadR}
                    y1={y}
                    y2={y}
                    stroke="#E2DDD3"
                    strokeDasharray={ratio === 0 ? undefined : "3 3"}
                  />
                  <text
                    x={c2PadL - 6}
                    y={y + 4}
                    textAnchor="end"
                    fontSize="10"
                    fill="#837D73"
                    fontFamily="var(--font-mono)"
                  >
                    {val === 0 ? "0" : `${Math.round(val / 1000)}k`}
                  </text>
                </g>
              );
            })}

            {tokenPairs.map((p, idx) => {
              const slotW = c2PlotW / tokenPairs.length;
              const slotX = c2PadL + idx * slotW;
              const barW = Math.max(10, Math.floor((slotW - 14) / 2));
              const startX = slotX + (slotW - (barW * 2 + 3)) / 2;
              const hText = (p.textTok / maxToken) * c2PlotH;
              const hAst = (p.astTok / maxToken) * c2PlotH;
              const isHover = hoveredTaskIdx === idx;
              const isT04 = idx === t04Idx;
              return (
                <g
                  key={p.taskId}
                  onMouseEnter={() => setHoveredTaskIdx(idx)}
                  onMouseLeave={() => setHoveredTaskIdx(null)}
                  style={{ cursor: "pointer" }}
                >
                  {isHover && (
                    <rect
                      x={slotX + 2}
                      y={c2PadT}
                      width={slotW - 4}
                      height={c2PlotH}
                      fill="#E8F0F6"
                      opacity={0.55}
                      rx={4}
                    />
                  )}
                  <rect
                    x={startX}
                    y={c2PadT + c2PlotH - hText}
                    width={barW}
                    height={hText}
                    rx={2.5}
                    fill="#5C574F"
                  />
                  <rect
                    x={startX + barW + 3}
                    y={c2PadT + c2PlotH - hAst}
                    width={barW}
                    height={hAst}
                    rx={2.5}
                    fill={isT04 ? "#1B6B50" : "#255E8A"}
                  />
                  {isT04 && (
                    <g>
                      <text
                        x={slotX + slotW / 2}
                        y={c2PadT + c2PlotH - Math.max(hText, hAst) - 7}
                        textAnchor="middle"
                        fontSize="9.5"
                        fontWeight="700"
                        fill="#1B6B50"
                        fontFamily="var(--font-mono)"
                      >
                        -6.4k
                      </text>
                    </g>
                  )}
                  <text
                    x={slotX + slotW / 2}
                    y={c2H - 14}
                    textAnchor="middle"
                    fontSize="10.5"
                    fontWeight={isHover || isT04 ? "700" : "500"}
                    fill={isT04 ? "#1B6B50" : "#1A1917"}
                    fontFamily="var(--font-mono)"
                  >
                    {p.code}
                  </text>
                </g>
              );
            })}
          </svg>
        </section>
      </div>

      {/* 12 x 3 Interactive Matrix Table */}
      <section className="card" style={{ marginBottom: 20, overflow: "hidden" }}>
        <div
          style={{
            padding: "16px 20px",
            borderBottom: "1px solid var(--border)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 8,
          }}
        >
          <div>
            <div className="section-kicker">INTERACTIVE 12 × 3 BENCHMARK MATRIX</div>
            <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>
              全量实验矩阵（点击任意单元格直接跳转对应白盒回放）
            </h3>
          </div>
          <span style={{ fontSize: 12, color: "var(--ink-muted)" }}>
            共 12 道多文件任务 · 36 次真实运行
          </span>
        </div>

        <div className="matrix-wrap" style={{ marginBottom: 0 }}>
          <table className="matrix-table">
            <thead>
              <tr>
                <th style={{ minWidth: 260 }}>任务（源码文件 / LOC）</th>
                <th style={{ minWidth: 200 }}>oneshot（单轮无反馈）</th>
                <th style={{ minWidth: 200 }}>text（多步纯文本）</th>
                <th style={{ minWidth: 200 }}>ast（多步 + search_ast）</th>
              </tr>
            </thead>
            <tbody>
              {slice2Tasks.map((t) => {
                const row = matrixMap.get(t.task_id) ?? {};
                return (
                  <tr key={t.task_id}>
                    <td>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 3 }}>
                        <span className="badge badge-mono">{shortTaskCode(t.task_id)}</span>
                        <strong style={{ fontSize: 13 }}>{shortTaskName(t.task_id)}</strong>
                      </div>
                      <div style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
                        {t.source_file_count} 源文件 · {t.source_loc} LOC · {t.difficulty}
                      </div>
                    </td>
                    {MODES.map((m) => {
                      const run = row[m];
                      const ev = run?.eval;
                      if (!run || !ev) {
                        return (
                          <td key={m} style={{ color: "var(--ink-subtle)" }}>
                            —
                          </td>
                        );
                      }
                      return (
                        <td key={m}>
                          <button
                            type="button"
                            className={`matrix-cell-btn ${ev.regression_pass ? "" : "fail"}`}
                            onClick={() => onJumpToRun(run.trace.run_id)}
                          >
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", width: "100%" }}>
                              <span
                                style={{
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 5,
                                  fontWeight: 700,
                                  fontSize: 12,
                                  color: ev.regression_pass ? "var(--green)" : "var(--red)",
                                }}
                              >
                                {ev.regression_pass ? <CheckCircle2 size={13} /> : <XCircle size={13} />}
                                {ev.regression_pass ? "PASS" : "FAIL"}
                              </span>
                              <ArrowUpRight size={13} style={{ color: "var(--ink-subtle)" }} />
                            </div>
                            <div style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
                              {ev.steps_count} 步 · {formatInt(ev.total_tokens)} tok · {formatCny(ev.estimated_cost_cny, 3)}
                            </div>
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Paired Delta Cards */}
      <section className="delta-grid">
        {compOneshotText && (
          <div className="card card-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div>
                <div className="section-kicker">PAIRED COMPARISON · 01</div>
                <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>
                  oneshot → text（引入沙箱反馈循环）
                </h3>
              </div>
              <span className="badge badge-green tabular">
                +{compOneshotText.wins.length} 胜 / {compOneshotText.losses.length} 负
              </span>
            </div>
            <div className="tabular" style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10 }}>
              <div className="card-soft card-pad-sm">
                <div className="meta-stat-label">共享任务</div>
                <div className="meta-stat-val">{compOneshotText.shared_tasks} 道</div>
              </div>
              <div className="card-soft card-pad-sm">
                <div className="meta-stat-label">均步数增量</div>
                <div className="meta-stat-val">+{compOneshotText.avg_step_delta.toFixed(2)} 步</div>
              </div>
              <div className="card-soft card-pad-sm">
                <div className="meta-stat-label">均 Token 增量</div>
                <div className="meta-stat-val">+{formatInt(compOneshotText.avg_token_delta)}</div>
              </div>
            </div>
            <div style={{ fontSize: 12.5, color: "var(--ink-muted)", lineHeight: 1.6 }}>
              净胜任务：<span className="mono">{compOneshotText.wins.join(", ") || "无"}</span>；共同通过{" "}
              <strong className="tabular">{compOneshotText.both_pass.length}</strong> 道，共同失败{" "}
              <strong className="tabular">{compOneshotText.both_fail.length}</strong> 道。多步沙箱反馈循环将回归通过率从 91.7% 提升至 100.0%。
            </div>
          </div>
        )}

        {compTextAst && (
          <div className="card card-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div>
                <div className="section-kicker">PAIRED COMPARISON · 02</div>
                <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>
                  text → ast（叠加 search_ast 符号定位）
                </h3>
              </div>
              <span className="badge badge-blue tabular">
                {compTextAst.wins.length} 胜 / {compTextAst.losses.length} 负（均 12/12）
              </span>
            </div>
            <div className="tabular" style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10 }}>
              <div className="card-soft card-pad-sm">
                <div className="meta-stat-label">共享任务</div>
                <div className="meta-stat-val">{compTextAst.shared_tasks} 道</div>
              </div>
              <div className="card-soft card-pad-sm">
                <div className="meta-stat-label">均步数增量</div>
                <div className="meta-stat-val">+{compTextAst.avg_step_delta.toFixed(2)} 步</div>
              </div>
              <div className="card-soft card-pad-sm">
                <div className="meta-stat-label">均 Token 增量</div>
                <div className="meta-stat-val">+{formatInt(compTextAst.avg_token_delta)}</div>
              </div>
            </div>
            <div style={{ fontSize: 12.5, color: "var(--ink-muted)", lineHeight: 1.6 }}>
              在中小规模代码库（31–565 LOC）中，AST 工具被 100% 主动调用，但未减少后续整文件{" "}
              <span className="mono">read_file</span> 次数，反而因额外工具输出在后续多轮中被反复携带，导致总 Token{" "}
              <strong>+{overallAstDeltaPct.toFixed(2)}%</strong>（输入 Token <strong>+11.66%</strong>，占总增量 99.87%）。
            </div>
          </div>
        )}
      </section>

      {/* V2 Eval Suites (rendered automatically when showcaseBundle.v2_eval is present) */}
      {v2Eval && (v2Eval.suites.v2_stress || v2Eval.suites.realworld) && (
        <section style={{ marginTop: 24, display: "flex", flexDirection: "column", gap: 18 }}>
          <div className="section-head" style={{ marginBottom: 0 }}>
            <div>
              <div className="section-kicker">
                TRACECODE V2.0 EVALUATION SUITES · MODEL: {v2Eval.model}
              </div>
              <h2 className="editorial-h2" style={{ fontSize: 22 }}>
                V2 运行时压力套件与真实工程 Bug 同条件对照
              </h2>
            </div>
            <span className="badge badge-mono tabular">
              {v2Eval.total_runs} runs · budget ${v2Eval.budget_spent_usd.toFixed(2)} / ${v2Eval.budget_limit_usd.toFixed(2)}
            </span>
          </div>

          {v2Eval.suites.v2_stress && (
            <V2SuiteCard
              kicker="SUITE A · V1-LEGACY VS V2-TRACECODE PRESSURE SUITE"
              title="V1-legacy vs V2-TraceCode 压力套件对照"
              suite={v2Eval.suites.v2_stress}
              preferredModes={["v1_legacy", "text", "ast"]}
            />
          )}

          {v2Eval.suites.realworld && (
            <V2SuiteCard
              kicker="SUITE B · TRACECODE V2 VS MINI-SWE-AGENT"
              title="TraceCode V2 vs mini-SWE-agent 真实工程 Bug 同条件对照"
              suite={v2Eval.suites.realworld}
              preferredModes={["text", "ast", "miniswe"]}
            />
          )}
        </section>
      )}

      {/* V3.1 Evaluation Dashboard: Multi-Trial, Subagent Token Accounting, Router Calibration & Upstream OSS */}
      {(v3Eval || v3SubagentAccounting || boltonsEvidence || upstreamSuite) && (
        <section style={{ marginTop: 28, display: "flex", flexDirection: "column", gap: 18 }}>
          <div className="section-head" style={{ marginBottom: 0 }}>
            <div>
              <div className="section-kicker">
                TRACECODE V3.1 EMPIRICAL SUITE · MODEL: {v3Eval?.model ?? "gpt-6.3-astra"}
              </div>
              <h2 className="editorial-h2" style={{ fontSize: 22 }}>
                V3.1 多轮稳定性、子代理用量、路由校准与上游缺陷复验
              </h2>
            </div>
            {v3Eval && (
              <span className="badge badge-green badge-mono tabular">
                {v3Eval.actual_total_runs ?? 84} Docker runs · ${Number(v3Eval.matrix_total_cost_usd ?? 0).toFixed(2)} USD
              </span>
            )}
          </div>

          {/* 1. V3.0 Subagent Accounting + Long-Horizon / Recovery Matrix */}
          {v3SubagentAccounting && (
            <div className="card" style={{ overflow: "hidden" }}>
              <div
                style={{
                  padding: "14px 18px",
                  borderBottom: "1px solid var(--border)",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                }}
              >
                <div>
                  <div className="section-kicker">V3.0 LONG-HORIZON &amp; RECOVERY · H-V3-2 FULL TOKEN ACCOUNTING</div>
                  <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>
                    大仓库探索子代理 &amp; 恢复陷阱集（含子代理真实 Token 补算）
                  </h3>
                </div>
                {routerGate?.v31_auto && routerGate?.v30_auto && (
                  <span className="badge badge-blue badge-mono tabular">
                    V3.0→V3.1 auto: {routerGate.v30_auto.passed}/{routerGate.v30_auto.runs} → {routerGate.v31_auto.passed}/{routerGate.v31_auto.runs}
                  </span>
                )}
              </div>
              <div className="matrix-wrap" style={{ marginBottom: 0 }}>
                <table className="matrix-table">
                  <thead>
                    <tr>
                      <th>套件 :: 模式</th>
                      <th>通过</th>
                      <th>主代理 Token</th>
                      <th>子代理 Token（调用数）</th>
                      <th>真实总 Token</th>
                      <th>总估价（上界）</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(v3SubagentAccounting.by_suite_mode).map(([key, b]) => (
                      <tr key={key}>
                        <td><span className="badge badge-mono">{key}</span></td>
                        <td>
                          <strong style={{ color: b.passed === b.runs ? "var(--green)" : "var(--amber)" }}>
                            {b.passed}/{b.runs}
                          </strong>
                        </td>
                        <td className="tabular">{formatInt(b.parent_tokens)}</td>
                        <td className="tabular">
                          {b.subagent_calls > 0
                            ? `${formatInt(b.subagent_tokens)} (${b.subagent_calls}x)`
                            : "0"}
                        </td>
                        <td className="tabular"><strong>{formatInt(b.true_total_tokens)}</strong></td>
                        <td className="tabular">{formatCny(b.true_total_cost_upper_cny, 2)}</td>
                      </tr>
                    ))}
                    {routerGate?.v31_auto && (
                      <tr style={{ background: "rgba(37, 99, 235, 0.04)" }}>
                        <td><span className="badge badge-blue badge-mono">longhorizon::auto (V3.1 校准后)</span></td>
                        <td>
                          <strong style={{ color: routerGate.v31_auto.passed === routerGate.v31_auto.runs ? "var(--green)" : "var(--amber)" }}>
                            {routerGate.v31_auto.passed}/{routerGate.v31_auto.runs}
                          </strong>
                        </td>
                        <td className="tabular">{formatInt(routerGate.v31_auto.total_tokens)}</td>
                        <td className="tabular">0 (阈值已上调)</td>
                        <td className="tabular"><strong>{formatInt(routerGate.v31_auto.total_tokens)}</strong></td>
                        <td className="tabular">{formatCny(routerGate.v31_auto.cost_cny, 2)}</td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              <div style={{ padding: "10px 18px", fontSize: 12, color: "var(--ink-muted)", borderTop: "1px solid var(--border)" }}>
                诚实披露：&lt;1k LOC 仓库冷启动子代理产生 9.3k–22.8k Token 开销，确定性测试下启用 LLM `/goal` 裁判成本升至 2.23×；V3.1 校准路由器据此将 `explore` 阈值上调至 ≥15 文件 / ≥2,500 LOC，并对 ≥450 LOC 单文件自动开启 `ast`。
              </div>
            </div>
          )}

          {/* Both budget rounds count, including attempts that produced no patch. */}
          {upstreamRows.length > 0 && (
            <div className="card" style={{ overflow: "hidden" }}>
              <div style={{ padding: "16px 18px", borderBottom: "1px solid var(--border)" }}>
                <div className="section-kicker">UPSTREAM · DOCKER REPLAY</div>
                <h3 style={{ margin: "5px 0 12px", fontSize: 17 }}>
                  开源缺陷复验 · {new Set(upstreamRows.map(r => r.repository)).size} 个仓库，{new Set(upstreamRows.map(r => r.id)).size} 个 PR
                </h3>
                <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                  <span className="badge badge-green tabular">判定复现 {matched}/{checked}</span>
                  <span className="badge badge-blue tabular">补丁过测 {passed.length}/{upstreamRows.length}</span>
                  <span className="badge tabular">正常完成且过测 {solved.length}/{upstreamRows.length}</span>
                  <label style={{ marginLeft: "auto", cursor: "pointer", fontSize: 13 }}>
                    <input type="checkbox" checked={onlyFailures} onChange={e => setOnlyFailures(e.target.checked)} />
                    {" "}只看未完成或未通过
                  </label>
                </div>
              </div>
              <div className="matrix-wrap" style={{ marginBottom: 0 }}>
                <table className="matrix-table">
                  <thead>
                    <tr>
                      <th>任务 / 条件</th><th>模式</th><th>运行状态</th><th>补丁过测</th>
                      <th>步数</th><th>总 Token（缓存）</th><th>耗时</th><th>估价</th>
                    </tr>
                  </thead>
                  <tbody>
                    {upstreamRows.filter(({run}) => !onlyFailures || !run.completed_normally || !run.original_verdict.regression_pass)
                      .map(({id, source, label, run}) => (
                        <tr key={[id, label, run.mode].join("/")}>
                          <td>
                            <a className="mono" href={source} target="_blank" rel="noreferrer">{id} ↗</a>
                            <div style={{ fontSize: 11, color: "var(--ink-muted)" }}>{label}</div>
                          </td>
                          <td><span className="badge badge-mono">{run.mode}</span></td>
                          <td title={run.stop_reason}>
                            {run.completed_normally ? "完成" : run.stop_reason === "token_budget_exceeded" ? "Token 超限"
                              : run.stop_reason === "max_steps_reached" ? "步数用尽" : run.stop_reason}
                          </td>
                          <td title={run.original_verdict.failure_reason || run.patch_sha256}>
                            <strong style={{ color: run.original_verdict.regression_pass ? "var(--green)" : "var(--red)" }}>
                              {run.original_verdict.regression_pass ? "PASS" : "FAIL"}
                            </strong>
                            {run.patch_sha256 === "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855" && <small> · 空补丁</small>}
                          </td>
                          <td className="tabular">{run.steps_count}</td>
                          <td className="tabular">{formatInt(run.usage.total_tokens)} ({formatInt(run.usage.cached_prompt_tokens ?? 0)})</td>
                          <td className="tabular">{formatDuration(run.duration_sec)}</td>
                          <td className="tabular">{formatCny(run.estimated_cost_cny, 2)}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
              <div style={{ padding: "12px 18px", fontSize: 12, color: "var(--ink-muted)", borderTop: "1px solid var(--border)" }}>
                判定复现统计相同补丁在独立环境重测后与历史判定一致的次数，包含失败记录。
                补丁过测要求可见和隐藏测试均通过，且未触碰受保护测试。运行超限时会保留已有补丁。
              </div>
            </div>
          )}

          {/* V3.1 -> V3.2 Upstream Tooling Upgrade Comparison */}
          {v31VsV32 && v31VsV32.rows.length > 0 && (
            <div className="card" style={{ overflow: "hidden" }}>
              <div
                style={{
                  padding: "14px 18px",
                  borderBottom: "1px solid var(--border)",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                }}
              >
                <div>
                  <div className="section-kicker">
                    V3.1 → V3.2 UPSTREAM TOOLING UPGRADE · run_python + read_symbol + NO-PATCH GUARD
                  </div>
                  <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>
                    三仓真实开源 PR 前后同条件对比（V3.1 vs V3.2）
                  </h3>
                </div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <span className="badge badge-blue badge-mono tabular">
                    通过：{v31VsV32.v31_passed}/{v31VsV32.total_pairs} → {v31VsV32.v32_passed}/{v31VsV32.total_pairs}
                  </span>
                  <span className="badge badge-green badge-mono tabular">
                    0-LLM Replay {v31VsV32.replay_matched}/{v31VsV32.replay_checked}
                  </span>
                </div>
              </div>
              <div className="matrix-wrap" style={{ marginBottom: 0 }}>
                <table className="matrix-table">
                  <thead>
                    <tr>
                      <th>任务</th>
                      <th>模式</th>
                      <th>V3.1 → V3.2 过测</th>
                      <th>V3.1 Token</th>
                      <th>V3.2 Token</th>
                      <th>Token 变化</th>
                      <th>V3.1 → V3.2 耗时</th>
                    </tr>
                  </thead>
                  <tbody>
                    {v31VsV32.rows.map((r) => (
                      <tr key={`v32-${r.task_id}-${r.mode}`}>
                        <td><span className="mono" style={{ fontWeight: 600 }}>{r.task_id}</span></td>
                        <td><span className={`badge badge-mono ${r.mode === "ast" ? "badge-blue" : ""}`}>{r.mode}</span></td>
                        <td>
                          <span style={{ color: r.v31_pass ? "var(--green)" : "var(--red)" }}>{r.v31_pass ? "PASS" : "FAIL"}</span>
                          {" → "}
                          <strong style={{ color: r.v32_pass ? "var(--green)" : "var(--red)" }}>{r.v32_pass ? "PASS" : "FAIL"}</strong>
                        </td>
                        <td className="tabular">{formatInt(r.v31_tokens)}</td>
                        <td className="tabular"><strong>{formatInt(r.v32_tokens)}</strong></td>
                        <td className="tabular" style={{ color: r.token_delta_pct <= 0 ? "var(--green)" : "var(--amber)" }}>
                          {r.token_delta_pct > 0 ? "+" : ""}{r.token_delta_pct.toFixed(1)}%
                        </td>
                        <td className="tabular">
                          {formatDuration(r.v31_dur_sec)} → {formatDuration(r.v32_dur_sec)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div style={{ padding: "10px 18px", fontSize: 12, color: "var(--ink-muted)", borderTop: "1px solid var(--border)" }}>
                总 Token：{formatInt(v31VsV32.v31_total_tokens)} → <strong>{formatInt(v31VsV32.v32_total_tokens)}</strong>（
                {v31VsV32.total_token_delta_pct > 0 ? "+" : ""}{v31VsV32.total_token_delta_pct.toFixed(1)}%），
                总估价：{formatCny(v31VsV32.v31_total_cost_cny, 2)} → <strong>{formatCny(v31VsV32.v32_total_cost_cny, 2)}</strong>。
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}

function V2SuiteCard({
  kicker,
  title,
  suite,
  preferredModes,
}: {
  kicker: string;
  title: string;
  suite: V2SuiteSummary;
  preferredModes: string[];
}) {
  const orderedModes = useMemo(() => {
    const keys = Object.keys(suite.by_mode || {});
    const sorted: string[] = [];
    for (const m of preferredModes) {
      if (keys.includes(m)) sorted.push(m);
    }
    for (const m of keys) {
      if (!sorted.includes(m)) sorted.push(m);
    }
    return sorted;
  }, [suite.by_mode, preferredModes]);

  return (
    <div className="card" style={{ overflow: "hidden" }}>
      <div
        style={{
          padding: "14px 18px",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 8,
        }}
      >
        <div>
          <div className="section-kicker">{kicker}</div>
          <h3 style={{ margin: "2px 0 0", fontSize: 16, fontWeight: 700 }}>{title}</h3>
        </div>
        <span className="badge badge-blue badge-mono tabular">
          {suite.runs_count} runs · modes: {orderedModes.join(" / ")}
        </span>
      </div>

      <div className="matrix-wrap" style={{ marginBottom: 0 }}>
        <table className="matrix-table">
          <thead>
            <tr>
              <th>模式</th>
              <th>回归通过率</th>
              <th>均步数</th>
              <th>均 Token / 缓存命中</th>
              <th>均耗时 (LLM / Tool)</th>
              <th>压缩 / 并行省时</th>
              <th>编辑失败 / 自恢复</th>
              <th>总估价</th>
            </tr>
          </thead>
          <tbody>
            {orderedModes.map((mode) => {
              const ms: ModeSummary = suite.by_mode[mode];
              return (
                <tr key={mode}>
                  <td>
                    <span
                      className={`badge badge-mono ${
                        mode === "text" || mode === "ast"
                          ? "badge-blue"
                          : mode === "miniswe"
                            ? "badge-amber"
                            : ""
                      }`}
                    >
                      {modeLabel(mode)}
                    </span>
                  </td>
                  <td>
                    <strong
                      style={{
                        color:
                          ms.regression_pass_rate >= 0.8
                            ? "var(--green)"
                            : ms.regression_pass_rate >= 0.5
                              ? "var(--amber)"
                              : "var(--red)",
                      }}
                    >
                      {formatPct(ms.regression_pass_rate, 1)}
                    </strong>{" "}
                    <span style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
                      ({ms.regression_pass_count}/{ms.tasks_total})
                    </span>
                  </td>
                  <td>{ms.avg_steps.toFixed(2)}</td>
                  <td>
                    {formatInt(ms.avg_tokens)}
                    {ms.cache_hit_rate !== undefined && (
                      <div style={{ fontSize: 11, color: "var(--ink-muted)" }}>
                        cache {formatPct(ms.cache_hit_rate, 1)}
                      </div>
                    )}
                  </td>
                  <td>
                    {formatDuration(ms.avg_duration_sec)}
                    {(ms.avg_llm_sec !== undefined || ms.avg_tool_sec !== undefined) && (
                      <div style={{ fontSize: 11, color: "var(--ink-muted)" }}>
                        L {formatDuration(ms.avg_llm_sec)} / T {formatDuration(ms.avg_tool_sec)}
                      </div>
                    )}
                  </td>
                  <td>
                    <span>{ms.compaction_count ?? 0} 次</span>
                    <div style={{ fontSize: 11, color: "var(--ink-muted)" }}>
                      {ms.parallel_saved_ms ? `省 ${formatMs(ms.parallel_saved_ms)}` : "0ms"}
                    </div>
                  </td>
                  <td>
                    {ms.edit_failure_count ?? 0} / {ms.edit_recovery_count ?? 0}
                  </td>
                  <td>{formatCny(ms.total_cost_cny, 2)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
