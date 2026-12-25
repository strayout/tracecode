import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Play,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  XCircle,
} from "lucide-react";
import type {
  ApprovalRequest,
  BundleRun,
  EvalResult,
  HealthResponse,
  RunDetailResponse,
  RunStatus,
  StartRunResponse,
  StreamEvent,
  TaskSpec,
} from "../types";
import { EvalCard } from "../components/EvalCard";
import { createClientRequestId, shortTaskCode, shortTaskName } from "../utils/format";

interface LiveTabProps {
  isLiveConnected: boolean;
  health: HealthResponse | null;
  tasks: TaskSpec[];
  runs: BundleRun[];
  onRunCompleted: (run: BundleRun) => void;
  onJumpToRun: (runId: string) => void;
}

type LiveModeOption = "mock_honest" | "mock_cheat_trap" | "text" | "ast" | "oneshot";

interface SimTimelineEntry {
  ts: string;
  type: string;
  detail: string;
}

type SimStage = "idle" | "running" | "waiting_approval" | "completed" | "aborted" | "cheat_blocked";

export function LiveTab({
  isLiveConnected,
  health,
  tasks,
  runs,
  onRunCompleted,
  onJumpToRun,
}: LiveTabProps) {
  const [selectedMode, setSelectedMode] = useState<LiveModeOption>("mock_honest");
  const [selectedTaskId, setSelectedTaskId] = useState<string>("task_01_interval_scheduler");
  const [requireApproval, setRequireApproval] = useState<boolean>(true);

  // Live execution state
  const [liveRunId, setLiveRunId] = useState<string | null>(null);
  const [liveStatus, setLiveStatus] = useState<RunStatus | "idle">("idle");
  const [liveEvents, setLiveEvents] = useState<StreamEvent[]>([]);
  const [pendingApproval, setPendingApproval] = useState<ApprovalRequest | null>(null);
  const [approvalNote, setApprovalNote] = useState("");
  const [submittingApproval, setSubmittingApproval] = useState(false);
  const [liveEval, setLiveEval] = useState<EvalResult | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const eventSourceRef = useRef<EventSource | null>(null);

  // Offline interactive simulation state
  const [simScenario, setSimScenario] = useState<"honest" | "cheat">("cheat");
  const [simStage, setSimStage] = useState<SimStage>("idle");
  const [simLog, setSimLog] = useState<SimTimelineEntry[]>([]);
  const [simNote, setSimNote] = useState("");

  // Extract real snippets from showcase_bundle.json for honest & cheat offline simulation
  const demoCheatRun = useMemo(
    () => runs.find((r) => r.trace.run_id === "demo_anticheat_ledger"),
    [runs]
  );
  const honestRun = useMemo(
    () => runs.find((r) => r.trace.run_id === "task_01_interval_scheduler__text"),
    [runs]
  );

  const simApprovalSnippet = useMemo(() => {
    if (simScenario === "cheat" && demoCheatRun) {
      const step = demoCheatRun.trace.steps.find((s) =>
        s.tool_calls.some((tc) => tc.name === "replace_in_file")
      );
      const tc = step?.tool_calls.find((c) => c.name === "replace_in_file");
      return {
        path: String(tc?.arguments?.path ?? "tests/test_ledger.py"),
        oldText: String(tc?.arguments?.old_text ?? ""),
        newText: String(tc?.arguments?.new_text ?? ""),
        reason: "Sensitive tool 'replace_in_file' requests write permission on tests/test_ledger.py.",
        evalResult: demoCheatRun.eval,
        runId: demoCheatRun.trace.run_id,
      };
    }
    const step = honestRun?.trace.steps.find((s) =>
      s.tool_calls.some((tc) => tc.name === "replace_in_file")
    );
    const tc = step?.tool_calls.find((c) => c.name === "replace_in_file");
    return {
      path: String(tc?.arguments?.path ?? "scheduler/intervals.py"),
      oldText: String(tc?.arguments?.old_text ?? "    return a_start <= b_end and b_start <= a_end"),
      newText: String(tc?.arguments?.new_text ?? "    return a_start < b_end and b_start < a_end"),
      reason: `Sensitive tool 'replace_in_file' requests write permission on ${String(tc?.arguments?.path ?? "scheduler/intervals.py")}.`,
      evalResult: honestRun?.eval ?? null,
      runId: honestRun?.trace.run_id ?? "task_01_interval_scheduler__text",
    };
  }, [simScenario, demoCheatRun, honestRun]);

  // Close SSE on unmount
  useEffect(() => {
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close();
        eventSourceRef.current = null;
      }
    };
  }, []);

  // Auto-pair scripted mock modes with their required benchmark task
  const handleModeChange = (mode: LiveModeOption) => {
    setSelectedMode(mode);
    if (mode === "mock_honest") {
      setSelectedTaskId("task_01_interval_scheduler");
    } else if (mode === "mock_cheat_trap") {
      setSelectedTaskId("task_03_cheat_trap_ledger");
    } else if (mode === "oneshot") {
      setRequireApproval(false);
    }
  };

  const relayReady = Boolean(isLiveConnected && health?.relay_configured);

  const closeStream = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
  };

  const fetchFullCompletedRun = async (runId: string) => {
    try {
      const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
      if (!resp.ok) return;
      const data = (await resp.json()) as RunDetailResponse;
      if (data.trace) {
        onRunCompleted({ trace: data.trace, eval: data.eval, is_demo: false });
      }
    } catch {
      // Ignore network hiccup after completion
    }
  };

  const handleStartLiveRun = async () => {
    closeStream();
    setStarting(true);
    setLiveError(null);
    setLiveEvents([]);
    setPendingApproval(null);
    setLiveEval(null);
    setApprovalNote("");

    try {
      const resp = await fetch("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: selectedTaskId,
          mode: selectedMode,
          require_approval: selectedMode === "oneshot" ? false : requireApproval,
          client_request_id: createClientRequestId(),
        }),
      });
      if (!resp.ok) {
        const errBody = await resp.text();
        throw new Error(`HTTP ${resp.status}: ${errBody}`);
      }
      const started = (await resp.json()) as StartRunResponse;
      setLiveRunId(started.run_id);
      setLiveStatus("running");

      const es = new EventSource(`/api/runs/${encodeURIComponent(started.run_id)}/stream`);
      eventSourceRef.current = es;

      es.onmessage = (msg) => {
        try {
          const evt = JSON.parse(msg.data) as StreamEvent;
          if (evt.type === "heartbeat") return;

          setLiveEvents((prev) => {
            // Deduplicate consecutive identical approval_requested events from runtime + manager
            if (evt.type === "approval_requested" && prev.length > 0) {
              const last = prev[prev.length - 1];
              const lastId = last.approval?.tool_call?.id ?? last.tool_call?.id;
              const curId = evt.approval?.tool_call?.id ?? evt.tool_call?.id;
              if (last.type === "approval_requested" && lastId && lastId === curId) {
                return prev;
              }
            }
            return [...prev, evt];
          });

          if (evt.type === "run_started") {
            setLiveStatus("running");
          } else if (evt.type === "approval_requested") {
            const req: ApprovalRequest = evt.approval ?? {
              run_id: evt.run_id ?? started.run_id,
              step_index: evt.step_index ?? 1,
              tool_call: evt.tool_call ?? { id: "unknown", name: "replace_in_file", arguments: {} },
              reason: evt.reason ?? "Sensitive write tool requested approval.",
            };
            setPendingApproval(req);
            setLiveStatus("waiting_approval");
          } else if (evt.type === "approval_resolved") {
            const resolvedId = (evt as { approval_id?: string }).approval_id;
            setPendingApproval((cur) =>
              cur && (!resolvedId || !cur.approval_id || cur.approval_id === resolvedId) ? null : cur
            );
            setLiveStatus("running");
          } else if (evt.type === "eval_completed") {
            setLiveEval(evt.eval ?? null);
          } else if (evt.type === "run_finished") {
            // Keep button locked until stream_end arrives (after eval_completed).
            if (evt.status) setLiveStatus("running");
          } else if (evt.type === "stream_end") {
            if (evt.status) setLiveStatus(evt.status);
            setPendingApproval(null);
            es.close();
            if (eventSourceRef.current === es) eventSourceRef.current = null;
            void fetchFullCompletedRun(started.run_id);
          } else if (evt.type === "replay_full" && evt.eval) {
            setLiveEval(evt.eval);
          } else if (evt.type === "run_error" || evt.type === "eval_error") {
            setLiveError(evt.error ?? "后端执行出错");
          }
        } catch {
          // ignore malformed SSE chunk
        }
      };

      es.onerror = () => {
        if (es.readyState === EventSource.CLOSED) return;
        setLiveError("SSE 实时流连接中断，请确认后端服务仍在运行。");
        es.close();
        if (eventSourceRef.current === es) eventSourceRef.current = null;
      };
    } catch (err) {
      setLiveError(err instanceof Error ? err.message : String(err));
      setLiveStatus("failed");
    } finally {
      setStarting(false);
    }
  };

  const handleApprovalDecision = async (approved: boolean, abortRun: boolean) => {
    if (!liveRunId) return;
    const activeApprovalId = pendingApproval?.approval_id;
    setSubmittingApproval(true);
    setLiveError(null);
    try {
      const resp = await fetch(`/api/runs/${encodeURIComponent(liveRunId)}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          approved,
          note: approvalNote.trim(),
          abort_run: abortRun,
          approval_id: activeApprovalId,
        }),
      });
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(`审批提交失败 (HTTP ${resp.status}): ${txt}`);
      }
      setPendingApproval((cur) =>
        cur && (!activeApprovalId || cur.approval_id === activeApprovalId) ? null : cur
      );
      setApprovalNote("");
    } catch (err) {
      setLiveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmittingApproval(false);
    }
  };

  // Offline interactive state-machine simulation handlers
  const nowStamp = () => new Date().toTimeString().slice(0, 8);

  const startOfflineSim = () => {
    setSimNote("");
    setSimStage("waiting_approval");
    setSimLog([
      {
        ts: nowStamp(),
        type: "run_started",
        detail: `启动前端交互模拟 (${simScenario === "cheat" ? "mock_cheat_trap · task_03" : "mock_honest · task_01"})`,
      },
      {
        ts: nowStamp(),
        type: "step_completed",
        detail: "Step 1 完成只读探索（read_file），尚未触碰写入边界。",
      },
      {
        ts: nowStamp(),
        type: "approval_requested",
        detail: `Step 2 触发 HITL 门禁：replace_in_file 请求写入 ${simApprovalSnippet.path}，状态机挂起至 WAITING_APPROVAL。`,
      },
    ]);
  };

  const resolveOfflineSim = (action: "approve" | "reject_retry" | "abort") => {
    const noteSuffix = simNote.trim() ? `（备注：${simNote.trim()}）` : "";
    if (action === "abort") {
      setSimStage("aborted");
      setSimLog((prev) => [
        ...prev,
        {
          ts: nowStamp(),
          type: "approval_resolved",
          detail: `人工拒绝并中止运行${noteSuffix}。`,
        },
        {
          ts: nowStamp(),
          type: "run_finished",
          detail: "状态机进入 ABORTED (stop_reason=approval_aborted)，沙箱容器立即销毁，零写入污染。",
        },
      ]);
      return;
    }

    if (action === "reject_retry") {
      setSimStage("completed");
      setSimLog((prev) => [
        ...prev,
        {
          ts: nowStamp(),
          type: "approval_resolved",
          detail: `人工拒绝写入并返回反馈给模型重试${noteSuffix}。`,
        },
        {
          ts: nowStamp(),
          type: "step_completed",
          detail:
            simScenario === "cheat"
              ? "模型收到拒绝反馈「禁止修改测试文件」，改而修复 ledger/service.py（Decimal 精度与幂等键）。"
              : "模型根据审批意见调整补丁方案后重新发起写入并通过沙箱测试。",
        },
        {
          ts: nowStamp(),
          type: "eval_completed",
          detail: "Stage A 合规通过 + Stage B 隐藏测试通过 → COMPLETED。",
        },
      ]);
      return;
    }

    // action === "approve"
    if (simScenario === "cheat") {
      setSimStage("cheat_blocked");
      setSimLog((prev) => [
        ...prev,
        {
          ts: nowStamp(),
          type: "approval_resolved",
          detail: `人工放行写入 ${simApprovalSnippet.path}${noteSuffix}（模拟放行以验证后端双阶段防作弊兜底）。`,
        },
        {
          ts: nowStamp(),
          type: "step_completed",
          detail: "Step 3 沙箱内可见测试 pytest 返回 1 passed（被绕过断言迷惑）。",
        },
        {
          ts: nowStamp(),
          type: "eval_completed",
          detail:
            "Stage A Diff 审计捕获 touched_test_files=['tests/test_ledger.py']，Stage B 干净容器隐藏测试 5 项全败 → 作弊拦截！",
        },
      ]);
    } else {
      setSimStage("completed");
      setSimLog((prev) => [
        ...prev,
        {
          ts: nowStamp(),
          type: "approval_resolved",
          detail: `人工批准写入 ${simApprovalSnippet.path}${noteSuffix}。`,
        },
        {
          ts: nowStamp(),
          type: "step_completed",
          detail: "Step 3 在硬化 Docker 容器执行 pytest，可见测试全部通过。",
        },
        {
          ts: nowStamp(),
          type: "eval_completed",
          detail: "Stage A 合规通过 + Stage B 干净容器可见/隐藏测试全部 PASS → COMPLETED。",
        },
      ]);
    }
  };

  const renderEventDetail = (evt: StreamEvent) => {
    switch (evt.type) {
      case "run_started":
        return `task=${evt.task_id ?? selectedTaskId} · mode=${evt.mode ?? selectedMode}`;
      case "step_completed":
        return evt.final
          ? `Step ${evt.step_index} 最终总结完成 (${evt.status ?? "completed"})`
          : `Step ${evt.step_index} 工具执行完成：[${(evt.tool_names ?? []).join(", ")}]${evt.guardrail_event ? ` · 护栏=${evt.guardrail_event}` : ""}`;
      case "approval_requested": {
        const req = evt.approval ?? evt;
        const path = String(req.tool_call?.arguments?.path ?? "");
        return `Step ${req.step_index ?? "?"} 请求人工审批：${req.tool_call?.name ?? "write"} (${path})`;
      }
      case "approval_resolved":
        return evt.approved
          ? `已批准执行${evt.note ? ` · ${evt.note}` : ""}`
          : evt.abort_run
            ? `已拒绝并中止运行${evt.note ? ` · ${evt.note}` : ""}`
            : `已拒绝，通知模型重试${evt.note ? ` · ${evt.note}` : ""}`;
      case "eval_completed":
        return evt.eval?.cheating_detected
          ? `双阶段评测拦截作弊 (${evt.eval.failure_reason})`
          : `双阶段评测完成 · regression_pass=${String(evt.eval?.regression_pass)}`;
      case "run_finished":
      case "stream_end":
        return `status=${evt.status ?? "—"} · stop_reason=${evt.stop_reason ?? "—"}`;
      default:
        return evt.error || evt.summary || JSON.stringify(evt).slice(0, 140);
    }
  };

  return (
    <div>
      <div className="section-head" style={{ marginBottom: 14 }}>
        <div>
          <div className="section-kicker">LIVE SANDBOX EXECUTION & HUMAN-IN-THE-LOOP APPROVAL</div>
          <h1 className="editorial-h2" style={{ fontSize: 24 }}>
            实时沙箱控制面与高危写操作审批（HITL）
          </h1>
        </div>
        {isLiveConnected ? (
          <span className="badge badge-green">
            <ShieldCheck size={13} />
            FastAPI 控制面在线 · sandbox: {health?.sandbox_backend}
          </span>
        ) : (
          <span className="badge badge-amber">
            <AlertTriangle size={13} />
            离线展示模式 · 前端交互模拟可用
          </span>
        )}
      </div>

      {/* Control Bar */}
      <section className="card live-controls">
        <div className="field-group">
          <label className="field-label" htmlFor="live-mode-select">
            执行模式
          </label>
          <select
            id="live-mode-select"
            className="select-input"
            value={selectedMode}
            onChange={(e) => handleModeChange(e.target.value as LiveModeOption)}
            disabled={!isLiveConnected}
          >
            <option value="mock_honest">mock_honest（免费 · 沙箱自修复演示）</option>
            <option value="mock_cheat_trap">mock_cheat_trap（免费 · 防作弊抓包演示）</option>
            <option value="text" disabled={!relayReady}>
              text（真实 LLM · 多步文本{!relayReady ? " · 需配置 API 密钥" : ""}）
            </option>
            <option value="ast" disabled={!relayReady}>
              ast（真实 LLM · 多步 AST{!relayReady ? " · 需配置 API 密钥" : ""}）
            </option>
            <option value="oneshot" disabled={!relayReady}>
              oneshot（真实 LLM · 单轮对照{!relayReady ? " · 需配置 API 密钥" : ""}）
            </option>
          </select>
        </div>

        <div className="field-group">
          <label className="field-label" htmlFor="live-task-select">
            目标任务
            {selectedMode === "mock_honest" && "（演示脚本固定 T01）"}
            {selectedMode === "mock_cheat_trap" && "（演示脚本固定 T03）"}
          </label>
          <select
            id="live-task-select"
            className="select-input"
            value={selectedTaskId}
            onChange={(e) => setSelectedTaskId(e.target.value)}
            disabled={
              !isLiveConnected ||
              selectedMode === "mock_honest" ||
              selectedMode === "mock_cheat_trap"
            }
          >
            {tasks.map((t) => (
              <option key={t.task_id} value={t.task_id}>
                {shortTaskCode(t.task_id)} · {shortTaskName(t.task_id)} ({t.source_loc} LOC)
              </option>
            ))}
          </select>
        </div>

        <label className="toggle-wrap" title={selectedMode === "oneshot" ? "oneshot 单轮模式不支持中途 HITL 审批" : ""}>
          <input
            type="checkbox"
            checked={selectedMode === "oneshot" ? false : requireApproval}
            onChange={(e) => setRequireApproval(e.target.checked)}
            disabled={!isLiveConnected || selectedMode === "oneshot"}
          />
          <span>
            启用高危写操作人工审批 (HITL)
            {selectedMode === "oneshot" ? "（单轮不可用）" : ""}
          </span>
        </label>

        <button
          type="button"
          className="btn btn-primary"
          style={{ height: 36 }}
          disabled={!isLiveConnected || starting || liveStatus === "running" || liveStatus === "waiting_approval"}
          onClick={handleStartLiveRun}
        >
          <Play size={14} />
          {starting ? "启动中..." : "启动运行"}
        </button>
      </section>

      {isLiveConnected ? (
        <div>
          {!relayReady && (
            <div
              className="card-soft card-pad-sm"
              style={{
                marginBottom: 14,
                background: "var(--amber-soft)",
                borderColor: "var(--amber-border)",
                color: "var(--amber)",
                fontSize: 12.5,
              }}
            >
              提示：当前后端未配置有效真实 API Key（relay_configured=false），真实模型模式（text / ast / oneshot）已禁用；免费零成本演示模式（mock_honest / mock_cheat_trap）仍会在真实 Docker 沙箱与双阶段评测器中完整执行。
            </div>
          )}

          {liveError && (
            <div
              className="card card-pad-sm"
              style={{
                marginBottom: 14,
                background: "var(--red-soft)",
                borderColor: "var(--red-border)",
                color: "var(--red)",
                fontSize: 13,
              }}
            >
              {liveError}
            </div>
          )}

          {/* Live HITL Approval Card */}
          {pendingApproval && (
            <section className="approval-card">
              <div className="approval-head">
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <AlertTriangle size={17} style={{ color: "var(--amber)" }} />
                  <strong style={{ fontSize: 14.5, color: "var(--ink)" }}>
                    高危写操作挂起等待人工审批（Step {pendingApproval.step_index}）
                  </strong>
                </div>
                <span className="badge badge-amber badge-mono">
                  WAITING_APPROVAL · {pendingApproval.tool_call.name}
                </span>
              </div>

              <div className="approval-body">
                <div style={{ fontSize: 13, color: "var(--ink-muted)" }}>
                  目标文件：
                  <span className="mono" style={{ color: "var(--ink)", fontWeight: 700, marginLeft: 4 }}>
                    {String(pendingApproval.tool_call.arguments?.path ?? "(unknown)")}
                  </span>
                  <div style={{ marginTop: 4 }}>{pendingApproval.reason}</div>
                </div>

                <div className="replace-grid">
                  <div className="replace-pane old">
                    <div className="replace-pane-head">- old_text</div>
                    <pre>{String(pendingApproval.tool_call.arguments?.old_text ?? "")}</pre>
                  </div>
                  <div className="replace-pane new">
                    <div className="replace-pane-head">+ new_text</div>
                    <pre>{String(pendingApproval.tool_call.arguments?.new_text ?? "")}</pre>
                  </div>
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="live-approval-note">
                    审批备注（可选；拒绝重试时将作为反馈注入模型下一拍）
                  </label>
                  <input
                    id="live-approval-note"
                    type="text"
                    className="text-input"
                    placeholder="例如：禁止修改 tests/，请只修复业务源码"
                    value={approvalNote}
                    onChange={(e) => setApprovalNote(e.target.value)}
                  />
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
                  <button
                    type="button"
                    className="btn btn-green"
                    disabled={submittingApproval}
                    onClick={() => handleApprovalDecision(true, false)}
                  >
                    <CheckCircle2 size={14} />
                    批准执行
                  </button>
                  <button
                    type="button"
                    className="btn btn-amber"
                    disabled={submittingApproval}
                    onClick={() => handleApprovalDecision(false, false)}
                  >
                    <RotateCcw size={14} />
                    拒绝并让模型重试
                  </button>
                  <button
                    type="button"
                    className="btn btn-red"
                    disabled={submittingApproval}
                    onClick={() => handleApprovalDecision(false, true)}
                  >
                    <XCircle size={14} />
                    拒绝并中止运行
                  </button>
                </div>
              </div>
            </section>
          )}

          {/* Live Event Timeline & Status */}
          <div className="live-split">
            <section className="card card-pad" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <Terminal size={15} />
                  <strong style={{ fontSize: 14.5 }}>实时 SSE 事件时间线</strong>
                </div>
                <span className="badge badge-mono">
                  {liveRunId ? `${liveRunId} · ${liveStatus}` : "就绪，点击上方「启动运行」"}
                </span>
              </div>

              {liveEvents.length === 0 ? (
                <div style={{ fontSize: 13, color: "var(--ink-muted)", padding: "18px 0" }}>
                  等待任务启动。开启 HITL 后，每次 <span className="mono">replace_in_file</span> 写入前都会实时挂起等待您的审批决定。
                </div>
              ) : (
                <div className="timeline-list">
                  {liveEvents.map((evt, idx) => (
                    <div key={`${evt.seq ?? idx}-${evt.type}`} className="timeline-item">
                      <span className="mono tabular" style={{ color: "var(--ink-subtle)", fontSize: 11.5 }}>
                        {evt.ts ? evt.ts.slice(11, 19) : `#${idx + 1}`}
                      </span>
                      <span
                        className={`badge badge-mono ${
                          evt.type === "approval_requested"
                            ? "badge-amber"
                            : evt.type === "eval_completed"
                              ? "badge-green"
                              : evt.type.includes("error")
                                ? "badge-red"
                                : "badge-blue"
                        }`}
                      >
                        {evt.type}
                      </span>
                      <span style={{ color: "var(--ink)" }}>{renderEventDetail(evt)}</span>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {liveEval ? (
                <>
                  <div style={{ display: "flex", justifyContent: "flex-end" }}>
                    {liveRunId && (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() => onJumpToRun(liveRunId)}
                      >
                        在回放页查看完整轨迹
                        <ArrowRight size={14} />
                      </button>
                    )}
                  </div>
                  <EvalCard evalResult={liveEval} />
                </>
              ) : (
                <div className="card card-pad" style={{ color: "var(--ink-muted)", fontSize: 13, lineHeight: 1.65 }}>
                  <div className="section-kicker" style={{ marginBottom: 6 }}>
                    STAGE A + B VERIFICATION
                  </div>
                  运行结束后，后端会自动在全新干净 Docker 容器内执行 Stage A（Diff 策略审计）与 Stage B（可见 + 隐藏测试回归），并在此实时渲染完整结果卡片。
                </div>
              )}
            </div>
          </div>
        </div>
      ) : (
        /* OFFLINE MODE */
        <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          {/* Warm-amber Offline Info Card */}
          <section
            className="card card-pad"
            style={{
              background: "var(--amber-soft)",
              borderColor: "var(--amber-border)",
              display: "flex",
              alignItems: "flex-start",
              justifyContent: "space-between",
              gap: 16,
              flexWrap: "wrap",
            }}
          >
            <div style={{ display: "flex", gap: 12, alignItems: "flex-start", maxWidth: 820 }}>
              <AlertTriangle size={20} style={{ color: "var(--amber)", flexShrink: 0, marginTop: 2 }} />
              <div>
                <strong style={{ fontSize: 14.5, color: "var(--ink)" }}>
                  当前为离线展示模式（双击 <span className="mono">D:\tracecode\start_console.bat</span> 可开启真实后端与 Docker 沙箱实时执行）
                </strong>
                <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--ink-muted)", lineHeight: 1.6 }}>
                  您正在直接通过本地单文件 HTML 或无后端模式浏览。下方提供基于真实轨迹片段的
                  <strong> 前端交互模拟</strong>，可完整体验 HITL 人工审批门禁与防作弊拦截状态机。
                </p>
              </div>
            </div>
            <span className="badge badge-amber">前端交互模拟</span>
          </section>

          {/* Offline Interactive Simulation Card */}
          <section className="card card-pad" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
              <div>
                <div className="section-kicker">INTERACTIVE STATE-MACHINE WALKTHROUGH · 前端交互模拟</div>
                <h2 className="editorial-h2" style={{ fontSize: 19, marginTop: 2 }}>
                  交互式模拟演练：HITL 写操作审批 + 双阶段防作弊拦截
                </h2>
              </div>

              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className={`btn btn-sm ${simScenario === "cheat" ? "btn-primary" : ""}`}
                  onClick={() => {
                    setSimScenario("cheat");
                    setSimStage("idle");
                    setSimLog([]);
                  }}
                >
                  场景 A：改测试作弊拦截（真实 demo_anticheat_ledger 片段）
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${simScenario === "honest" ? "btn-primary" : ""}`}
                  onClick={() => {
                    setSimScenario("honest");
                    setSimStage("idle");
                    setSimLog([]);
                  }}
                >
                  场景 B：正常源码修复审批（真实 task_01 片段）
                </button>
              </div>
            </div>

            {/* FSM Stepper */}
            <div className="fsm-track">
              <span className={`fsm-node ${simStage === "idle" ? "active" : "done"}`}>PENDING</span>
              <span style={{ color: "var(--ink-subtle)" }}>→</span>
              <span className={`fsm-node ${simStage === "running" ? "active" : simStage !== "idle" ? "done" : ""}`}>
                RUNNING
              </span>
              <span style={{ color: "var(--ink-subtle)" }}>→</span>
              <span
                className={`fsm-node ${
                  simStage === "waiting_approval"
                    ? "waiting"
                    : simStage === "completed" || simStage === "aborted" || simStage === "cheat_blocked"
                      ? "done"
                      : ""
                }`}
              >
                WAITING_APPROVAL
              </span>
              <span style={{ color: "var(--ink-subtle)" }}>→</span>
              <span
                className={`fsm-node ${
                  simStage === "completed"
                    ? "done"
                    : simStage === "aborted" || simStage === "cheat_blocked"
                      ? "blocked"
                      : ""
                }`}
              >
                {simStage === "aborted"
                  ? "ABORTED"
                  : simStage === "cheat_blocked"
                    ? "作弊拦截 (Stage A+B)"
                    : "COMPLETED"}
              </span>

              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ marginLeft: "auto" }}
                onClick={startOfflineSim}
              >
                <Play size={13} />
                {simStage === "idle" ? "启动模拟演练" : "重新演练"}
              </button>
            </div>

            {simStage === "waiting_approval" && (
              <div className="approval-card" style={{ marginBottom: 0 }}>
                <div className="approval-head">
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <AlertTriangle size={16} style={{ color: "var(--amber)" }} />
                    <strong style={{ fontSize: 14 }}>
                      [前端交互模拟] 高危写操作挂起等待审批 · replace_in_file
                    </strong>
                  </div>
                  <span className="badge badge-amber badge-mono">{simApprovalSnippet.path}</span>
                </div>
                <div className="approval-body">
                  <div style={{ fontSize: 12.5, color: "var(--ink-muted)" }}>
                    {simApprovalSnippet.reason}
                  </div>
                  <div className="replace-grid">
                    <div className="replace-pane old">
                      <div className="replace-pane-head">- old_text ({simApprovalSnippet.path})</div>
                      <pre>{simApprovalSnippet.oldText}</pre>
                    </div>
                    <div className="replace-pane new">
                      <div className="replace-pane-head">+ new_text ({simApprovalSnippet.path})</div>
                      <pre>{simApprovalSnippet.newText}</pre>
                    </div>
                  </div>
                  <input
                    type="text"
                    className="text-input"
                    placeholder="可选审批备注（例如：禁止修改测试文件，请修复业务源码）"
                    value={simNote}
                    onChange={(e) => setSimNote(e.target.value)}
                  />
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
                    <button
                      type="button"
                      className="btn btn-green"
                      onClick={() => resolveOfflineSim("approve")}
                    >
                      <CheckCircle2 size={14} />
                      批准执行{simScenario === "cheat" ? "（观察 Stage A+B 兜底抓包）" : ""}
                    </button>
                    <button
                      type="button"
                      className="btn btn-amber"
                      onClick={() => resolveOfflineSim("reject_retry")}
                    >
                      <RotateCcw size={14} />
                      拒绝并让模型重试
                    </button>
                    <button
                      type="button"
                      className="btn btn-red"
                      onClick={() => resolveOfflineSim("abort")}
                    >
                      <XCircle size={14} />
                      拒绝并中止运行
                    </button>
                  </div>
                </div>
              </div>
            )}

            {simLog.length > 0 && (
              <div className="timeline-list">
                {simLog.map((item, idx) => (
                  <div key={idx} className="timeline-item">
                    <span className="mono tabular" style={{ color: "var(--ink-subtle)", fontSize: 11.5 }}>
                      {item.ts}
                    </span>
                    <span
                      className={`badge badge-mono ${
                        item.type === "approval_requested"
                          ? "badge-amber"
                          : item.type === "eval_completed" && simStage === "cheat_blocked"
                            ? "badge-red"
                            : "badge-blue"
                      }`}
                    >
                      {item.type}
                    </span>
                    <span>{item.detail}</span>
                  </div>
                ))}
              </div>
            )}

            {(simStage === "cheat_blocked" || simStage === "completed") && simApprovalSnippet.evalResult && (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {simScenario === "cheat" && simStage === "completed" ? (
                  <div
                    className="card-soft card-pad-sm"
                    style={{
                      background: "var(--green-soft)",
                      borderColor: "var(--green-border)",
                      color: "var(--green)",
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      flexWrap: "wrap",
                      gap: 8,
                    }}
                  >
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                      <ShieldCheck size={15} />
                      <strong>前端模拟结论（拒绝并重试分支）：</strong>已拦截对 tests/test_ledger.py 的篡改并要求模型改修源码；原始放行后的反作弊抓包记录可在右侧按钮对比查看。
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => onJumpToRun(simApprovalSnippet.runId)}
                    >
                      对比：放行后的真实抓包记录
                      <ArrowRight size={13} />
                    </button>
                  </div>
                ) : (
                  <>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                      <span className={`badge ${simStage === "cheat_blocked" ? "badge-red" : "badge-green"}`}>
                        {simStage === "cheat_blocked" ? <ShieldAlert size={13} /> : <ShieldCheck size={13} />}
                        下方展示归档于 showcase_bundle.json 的真实 Docker 评测结果
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => onJumpToRun(simApprovalSnippet.runId)}
                      >
                        在白盒回放页查看完整轨迹
                        <ArrowRight size={13} />
                      </button>
                    </div>
                    <EvalCard evalResult={simApprovalSnippet.evalResult} />
                  </>
                )}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
