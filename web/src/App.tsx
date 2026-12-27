import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  Compass,
  LayoutPanelLeft,
  PlaySquare,
} from "lucide-react";
import { DEFAULT_REPLAY_RUN_ID, showcaseBundle } from "./data/bundle";
import type {
  ApprovalRequest,
  BundleRun,
  EvalResult,
  HealthResponse,
  PermissionMode,
  RunDetailResponse,
  RunStatus,
  StartRunResponse,
  StreamEvent,
  TabKey,
} from "./types";
import { apiUrl, isTauriRuntime } from "./utils/api";
import { createClientRequestId } from "./utils/format";
import { WorkbenchTab } from "./views/WorkbenchTab";
import { OverviewTab } from "./views/OverviewTab";
import { ReplayTab } from "./views/ReplayTab";
import { AblationTab } from "./views/AblationTab";
import { LiveTab } from "./views/LiveTab";

export interface LiveBenchmarkStartParams {
  taskId: string;
  mode: string;
  requireApproval: boolean;
  permissionMode?: PermissionMode;
}

export interface LiveWorkspaceStartParams {
  projectId: string;
  prompt: string;
  testCmd?: string;
  mode: string;
  permissionMode: PermissionMode;
  requireApproval: boolean;
  followUpFromRunId?: string | null;
  sessionId?: string | null;
}

export interface LiveController {
  liveRunId: string | null;
  liveStatus: RunStatus | "idle";
  liveEvents: StreamEvent[];
  liveStreamingText: string;
  pendingApproval: ApprovalRequest | null;
  liveEval: EvalResult | null;
  liveError: string | null;
  starting: boolean;
  submittingApproval: boolean;
  approvalNote: string;
  setApprovalNote: (note: string) => void;
  startBenchmarkRun: (params: LiveBenchmarkStartParams) => Promise<string | null>;
  startWorkspaceRun: (params: LiveWorkspaceStartParams) => Promise<string | null>;
  stopLiveRun: (runId?: string) => Promise<void>;
  resumeLiveRun: (runId: string, extraSteps?: number) => Promise<string | null>;
  submitApproval: (approved: boolean, abortRun: boolean, runIdOverride?: string) => Promise<void>;
  clearLiveError: () => void;
}

const NAV_ITEMS: { key: TabKey; label: string; icon: typeof Compass }[] = [
  { key: "workbench", label: "工作台", icon: LayoutPanelLeft },
  { key: "overview", label: "总览与架构", icon: Compass },
  { key: "replay", label: "白盒轨迹回放", icon: PlaySquare },
  { key: "ablation", label: "消融实验大盘", icon: BarChart3 },
  { key: "live", label: "实时沙箱与审批", icon: Activity },
];

export function App() {
  const [activeTab, setActiveTab] = useState<TabKey>("workbench");
  const [runs, setRuns] = useState<BundleRun[]>(showcaseBundle.runs);
  const [selectedRunId, setSelectedRunId] = useState<string>(DEFAULT_REPLAY_RUN_ID);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [isLiveConnected, setIsLiveConnected] = useState<boolean>(false);

  // Lifted live SSE state (Audit #3 M7 fix: survives tab switches!)
  const [liveRunId, setLiveRunId] = useState<string | null>(null);
  const [liveStatus, setLiveStatus] = useState<RunStatus | "idle">("idle");
  const [liveEvents, setLiveEvents] = useState<StreamEvent[]>([]);
  const [liveStreamingText, setLiveStreamingText] = useState<string>("");
  const [pendingApproval, setPendingApproval] = useState<ApprovalRequest | null>(null);
  const [approvalNote, setApprovalNote] = useState<string>("");
  const [submittingApproval, setSubmittingApproval] = useState<boolean>(false);
  const [liveEval, setLiveEval] = useState<EvalResult | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [starting, setStarting] = useState<boolean>(false);
  const eventSourceRef = useRef<EventSource | null>(null);

  useEffect(() => {
    // Skip /api/health immediately when opened via file:// outside Tauri to keep console 100% clean
    const inTauri = isTauriRuntime();
    if (!inTauri && typeof window !== "undefined" && window.location.protocol === "file:") {
      setIsLiveConnected(false);
      setHealth(null);
      return;
    }

    let cancelled = false;
    let activeController: AbortController | null = null;
    const maxAttempts = inTauri ? 8 : 1;

    const probe = async () => {
      for (let attempt = 1; attempt <= maxAttempts && !cancelled; attempt++) {
        activeController = new AbortController();
        const timer = window.setTimeout(() => activeController?.abort(), 2500);
        try {
          const res = await fetch(apiUrl("/api/health"), { signal: activeController.signal });
          if (res.ok) {
            const data: HealthResponse | null = await res.json();
            if (data && data.status === "ok") {
              if (!cancelled) {
                setHealth(data);
                setIsLiveConnected(true);
              }
              return;
            }
          }
        } catch {
          // Retry while Tauri sidecar cold-starts
        } finally {
          window.clearTimeout(timer);
        }
        if (attempt < maxAttempts && !cancelled) {
          await new Promise((r) => window.setTimeout(r, 1000));
        }
      }
      if (!cancelled) setIsLiveConnected(false);
    };

    void probe();

    return () => {
      cancelled = true;
      activeController?.abort();
    };
  }, []);

  // Close SSE only when entire App unmounts
  useEffect(() => {
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close();
        eventSourceRef.current = null;
      }
    };
  }, []);

  const closeStream = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
  };

  const handleLiveRunCompleted = (newRun: BundleRun) => {
    setRuns((prev) => {
      const exists = prev.some((r) => r.trace.run_id === newRun.trace.run_id);
      if (exists) {
        return prev.map((r) => (r.trace.run_id === newRun.trace.run_id ? newRun : r));
      }
      return [newRun, ...prev];
    });
  };

  const fetchFullRunIntoState = async (runId: string) => {
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(runId)}`));
      if (!resp.ok) return;
      const data = (await resp.json()) as RunDetailResponse;
      if (data.trace) {
        handleLiveRunCompleted({ trace: data.trace, eval: data.eval, is_demo: false });
      }
    } catch {
      // Ignore transient network hiccup after completion
    }
  };

  const attachEventStream = (runId: string) => {
    closeStream();
    const es = new EventSource(apiUrl(`/api/runs/${encodeURIComponent(runId)}/stream`));
    eventSourceRef.current = es;

    es.onmessage = (msg) => {
      try {
        const evt = JSON.parse(msg.data) as StreamEvent;
        if (evt.type === "heartbeat") return;

        if (evt.type === "text_delta") {
          if (typeof evt.delta === "string" && evt.delta.length > 0) {
            setLiveStreamingText((prev) => prev + evt.delta);
          }
          return;
        }

        if (evt.type === "step_completed") {
          setLiveStreamingText("");
        }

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
            run_id: evt.run_id ?? runId,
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
          void fetchFullRunIntoState(runId);
        } else if (evt.type === "stream_end") {
          if (evt.status) setLiveStatus(evt.status);
          setPendingApproval(null);
          setLiveStreamingText("");
          es.close();
          if (eventSourceRef.current === es) eventSourceRef.current = null;
          void fetchFullRunIntoState(runId);
        } else if (evt.type === "replay_full") {
          if (evt.trace) {
            handleLiveRunCompleted({ trace: evt.trace, eval: evt.eval ?? null, is_demo: false });
          }
          if (evt.eval) setLiveEval(evt.eval);
        } else if (evt.type === "run_error" || evt.type === "eval_error") {
          setLiveError(evt.error ?? "后端执行出错");
        }
      } catch {
        // ignore malformed SSE chunk
      }
    };

    es.onerror = () => {
      if (es.readyState === EventSource.CLOSED) {
        setLiveError("SSE 实时流连接已关闭，请确认后端服务仍在运行。");
        if (eventSourceRef.current === es) eventSourceRef.current = null;
        return;
      }
      setLiveError("SSE 连接波动，正在自动重连...");
    };
  };

  const startBenchmarkRun = async (params: LiveBenchmarkStartParams): Promise<string | null> => {
    closeStream();
    setStarting(true);
    setLiveError(null);
    setLiveEvents([]);
    setLiveStreamingText("");
    setPendingApproval(null);
    setLiveEval(null);
    setApprovalNote("");

    try {
      const resp = await fetch(apiUrl("/api/runs"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: params.taskId,
          mode: params.mode,
          require_approval: params.mode === "oneshot" ? false : params.requireApproval,
          permission_mode: params.permissionMode ?? "default",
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
      attachEventStream(started.run_id);
      return started.run_id;
    } catch (err) {
      setLiveError(err instanceof Error ? err.message : String(err));
      setLiveStatus("failed");
      return null;
    } finally {
      setStarting(false);
    }
  };

  const startWorkspaceRun = async (params: LiveWorkspaceStartParams): Promise<string | null> => {
    closeStream();
    setStarting(true);
    setLiveError(null);
    setLiveEvents([]);
    setLiveStreamingText("");
    setPendingApproval(null);
    setLiveEval(null);
    setApprovalNote("");

    try {
      const resp = await fetch(apiUrl("/api/workspace/runs"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: params.projectId,
          prompt: params.prompt,
          test_cmd: params.testCmd || undefined,
          mode: params.mode,
          permission_mode: params.permissionMode,
          require_approval: params.requireApproval,
          follow_up_from_run_id: params.followUpFromRunId || undefined,
          session_id: params.sessionId || undefined,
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
      attachEventStream(started.run_id);
      return started.run_id;
    } catch (err) {
      setLiveError(err instanceof Error ? err.message : String(err));
      setLiveStatus("failed");
      return null;
    } finally {
      setStarting(false);
    }
  };

  const stopLiveRun = async (runId?: string) => {
    const targetId = runId ?? liveRunId;
    if (!targetId) return;
    setLiveError(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(targetId)}/stop`), {
        method: "POST",
      });
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(`停止失败 (HTTP ${resp.status}): ${txt}`);
      }
    } catch (err) {
      setLiveError(err instanceof Error ? err.message : String(err));
    }
  };

  const resumeLiveRun = async (runId: string, extraSteps = 6): Promise<string | null> => {
    closeStream();
    setStarting(true);
    setLiveError(null);
    setLiveEvents([]);
    setLiveStreamingText("");
    setPendingApproval(null);
    setLiveEval(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(runId)}/resume`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ extra_steps: extraSteps }),
      });
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(`恢复失败 (HTTP ${resp.status}): ${txt}`);
      }
      const data = (await resp.json()) as { run_id: string };
      setLiveRunId(data.run_id);
      setLiveStatus("running");
      attachEventStream(data.run_id);
      return data.run_id;
    } catch (err) {
      setLiveError(err instanceof Error ? err.message : String(err));
      return null;
    } finally {
      setStarting(false);
    }
  };

  const submitApproval = async (
    approved: boolean,
    abortRun: boolean,
    runIdOverride?: string
  ) => {
    const targetRunId = runIdOverride ?? liveRunId;
    if (!targetRunId) return;
    const activeApprovalId = pendingApproval?.approval_id;
    setSubmittingApproval(true);
    setLiveError(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(targetRunId)}/approve`), {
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

  const liveController: LiveController = useMemo(
    () => ({
      liveRunId,
      liveStatus,
      liveEvents,
      liveStreamingText,
      pendingApproval,
      liveEval,
      liveError,
      starting,
      submittingApproval,
      approvalNote,
      setApprovalNote,
      startBenchmarkRun,
      startWorkspaceRun,
      stopLiveRun,
      resumeLiveRun,
      submitApproval,
      clearLiveError: () => setLiveError(null),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      liveRunId,
      liveStatus,
      liveEvents,
      liveStreamingText,
      pendingApproval,
      liveEval,
      liveError,
      starting,
      submittingApproval,
      approvalNote,
    ]
  );

  const handleJumpToRun = (runId: string) => {
    setSelectedRunId(runId);
    setActiveTab("replay");
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const storageChipLabel = useMemo(() => {
    const raw = (health?.storage_backend || "sqlite").toLowerCase();
    return raw.includes("mysql") ? "MySQL" : "SQLite";
  }, [health?.storage_backend]);

  const busChipLabel = useMemo(() => {
    const raw = (health?.event_bus || "memory").toLowerCase();
    return raw.includes("redis") ? "Redis" : "Memory";
  }, [health?.event_bus]);

  const mcpCount = health?.mcp_status?.connected_count ?? 0;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner" style={{ maxWidth: activeTab === "workbench" ? 1600 : 1440 }}>
          <div className="brand" onClick={() => setActiveTab("workbench")}>
            <span className="brand-mark">TC</span>
            <span className="brand-title">TraceCode</span>
            <span className="brand-sub">v2.0 Studio Console</span>
          </div>

          <nav className="nav-tabs" aria-label="主导航">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const showAlert =
                Boolean(pendingApproval) && (item.key === "workbench" || item.key === "live");
              return (
                <button
                  key={item.key}
                  type="button"
                  className={`nav-tab ${activeTab === item.key ? "active" : ""}`}
                  onClick={() => setActiveTab(item.key)}
                >
                  <Icon size={14} />
                  <span>{item.label}</span>
                  {showAlert && <span className="nav-dot-alert" title="有待审批的高危写操作" />}
                </button>
              );
            })}
          </nav>

          <div className="topbar-right">
            <a
              href="/"
              className="conn-pill"
              style={{ textDecoration: "none", fontWeight: 600, color: "#D97757" }}
              title="打开 TraceCode v3 Claude 风格工作台"
            >
              Claude 工作台 ↗
            </a>
            <div className={`conn-pill ${isLiveConnected ? "live" : ""}`}>
              <span className="conn-dot" />
              {isLiveConnected ? (
                <>
                  <span>实时已连接</span>
                  <span className="infra-chip">{storageChipLabel}</span>
                  <span className="infra-chip">{busChipLabel}</span>
                  <span className="infra-chip tabular">MCP {mcpCount}</span>
                </>
              ) : (
                <span className="tabular">
                  离线展示 · {showcaseBundle.summary.runs_count} 实验
                </span>
              )}
            </div>
          </div>
        </div>
      </header>

      <main
        className={`page-container ${
          activeTab === "replay"
            ? "replay-mode"
            : activeTab === "workbench"
              ? "workbench-mode"
              : ""
        }`}
      >
        {activeTab === "workbench" && (
          <WorkbenchTab
            isLiveConnected={isLiveConnected}
            health={health}
            runs={runs}
            openHarmonyMeta={showcaseBundle.openharmony_demo_meta ?? null}
            live={liveController}
            onRunLoaded={handleLiveRunCompleted}
            onJumpToRun={handleJumpToRun}
          />
        )}

        {activeTab === "overview" && (
          <OverviewTab
            summary={showcaseBundle.summary}
            auditHighlights={showcaseBundle.audit_highlights}
            backendStress={showcaseBundle.backend_stress ?? null}
            v2Eval={showcaseBundle.v2_eval ?? null}
            onNavigateTab={setActiveTab}
            onJumpToRun={handleJumpToRun}
          />
        )}

        {activeTab === "replay" && (
          <ReplayTab
            runs={runs}
            tasks={showcaseBundle.tasks}
            selectedRunId={selectedRunId}
            onSelectRun={setSelectedRunId}
          />
        )}

        {activeTab === "ablation" && (
          <AblationTab
            summary={showcaseBundle.summary}
            v2Eval={showcaseBundle.v2_eval ?? null}
            v3Eval={showcaseBundle.v3_eval ?? null}
            v3SubagentAccounting={showcaseBundle.v3_subagent_accounting ?? null}
            routerGate={showcaseBundle.router_v30_to_v31_gate ?? null}
            boltonsEvidence={showcaseBundle.boltons_513_evidence ?? null}
            upstreamSuite={showcaseBundle.upstream_suite_evidence ?? null}
            v31VsV32={showcaseBundle.v31_vs_v32_comparison ?? null}
            tasks={showcaseBundle.tasks}
            runs={runs}
            onJumpToRun={handleJumpToRun}
          />
        )}

        {activeTab === "live" && (
          <LiveTab
            isLiveConnected={isLiveConnected}
            health={health}
            tasks={showcaseBundle.tasks}
            runs={runs}
            live={liveController}
            onJumpToRun={handleJumpToRun}
          />
        )}
      </main>
    </div>
  );
}
