import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Archive,
  ArrowRight,
  CheckCircle2,
  Clock,
  Download,
  FileDiff,
  FolderGit2,
  FolderOpen,
  FolderPlus,
  GitPullRequestArrow,
  Layers,
  Play,
  RotateCcw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Terminal,
  Undo2,
  XCircle,
  Zap,
} from "lucide-react";
import type { LiveController } from "../App";
import type {
  BundleRun,
  HealthResponse,
  LocalProject,
  OpenHarmonyDemoMeta,
  PermissionMode,
  RunDetailResponse,
} from "../types";
import { DiffViewer } from "../components/DiffViewer";
import { EvalCard } from "../components/EvalCard";
import { ToolCallCard } from "../components/ToolCallCard";
import { apiUrl } from "../utils/api";
import {
  compactionLabel,
  computeCacheHitRate,
  downloadTextFile,
  formatBytes,
  formatCny,
  formatInt,
  formatMs,
  formatPct,
  modeLabel,
} from "../utils/format";

interface WorkbenchTabProps {
  isLiveConnected: boolean;
  health: HealthResponse | null;
  runs: BundleRun[];
  openHarmonyMeta: OpenHarmonyDemoMeta | null;
  live: LiveController;
  onRunLoaded: (run: BundleRun) => void;
  onJumpToRun: (runId: string) => void;
}

interface ArtifactSummary {
  artifact_id: string;
  size_bytes: number;
}

interface ApplyPreviewState {
  run_id: string;
  target_root: string;
  applicable: boolean;
  error: string;
  modified_files: string[];
  created_files: string[];
  deleted_files: string[];
  applied: boolean;
  rolled_back: boolean;
}

const OFFLINE_DEFAULT_PROJECT: LocalProject = {
  project_id: "openharmony-rag",
  name: "OpenHarmony RAG (harmony-doc-qa)",
  root_path: "E:\\resume\\01-求职\\实战交付\\harmony-doc-qa-local",
  default_test_cmd: "tests/test_rag.py",
  exists: true,
  is_git: true,
};

function getTauriInvoke(): ((cmd: string, args?: Record<string, unknown>) => Promise<unknown>) | null {
  if (typeof window === "undefined") return null;
  const internals = (window as unknown as {
    __TAURI_INTERNALS__?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> };
  }).__TAURI_INTERNALS__;
  return typeof internals?.invoke === "function" ? internals.invoke.bind(internals) : null;
}

export function WorkbenchTab({
  isLiveConnected,
  health,
  runs,
  openHarmonyMeta,
  live,
  onRunLoaded,
  onJumpToRun,
}: WorkbenchTabProps) {
  // Projects
  const [projects, setProjects] = useState<LocalProject[]>([OFFLINE_DEFAULT_PROJECT]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("openharmony-rag");
  const [showImportForm, setShowImportForm] = useState(false);
  const [importPath, setImportPath] = useState("");
  const [importName, setImportName] = useState("");
  const [importTestCmd, setImportTestCmd] = useState("pytest -q");
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  // Selected run in center & right panes
  const defaultRunId = useMemo(() => {
    if (runs.some((r) => r.trace.run_id === "demo_openharmony_rag")) {
      return "demo_openharmony_rag";
    }
    if (runs.some((r) => r.trace.run_id === "task_01_interval_scheduler__text")) {
      return "task_01_interval_scheduler__text";
    }
    return runs[0]?.trace.run_id ?? "";
  }, [runs]);

  const [activeRunId, setActiveRunId] = useState<string>(defaultRunId);
  const [liveServerRuns, setLiveServerRuns] = useState<Array<{
    run_id: string;
    task_id: string;
    mode: string;
    status: string;
    steps_count?: number;
    started_at?: string;
    total_tokens?: number;
    workspace_type?: string;
  }>>([]);

  // Composer controls
  const [prompt, setPrompt] = useState("");
  const [permissionMode, setPermissionMode] = useState<PermissionMode>("accept_edits");
  const [runtimeMode, setRuntimeMode] = useState<"text" | "ast">("text");
  const [followUpPrompt, setFollowUpPrompt] = useState("");

  // Inspector controls
  const [inspectorTab, setInspectorTab] = useState<"diff" | "tests" | "cost">("diff");
  const [artifacts, setArtifacts] = useState<ArtifactSummary[]>([]);
  const [activeArtifact, setActiveArtifact] = useState<{ id: string; content: string } | null>(null);
  const [loadingArtifact, setLoadingArtifact] = useState(false);

  // Apply / Rollback state
  const [applyPreview, setApplyPreview] = useState<ApplyPreviewState | null>(null);
  const [applyBusy, setApplyBusy] = useState(false);
  const [applyFeedback, setApplyFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const hasTauriPicker = useMemo(() => Boolean(getTauriInvoke()), []);

  // Load projects & recent runs when connected to FastAPI
  useEffect(() => {
    if (!isLiveConnected) return;
    let cancelled = false;
    fetch(apiUrl("/api/projects"))
      .then((res) => (res.ok ? res.json() : null))
      .then((data: LocalProject[] | null) => {
        if (cancelled || !data || data.length === 0) return;
        setProjects(data);
        setSelectedProjectId((prev) =>
          data.some((p) => p.project_id === prev) ? prev : data[0].project_id
        );
      })
      .catch(() => {});

    fetch(apiUrl("/api/runs"))
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (cancelled || !Array.isArray(data)) return;
        setLiveServerRuns(data);
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [isLiveConnected, live.liveStatus]);

  // Auto-focus newly started live run
  useEffect(() => {
    if (live.liveRunId) {
      setActiveRunId(live.liveRunId);
      setApplyPreview(null);
      setApplyFeedback(null);
    }
  }, [live.liveRunId]);

  // Fetch run detail from server if user picks a server run not yet loaded in memory
  useEffect(() => {
    if (!isLiveConnected || !activeRunId) return;
    const localMatch = runs.find((r) => r.trace.run_id === activeRunId);
    if (localMatch && activeRunId !== live.liveRunId) return;

    let cancelled = false;
    fetch(apiUrl(`/api/runs/${encodeURIComponent(activeRunId)}`))
      .then((res) => (res.ok ? res.json() : null))
      .then((data: RunDetailResponse | null) => {
        if (cancelled || !data?.trace) return;
        onRunLoaded({ trace: data.trace, eval: data.eval ?? null, is_demo: false });
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLiveConnected, activeRunId]);

  // Load artifact list when Cost tab opens or run changes in live mode
  useEffect(() => {
    setActiveArtifact(null);
    setApplyPreview(null);
    setApplyFeedback(null);
    if (!isLiveConnected || !activeRunId) {
      setArtifacts([]);
      return;
    }
    let cancelled = false;
    fetch(apiUrl(`/api/runs/${encodeURIComponent(activeRunId)}/artifacts`))
      .then((res) => (res.ok ? res.json() : []))
      .then((list: ArtifactSummary[]) => {
        if (!cancelled && Array.isArray(list)) setArtifacts(list);
      })
      .catch(() => {
        if (!cancelled) setArtifacts([]);
      });
    return () => {
      cancelled = true;
    };
  }, [isLiveConnected, activeRunId, live.liveStatus]);

  const activeRun = useMemo(
    () => runs.find((r) => r.trace.run_id === activeRunId) ?? runs.find((r) => r.trace.run_id === defaultRunId) ?? runs[0] ?? null,
    [runs, activeRunId, defaultRunId]
  );

  // Merge recent runs list (prioritizing demo_openharmony_rag & live runs)
  const recentRuns = useMemo(() => {
    const items: Array<{
      run_id: string;
      label: string;
      mode: string;
      status: string;
      steps: number;
      isDemo?: boolean;
      isOpenHarmony?: boolean;
    }> = [];
    const seen = new Set<string>();

    const pushRun = (
      runId: string,
      taskId: string,
      mode: string,
      status: string,
      steps: number,
      isDemo?: boolean
    ) => {
      if (seen.has(runId)) return;
      seen.add(runId);
      const isOH = runId === "demo_openharmony_rag" || taskId.includes("openharmony");
      items.push({
        run_id: runId,
        label: isOH ? "OpenHarmony RAG Demo" : taskId,
        mode,
        status,
        steps,
        isDemo,
        isOpenHarmony: isOH,
      });
    };

    if (live.liveRunId) {
      const lr = runs.find((r) => r.trace.run_id === live.liveRunId);
      pushRun(
        live.liveRunId,
        lr?.trace.task_id ?? "live-workspace",
        lr?.trace.mode ?? runtimeMode,
        live.liveStatus === "idle" ? "running" : live.liveStatus,
        lr?.trace.steps.length ?? live.liveEvents.filter((e) => e.type === "step_completed").length
      );
    }

    // Prioritize demo_openharmony_rag if present
    const ohRun = runs.find((r) => r.trace.run_id === "demo_openharmony_rag");
    if (ohRun) {
      pushRun(
        ohRun.trace.run_id,
        ohRun.trace.task_id,
        ohRun.trace.mode,
        ohRun.trace.status,
        ohRun.trace.steps.length,
        ohRun.is_demo
      );
    }

    for (const sr of liveServerRuns) {
      pushRun(
        sr.run_id,
        sr.task_id,
        sr.mode,
        sr.status,
        sr.steps_count ?? 0
      );
    }

    for (const r of runs) {
      pushRun(
        r.trace.run_id,
        r.trace.task_id,
        r.trace.mode,
        r.trace.status,
        r.eval?.steps_count ?? r.trace.steps.length,
        r.is_demo
      );
    }

    return items.slice(0, 24);
  }, [runs, liveServerRuns, live.liveRunId, live.liveStatus, live.liveEvents, runtimeMode]);

  const selectedProject = projects.find((p) => p.project_id === selectedProjectId) ?? projects[0];
  const isActiveLiveRun = Boolean(live.liveRunId && activeRunId === live.liveRunId);
  const isRunningNow = live.liveStatus === "running" || live.liveStatus === "waiting_approval";

  const trace = activeRun?.trace ?? null;
  const ev = activeRun?.eval ?? null;

  const canResume = Boolean(
    isLiveConnected &&
      trace &&
      (trace.status === "failed" || trace.status === "aborted") &&
      (trace.checkpoint_step ?? 0) > 0
  );

  // Cost & latency breakdown calculations
  const costBreakdown = useMemo(() => {
    if (!trace) return null;
    const steps = trace.steps || [];
    const sumField = (fn: (s: (typeof steps)[number]) => number) =>
      steps.reduce((acc, s) => acc + fn(s), 0);

    const llmMs = trace.total_llm_ms ?? sumField((s) => s.llm_ms ?? 0);
    const toolMs = trace.total_tool_exec_ms ?? sumField((s) => s.tool_exec_ms ?? 0);
    const waitMs = trace.total_approval_wait_ms ?? sumField((s) => s.approval_wait_ms ?? 0);
    const totalSplitMs = llmMs + toolMs + waitMs;
    const fallbackTotalMs = sumField((s) => s.elapsed_ms ?? 0);
    const totalDisplayMs = totalSplitMs > 0 ? totalSplitMs : fallbackTotalMs;

    const parallelBatches = sumField((s) => s.parallel_batches ?? 0);
    const parallelSavedMs = sumField((s) => s.parallel_saved_ms ?? 0);

    const promptTokens = trace.total_usage?.prompt_tokens ?? 0;
    const cachedTokens =
      trace.total_usage?.cached_prompt_tokens ?? ev?.cached_prompt_tokens ?? 0;
    const cacheRate = computeCacheHitRate(cachedTokens, promptTokens);

    const compactionsCount =
      trace.compaction_count ?? sumField((s) => (s.compactions ? s.compactions.length : 0));

    return {
      llmMs,
      toolMs,
      waitMs,
      hasSplit: totalSplitMs > 0,
      totalDisplayMs,
      parallelBatches,
      parallelSavedMs,
      promptTokens,
      completionTokens: trace.total_usage?.completion_tokens ?? 0,
      totalTokens: trace.total_usage?.total_tokens ?? ev?.total_tokens ?? 0,
      cachedTokens,
      cacheRate,
      compactionsCount,
      editFailures: trace.edit_failure_count ?? 0,
      editRecoveries: trace.edit_recovery_count ?? 0,
      costCny: ev?.estimated_cost_cny ?? null,
    };
  }, [trace, ev]);

  // Fallback test stdout/stderr from run_tests tool calls (for workspace runs without eval)
  const testToolLogs = useMemo(() => {
    if (!trace) return [];
    const logs: Array<{ step: number; ok: boolean; target: string; output: string }> = [];
    for (const s of trace.steps) {
      s.tool_calls.forEach((tc, i) => {
        if (tc.name === "run_tests") {
          const res = s.tool_results.find((r) => r.tool_call_id === tc.id) ?? s.tool_results[i];
          const outStr = res ? (res.ok ? res.output : res.error || res.output) : "(等待输出)";
          const testPassed = Boolean(
            res && res.ok && !/^\[TIMEOUT\b/.test(outStr) && /^\[EXIT=0\b/.test(outStr)
          );
          logs.push({
            step: s.step_index,
            ok: testPassed,
            target: String(tc.arguments?.target ?? "(default suite)"),
            output: outStr,
          });
        }
      });
    }
    return logs;
  }, [trace]);

  const handlePickNativeDirectory = async () => {
    const invoke = getTauriInvoke();
    if (!invoke) return;
    try {
      const picked = await invoke("pick_directory");
      if (typeof picked === "string" && picked.trim()) {
        setImportPath(picked.trim());
        if (!importName.trim()) {
          const parts = picked.trim().split(/[\\/]/).filter(Boolean);
          if (parts.length > 0) setImportName(parts[parts.length - 1]);
        }
      }
    } catch {
      setImportError("未能调用系统目录选择框，请手动粘贴路径。");
    }
  };

  const handleImportProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!importPath.trim()) {
      setImportError("请输入本地项目根目录路径。");
      return;
    }
    setImporting(true);
    setImportError(null);
    try {
      const resp = await fetch(apiUrl("/api/projects"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          root_path: importPath.trim(),
          name: importName.trim() || undefined,
          default_test_cmd: importTestCmd.trim() || "pytest -q",
        }),
      });
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(`HTTP ${resp.status}: ${txt}`);
      }
      const created = (await resp.json()) as LocalProject;
      setProjects((prev) => [created, ...prev.filter((p) => p.project_id !== created.project_id)]);
      setSelectedProjectId(created.project_id);
      setImportPath("");
      setImportName("");
      setShowImportForm(false);
    } catch (err) {
      setImportError(err instanceof Error ? err.message : String(err));
    } finally {
      setImporting(false);
    }
  };

  const handleStartWorkspaceTask = async () => {
    if (!isLiveConnected || !selectedProject || !prompt.trim()) return;
    const rid = await live.startWorkspaceRun({
      projectId: selectedProject.project_id,
      prompt: prompt.trim(),
      testCmd: selectedProject.default_test_cmd,
      mode: runtimeMode,
      permissionMode,
      requireApproval: permissionMode === "default",
    });
    if (rid) setActiveRunId(rid);
  };

  const handleSendFollowUp = async () => {
    if (!isLiveConnected || !selectedProject || !followUpPrompt.trim() || !trace) return;
    const rid = await live.startWorkspaceRun({
      projectId: selectedProject.project_id,
      prompt: followUpPrompt.trim(),
      testCmd: selectedProject.default_test_cmd,
      mode: runtimeMode,
      permissionMode,
      requireApproval: permissionMode === "default",
      followUpFromRunId: trace.run_id,
      sessionId: trace.session_id ?? undefined,
    });
    if (rid) {
      setFollowUpPrompt("");
      setActiveRunId(rid);
    }
  };

  const handleOpenArtifact = async (artId: string) => {
    if (!isLiveConnected || !trace) return;
    setLoadingArtifact(true);
    try {
      const resp = await fetch(
        `/api/runs/${encodeURIComponent(trace.run_id)}/artifacts/${encodeURIComponent(artId)}`
      );
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = (await resp.json()) as { content: string };
      setActiveArtifact({ id: artId, content: data.content });
    } catch {
      setActiveArtifact({ id: artId, content: "无法加载 Artifact 内容。" });
    } finally {
      setLoadingArtifact(false);
    }
  };

  const handleExportPatch = () => {
    if (!trace?.patch_diff) return;
    downloadTextFile(`${trace.run_id}.patch`, trace.patch_diff);
  };

  const handlePreviewApply = async () => {
    if (!isLiveConnected || !trace) return;
    setApplyBusy(true);
    setApplyFeedback(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/apply-preview`));
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      setApplyPreview(data as ApplyPreviewState);
    } catch (err) {
      setApplyFeedback({ kind: "err", text: `预览失败：${err instanceof Error ? err.message : String(err)}` });
    } finally {
      setApplyBusy(false);
    }
  };

  const handleConfirmApply = async () => {
    if (!isLiveConnected || !trace) return;
    setApplyBusy(true);
    setApplyFeedback(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/apply`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      setApplyPreview(null);
      const count =
        (data.modified_files?.length ?? 0) +
        (data.created_files?.length ?? 0) +
        (data.deleted_files?.length ?? 0);
      setApplyFeedback({ kind: "ok", text: `已安全应用补丁（共 ${count} 个文件，已创建字节级备份）。` });
    } catch (err) {
      setApplyFeedback({ kind: "err", text: `应用失败：${err instanceof Error ? err.message : String(err)}` });
    } finally {
      setApplyBusy(false);
    }
  };

  const handleRollback = async () => {
    if (!isLiveConnected || !trace) return;
    setApplyBusy(true);
    setApplyFeedback(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/rollback`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      setApplyPreview(null);
      const restored = data.restored_files?.length ?? 0;
      const removed = data.removed_files?.length ?? 0;
      setApplyFeedback({
        kind: "ok",
        text: `已一键回滚（恢复 ${restored} 个文件，移除 ${removed} 个新建文件）。`,
      });
    } catch (err) {
      setApplyFeedback({ kind: "err", text: `回滚失败：${err instanceof Error ? err.message : String(err)}` });
    } finally {
      setApplyBusy(false);
    }
  };

  const mcpConnected = health?.mcp_status?.connected_count ?? 0;
  const mcpDegraded = health?.mcp_status?.degraded_count ?? 0;

  return (
    <div className="workbench-grid">
      {/* LEFT COLUMN: Projects, Run History, Infra Status */}
      <aside className="card wb-sidebar">
        <div className="wb-panel-head">
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <FolderGit2 size={14} />
            <strong style={{ fontSize: 13 }}>本地项目与历史</strong>
          </div>
          {isLiveConnected && (
            <button
              type="button"
              className="btn btn-sm"
              style={{ padding: "3px 8px", fontSize: 11.5 }}
              onClick={() => setShowImportForm((v) => !v)}
            >
              <FolderPlus size={12} />
              导入
            </button>
          )}
        </div>

        <div className="wb-scroll">
          {/* Projects */}
          <div className="wb-section">
            <div className="section-kicker" style={{ marginBottom: 7 }}>
              PROJECTS ({projects.length})
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {projects.map((p) => {
                const active = p.project_id === selectedProject?.project_id;
                return (
                  <button
                    key={p.project_id}
                    type="button"
                    className={`wb-project-card ${active ? "active" : ""}`}
                    onClick={() => setSelectedProjectId(p.project_id)}
                  >
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                      <strong style={{ fontSize: 12.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {p.name}
                      </strong>
                      {p.is_git && <span className="badge badge-mono" style={{ fontSize: 10 }}>git</span>}
                    </div>
                    <div
                      className="mono"
                      style={{
                        fontSize: 10.5,
                        color: "var(--ink-muted)",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                      title={p.root_path}
                    >
                      {p.root_path}
                    </div>
                  </button>
                );
              })}
            </div>

            {isLiveConnected && (
              <div style={{ marginTop: 8 }}>
                {!showImportForm ? (
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ width: "100%", fontSize: 11.5 }}
                    onClick={() => setShowImportForm(true)}
                  >
                    <FolderPlus size={12} />
                    + 导入本地项目
                  </button>
                ) : (
                  <form className="wb-import-form" onSubmit={handleImportProject}>
                    <div style={{ display: "flex", gap: 5 }}>
                      <input
                        type="text"
                        className="text-input"
                        style={{ padding: "5px 8px", fontSize: 11.5 }}
                        placeholder="项目绝对路径"
                        value={importPath}
                        onChange={(e) => setImportPath(e.target.value)}
                      />
                      {hasTauriPicker && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          title="使用系统目录选择器"
                          onClick={() => void handlePickNativeDirectory()}
                        >
                          <FolderOpen size={13} />
                        </button>
                      )}
                    </div>
                    <input
                      type="text"
                      className="text-input"
                      style={{ padding: "5px 8px", fontSize: 11.5 }}
                      placeholder="显示名称（可选）"
                      value={importName}
                      onChange={(e) => setImportName(e.target.value)}
                    />
                    <input
                      type="text"
                      className="text-input"
                      style={{ padding: "5px 8px", fontSize: 11.5 }}
                      placeholder="默认测试命令（如 pytest -q）"
                      value={importTestCmd}
                      onChange={(e) => setImportTestCmd(e.target.value)}
                    />
                    {importError && (
                      <div style={{ fontSize: 11, color: "var(--red)" }}>{importError}</div>
                    )}
                    <div style={{ display: "flex", gap: 6 }}>
                      <button type="submit" className="btn btn-primary btn-sm" disabled={importing} style={{ flex: 1 }}>
                        {importing ? "导入中..." : "确认导入"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => {
                          setShowImportForm(false);
                          setImportError(null);
                        }}
                      >
                        取消
                      </button>
                    </div>
                  </form>
                )}
              </div>
            )}
          </div>

          {/* Recent Runs */}
          <div className="wb-section">
            <div className="section-kicker" style={{ marginBottom: 7 }}>
              RECENT RUNS ({recentRuns.length})
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              {recentRuns.map((item) => {
                const isSelected = item.run_id === activeRunId;
                const statusBadgeCls =
                  item.status === "completed"
                    ? "badge-green"
                    : item.status === "waiting_approval"
                      ? "badge-amber"
                      : item.status === "running"
                        ? "badge-blue"
                        : item.status === "failed" || item.status === "aborted"
                          ? "badge-red"
                          : "";
                return (
                  <button
                    key={item.run_id}
                    type="button"
                    className={`run-item ${isSelected ? "active" : ""}`}
                    onClick={() => setActiveRunId(item.run_id)}
                  >
                    <div className="run-item-top">
                      <span className="run-item-title" title={item.run_id}>
                        {item.isOpenHarmony ? "OpenHarmony RAG Demo" : item.label}
                      </span>
                      <span className={`badge ${statusBadgeCls}`} style={{ fontSize: 10, padding: "1px 5px" }}>
                        {item.status}
                      </span>
                    </div>
                    <div className="run-item-meta">
                      <span className="badge badge-mono" style={{ fontSize: 10, padding: "1px 5px" }}>
                        {modeLabel(item.mode, item.isDemo)}
                      </span>
                      <span>{item.steps} 步</span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Live Infra Status Card */}
          <div className="wb-section">
            <div className="section-kicker" style={{ marginBottom: 7 }}>
              RUNTIME INFRASTRUCTURE
            </div>
            <div className="wb-infra-grid">
              <div className="wb-infra-item">
                <span className="wb-infra-label">Storage</span>
                <span className="wb-infra-val">{health?.storage_backend ?? "offline JSON"}</span>
              </div>
              <div className="wb-infra-item">
                <span className="wb-infra-label">Event Bus</span>
                <span className="wb-infra-val">{health?.event_bus ?? "static bundle"}</span>
              </div>
              <div className="wb-infra-item">
                <span className="wb-infra-label">Sandbox</span>
                <span className="wb-infra-val">{health?.sandbox_backend ?? "docker_wsl"}</span>
              </div>
              <div className="wb-infra-item">
                <span className="wb-infra-label">MCP</span>
                <span className="wb-infra-val">
                  {isLiveConnected ? `${mcpConnected} ok / ${mcpDegraded} deg` : "offline"}
                </span>
              </div>
            </div>
          </div>
        </div>
      </aside>

      {/* CENTER COLUMN: Composer, Banner, Trajectory Feed, HITL, Follow-up */}
      <section className="wb-col">
        {/* Offline Banner & OpenHarmony Proof */}
        {!isLiveConnected && (
          <div className="wb-banner-amber">
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 7, fontWeight: 600 }}>
                <AlertTriangle size={15} style={{ color: "var(--amber)" }} />
                离线预览模式 · 当前预加载{" "}
                <span className="mono">{activeRun?.trace.run_id ?? "—"}</span>
              </span>
              <span className="badge badge-amber">只读回放 · 启动 start_console.bat 开启实时执行</span>
            </div>
            {openHarmonyMeta && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center", fontSize: 11.5 }}>
                <span className="badge badge-green">
                  <ShieldCheck size={12} />
                  OpenHarmony RAG Apply/Rollback 实证：
                  {openHarmonyMeta.rollback_byte_exact ? "字节级精确回滚 ✓" : "已验证"}
                </span>
                <span className="badge badge-mono">
                  files: {openHarmonyMeta.applied_files.length}
                </span>
                <span className="badge badge-mono">
                  {openHarmonyMeta.steps} 步 · {formatInt(openHarmonyMeta.total_tokens)} tok ·{" "}
                  {formatCny(openHarmonyMeta.cost_cny, 3)}
                </span>
                <span className={`badge ${openHarmonyMeta.contract_pass ? "badge-green" : "badge-red"}`}>
                  contract: {openHarmonyMeta.contract_pass ? "PASS" : "FAIL"}
                </span>
              </div>
            )}
          </div>
        )}

        {/* Composer */}
        <div className="card wb-composer">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 7 }}>
              <Sparkles size={15} style={{ color: "var(--blue)" }} />
              <strong style={{ fontSize: 14 }}>
                任务工作台 · {selectedProject?.name ?? "未选择项目"}
              </strong>
            </div>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              {isActiveLiveRun && (
                <span className="badge badge-blue badge-mono">
                  LIVE · {live.liveStatus}
                </span>
              )}
              {trace && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => onJumpToRun(trace.run_id)}
                >
                  在回放页打开
                  <ArrowRight size={12} />
                </button>
              )}
            </div>
          </div>

          <textarea
            className="wb-textarea"
            placeholder={
              isLiveConnected
                ? "用自然语言描述要修复的 Bug、重构目标或功能改动（例如：修复检索召回阈值边界并补充回归测试）..."
                : "离线预览模式下不可提交新任务；连接 FastAPI 后端后可直接对本地导入项目发起实时修复任务。"
            }
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            disabled={!isLiveConnected}
          />

          <div className="wb-controls-row">
            <div className="wb-controls-group">
              <label style={{ fontSize: 11.5, color: "var(--ink-muted)", display: "inline-flex", alignItems: "center", gap: 5 }}>
                权限
                <select
                  className="select-input"
                  style={{ width: "auto", padding: "4px 8px", fontSize: 12 }}
                  value={permissionMode}
                  onChange={(e) => setPermissionMode(e.target.value as PermissionMode)}
                  disabled={!isLiveConnected}
                >
                  <option value="default">default（高危审批）</option>
                  <option value="accept_edits">accept_edits（自动放行写入）</option>
                  <option value="plan_readonly">plan_readonly（只读规划）</option>
                </select>
              </label>

              <label style={{ fontSize: 11.5, color: "var(--ink-muted)", display: "inline-flex", alignItems: "center", gap: 5 }}>
                模式
                <select
                  className="select-input"
                  style={{ width: "auto", padding: "4px 8px", fontSize: 12 }}
                  value={runtimeMode}
                  onChange={(e) => setRuntimeMode(e.target.value as "text" | "ast")}
                  disabled={!isLiveConnected}
                >
                  <option value="text">text</option>
                  <option value="ast">ast</option>
                </select>
              </label>
            </div>

            <div className="wb-controls-group">
              {canResume && trace && (
                <button
                  type="button"
                  className="btn btn-amber btn-sm"
                  disabled={live.starting || isRunningNow}
                  onClick={() => void live.resumeLiveRun(trace.run_id)}
                >
                  <RotateCcw size={13} />
                  从检查点恢复 (S{trace.checkpoint_step})
                </button>
              )}
              {isRunningNow && live.liveRunId && (
                <button
                  type="button"
                  className="btn btn-red btn-sm"
                  onClick={() => void live.stopLiveRun(live.liveRunId ?? undefined)}
                >
                  <Square size={12} />
                  停止运行
                </button>
              )}
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={!isLiveConnected || !prompt.trim() || live.starting || isRunningNow}
                onClick={() => void handleStartWorkspaceTask()}
              >
                <Play size={13} />
                {live.starting ? "启动中..." : "启动任务"}
              </button>
            </div>
          </div>

          {live.liveError && (
            <div
              className="card-soft card-pad-sm"
              style={{
                background: "var(--red-soft)",
                borderColor: "var(--red-border)",
                color: "var(--red)",
                fontSize: 12.5,
              }}
            >
              {live.liveError}
            </div>
          )}
        </div>

        {/* Inline HITL Approval Card */}
        {live.pendingApproval && (
          <section className="approval-card" style={{ marginBottom: 0 }}>
            <div className="approval-head">
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <AlertTriangle size={16} style={{ color: "var(--amber)" }} />
                <strong style={{ fontSize: 13.5 }}>
                  HITL 审批挂起（Step {live.pendingApproval.step_index}）· {live.pendingApproval.tool_call.name}
                </strong>
              </div>
              {live.pendingApproval.approval_id && (
                <span className="badge badge-amber badge-mono">
                  id: {live.pendingApproval.approval_id.slice(0, 10)}
                </span>
              )}
            </div>
            <div className="approval-body">
              <div style={{ fontSize: 12.5, color: "var(--ink-muted)" }}>
                目标：<span className="mono" style={{ color: "var(--ink)", fontWeight: 700 }}>
                  {String(live.pendingApproval.tool_call.arguments?.path ?? "(unknown)")}
                </span>
                {" — "}
                {live.pendingApproval.reason}
              </div>
              <div className="replace-grid">
                <div className="replace-pane old">
                  <div className="replace-pane-head">- old_text</div>
                  <pre>{String(live.pendingApproval.tool_call.arguments?.old_text ?? "")}</pre>
                </div>
                <div className="replace-pane new">
                  <div className="replace-pane-head">+ new_text</div>
                  <pre>{String(live.pendingApproval.tool_call.arguments?.new_text ?? "")}</pre>
                </div>
              </div>
              <input
                type="text"
                className="text-input"
                placeholder="审批备注（拒绝重试时将作为反馈注入模型）"
                value={live.approvalNote}
                onChange={(e) => live.setApprovalNote(e.target.value)}
              />
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-green btn-sm"
                  disabled={live.submittingApproval}
                  onClick={() => void live.submitApproval(true, false)}
                >
                  <CheckCircle2 size={13} />
                  批准执行
                </button>
                <button
                  type="button"
                  className="btn btn-amber btn-sm"
                  disabled={live.submittingApproval}
                  onClick={() => void live.submitApproval(false, false)}
                >
                  <RotateCcw size={13} />
                  拒绝并重试
                </button>
                <button
                  type="button"
                  className="btn btn-red btn-sm"
                  disabled={live.submittingApproval}
                  onClick={() => void live.submitApproval(false, true)}
                >
                  <XCircle size={13} />
                  拒绝并中止
                </button>
              </div>
            </div>
          </section>
        )}

        {/* Streaming text_delta preview */}
        {live.liveStreamingText && isActiveLiveRun && (
          <div className="wb-stream-box">
            <div className="section-kicker" style={{ color: "var(--blue)", marginBottom: 4 }}>
              STREAMING TEXT_DELTA · 实时生成中
            </div>
            {live.liveStreamingText}
          </div>
        )}

        {/* Trajectory Feed */}
        <div className="wb-step-feed">
          {trace && trace.steps.length > 0 ? (
            trace.steps.map((step) => {
              const permSources = Array.from(
                new Set([
                  ...step.tool_results
                    .map((r) => r.permission_source)
                    .filter((s): s is string => Boolean(s)),
                  ...(step.permission_decisions ?? [])
                    .map((d) => (typeof d.source === "string" ? d.source : ""))
                    .filter(Boolean),
                ])
              );
              return (
                <article key={step.step_index} className="card wb-step-card">
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                      <strong className="mono" style={{ fontSize: 13 }}>
                        Step {step.step_index}
                      </strong>
                      {(step.parallel_batches ?? 0) > 0 && (
                        <span className="badge badge-parallel badge-mono">
                          <Zap size={11} />
                          并行批次 ×{step.parallel_batches}
                          {step.parallel_saved_ms ? ` · 省 ${formatMs(step.parallel_saved_ms)}` : ""}
                        </span>
                      )}
                      {(step.compactions ?? []).map((c, ci) => (
                        <span
                          key={ci}
                          className="badge badge-compaction badge-mono"
                          title={`${formatInt(c.chars_before)} → ${formatInt(c.chars_after)} chars`}
                        >
                          <Layers size={11} />
                          {compactionLabel(c.level)}
                        </span>
                      ))}
                      {permSources.map((src) => (
                        <span key={src} className="badge badge-blue badge-mono">
                          perm: {src}
                        </span>
                      ))}
                      {step.guardrail_event && (
                        <span className="badge badge-amber badge-mono">
                          <AlertTriangle size={11} />
                          {step.guardrail_event}
                        </span>
                      )}
                    </div>
                    <span className="mono tabular" style={{ fontSize: 11, color: "var(--ink-subtle)" }}>
                      {formatMs(step.elapsed_ms)} · {formatInt(step.usage?.total_tokens)} tok
                    </span>
                  </div>

                  {step.thought && <div className="thought-box">{step.thought}</div>}

                  {step.tool_calls.length > 0 && (
                    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                      {step.tool_calls.map((tc, i) => {
                        const matched =
                          step.tool_results.find((r) => r.tool_call_id === tc.id) ??
                          step.tool_results[i];
                        return <ToolCallCard key={tc.id || i} call={tc} result={matched} />;
                      })}
                    </div>
                  )}
                </article>
              );
            })
          ) : isActiveLiveRun && live.liveEvents.length > 0 ? (
            <div className="card card-pad-sm">
              <div className="section-kicker" style={{ marginBottom: 8 }}>
                LIVE SSE STREAM
              </div>
              <div className="timeline-list">
                {live.liveEvents.map((evt, idx) => (
                  <div key={`${evt.seq ?? idx}-${evt.type}`} className="timeline-item">
                    <span className="mono tabular" style={{ color: "var(--ink-subtle)", fontSize: 11 }}>
                      {evt.ts ? evt.ts.slice(11, 19) : `#${idx + 1}`}
                    </span>
                    <span className="badge badge-mono badge-blue">{evt.type}</span>
                    <span>{evt.tool || evt.level || evt.summary || evt.reason || evt.status || ""}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="card card-pad" style={{ color: "var(--ink-muted)", fontSize: 13 }}>
              当前运行暂无步骤记录。
            </div>
          )}

          {trace?.final_summary && (
            <div className="card wb-step-card" style={{ borderLeft: "3px solid var(--green)" }}>
              <div className="section-kicker" style={{ color: "var(--green)" }}>
                FINAL SUMMARY · {trace.stop_reason || trace.status}
              </div>
              <div style={{ fontSize: 13, lineHeight: 1.65, whiteSpace: "pre-wrap" }}>
                {trace.final_summary}
              </div>
            </div>
          )}
        </div>

        {/* Follow-up Input Bar */}
        <div className="card wb-followup-bar">
          <input
            type="text"
            className="text-input"
            placeholder={
              isLiveConnected && trace
                ? `继续追问修改（基于 ${trace.run_id}）...`
                : "连接实时控制面后可基于当前运行继续追问修改..."
            }
            value={followUpPrompt}
            onChange={(e) => setFollowUpPrompt(e.target.value)}
            disabled={!isLiveConnected || !trace || isRunningNow}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSendFollowUp();
              }
            }}
          />
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!isLiveConnected || !trace || !followUpPrompt.trim() || isRunningNow}
            onClick={() => void handleSendFollowUp()}
          >
            <Send size={13} />
            追问
          </button>
        </div>
      </section>

      {/* RIGHT COLUMN: Inspector (Diff / Tests / Cost & Latency) */}
      <aside className="wb-inspector-col">
        <div className="card wb-inspector">
          <div className="wb-subtabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={inspectorTab === "diff"}
              className={`wb-subtab ${inspectorTab === "diff" ? "active" : ""}`}
              onClick={() => setInspectorTab("diff")}
            >
              <FileDiff size={13} />
              代码变更 Diff
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={inspectorTab === "tests"}
              className={`wb-subtab ${inspectorTab === "tests" ? "active" : ""}`}
              onClick={() => setInspectorTab("tests")}
            >
              <Terminal size={13} />
              测试与评测
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={inspectorTab === "cost"}
              className={`wb-subtab ${inspectorTab === "cost" ? "active" : ""}`}
              onClick={() => setInspectorTab("cost")}
            >
              <Clock size={13} />
              耗时与成本拆账
            </button>
          </div>

          <div className="wb-scroll" style={{ padding: 12 }}>
            {inspectorTab === "diff" && (
              <DiffViewer
                patchDiff={trace?.patch_diff ?? ""}
                touchedTestFiles={ev?.touched_test_files ?? []}
              />
            )}

            {inspectorTab === "tests" && (
              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                {ev ? (
                  <EvalCard evalResult={ev} />
                ) : (
                  <div className="card-soft card-pad-sm" style={{ fontSize: 12.5, color: "var(--ink-muted)" }}>
                    该运行未附带双阶段 benchmark 评测对象，以下展示沙箱内 <span className="mono">run_tests</span> 工具输出。
                  </div>
                )}

                {testToolLogs.length > 0 && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    <div className="section-kicker">沙箱测试执行记录 ({testToolLogs.length})</div>
                    {testToolLogs.map((log, i) => (
                      <div key={i} className="tool-card">
                        <div className="tool-card-head">
                          <span className="mono" style={{ fontSize: 11.5 }}>
                            Step {log.step} · {log.target}
                          </span>
                          <span className={`badge ${log.ok ? "badge-green" : "badge-red"}`}>
                            {log.ok ? "PASS" : "FAIL"}
                          </span>
                        </div>
                        <div className="tool-card-body">
                          <pre className="terminal-block" style={{ maxHeight: 220 }}>{log.output}</pre>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {inspectorTab === "cost" && costBreakdown && (
              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                {/* Stacked Latency Bar */}
                <div className="card-soft card-pad-sm" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <strong style={{ fontSize: 12.5 }}>耗时拆账（LLM / Tool / HITL Wait）</strong>
                    <span className="mono tabular" style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
                      总计 {formatMs(costBreakdown.totalDisplayMs)}
                    </span>
                  </div>

                  {costBreakdown.hasSplit ? (
                    <>
                      <div className="latency-bar">
                        <div
                          className="latency-seg-llm"
                          style={{
                            width: `${(costBreakdown.llmMs / Math.max(1, costBreakdown.totalDisplayMs)) * 100}%`,
                          }}
                          title={`LLM: ${formatMs(costBreakdown.llmMs)}`}
                        />
                        <div
                          className="latency-seg-tool"
                          style={{
                            width: `${(costBreakdown.toolMs / Math.max(1, costBreakdown.totalDisplayMs)) * 100}%`,
                          }}
                          title={`Tool Exec: ${formatMs(costBreakdown.toolMs)}`}
                        />
                        <div
                          className="latency-seg-wait"
                          style={{
                            width: `${(costBreakdown.waitMs / Math.max(1, costBreakdown.totalDisplayMs)) * 100}%`,
                          }}
                          title={`Approval Wait: ${formatMs(costBreakdown.waitMs)}`}
                        />
                      </div>
                      <div className="latency-legend">
                        <span>
                          <i className="legend-dot" style={{ background: "#255E8A" }} />
                          LLM {formatMs(costBreakdown.llmMs)}
                        </span>
                        <span>
                          <i className="legend-dot" style={{ background: "#1B6B50" }} />
                          Tool {formatMs(costBreakdown.toolMs)}
                        </span>
                        <span>
                          <i className="legend-dot" style={{ background: "#B86B11" }} />
                          HITL {formatMs(costBreakdown.waitMs)}
                        </span>
                      </div>
                    </>
                  ) : (
                    <div style={{ fontSize: 12, color: "var(--ink-subtle)" }}>
                      旧版 Slice 2 轨迹未单独拆分 llm_ms / tool_exec_ms，仅记录总步耗时。
                    </div>
                  )}
                </div>

                {/* Token & Runtime KPIs */}
                <div className="wb-infra-grid">
                  <div className="wb-infra-item">
                    <span className="wb-infra-label">Total Tokens</span>
                    <span className="wb-infra-val tabular">{formatInt(costBreakdown.totalTokens)}</span>
                  </div>
                  <div className="wb-infra-item">
                    <span className="wb-infra-label">Cache Hit Rate</span>
                    <span className="wb-infra-val tabular">
                      {costBreakdown.cacheRate !== null
                        ? `${formatPct(costBreakdown.cacheRate, 1)} (${formatInt(costBreakdown.cachedTokens)})`
                        : "—"}
                    </span>
                  </div>
                  <div className="wb-infra-item">
                    <span className="wb-infra-label">Compactions</span>
                    <span className="wb-infra-val tabular">{costBreakdown.compactionsCount} 次</span>
                  </div>
                  <div className="wb-infra-item">
                    <span className="wb-infra-label">Parallel Saved</span>
                    <span className="wb-infra-val tabular">
                      {costBreakdown.parallelSavedMs > 0
                        ? `${formatMs(costBreakdown.parallelSavedMs)} (${costBreakdown.parallelBatches} 批)`
                        : "0ms"}
                    </span>
                  </div>
                  <div className="wb-infra-item">
                    <span className="wb-infra-label">Edit Fail / Recov</span>
                    <span className="wb-infra-val tabular">
                      {costBreakdown.editFailures} / {costBreakdown.editRecoveries}
                    </span>
                  </div>
                  <div className="wb-infra-item">
                    <span className="wb-infra-label">Est. Cost</span>
                    <span className="wb-infra-val tabular">
                      {costBreakdown.costCny !== null ? formatCny(costBreakdown.costCny, 4) : "—"}
                    </span>
                  </div>
                </div>

                {/* Artifacts */}
                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  <div className="section-kicker" style={{ display: "flex", alignItems: "center", gap: 5 }}>
                    <Archive size={12} />
                    OFFLOADED ARTIFACTS ({artifacts.length})
                  </div>
                  {artifacts.length === 0 ? (
                    <div style={{ fontSize: 12, color: "var(--ink-subtle)" }}>
                      {isLiveConnected ? "本次运行未产生 L1 卸盘 Artifact。" : "离线模式不支持拉取 Artifact 内容。"}
                    </div>
                  ) : (
                    artifacts.map((art) => (
                      <button
                        key={art.artifact_id}
                        type="button"
                        className="artifact-row"
                        onClick={() => void handleOpenArtifact(art.artifact_id)}
                      >
                        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {art.artifact_id}
                        </span>
                        <span style={{ color: "var(--ink-subtle)", flexShrink: 0 }}>
                          {formatBytes(art.size_bytes)}
                        </span>
                      </button>
                    ))
                  )}

                  {loadingArtifact && (
                    <div style={{ fontSize: 12, color: "var(--ink-muted)" }}>加载 Artifact 中...</div>
                  )}
                  {activeArtifact && (
                    <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <span className="mono" style={{ fontSize: 11, fontWeight: 700 }}>{activeArtifact.id}</span>
                        <button
                          type="button"
                          className="btn btn-sm"
                          style={{ padding: "2px 6px", fontSize: 10.5 }}
                          onClick={() => setActiveArtifact(null)}
                        >
                          关闭
                        </button>
                      </div>
                      <pre className="code-block" style={{ maxHeight: 240 }}>{activeArtifact.content}</pre>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* Apply Preview Inline Panel */}
            {applyPreview && (
              <div
                className="card-soft card-pad-sm"
                style={{
                  marginTop: 12,
                  borderColor: applyPreview.applicable ? "var(--green-border)" : "var(--red-border)",
                  background: applyPreview.applicable ? "var(--green-soft)" : "var(--red-soft)",
                  display: "flex",
                  flexDirection: "column",
                  gap: 6,
                  fontSize: 12,
                }}
              >
                <strong>
                  {applyPreview.applicable ? "预检通过 · 可安全应用到原项目" : "预检未通过 · 不可应用"}
                </strong>
                <div className="mono" style={{ fontSize: 11, wordBreak: "break-all" }}>
                  target: {applyPreview.target_root}
                </div>
                {applyPreview.error && <div style={{ color: "var(--red)" }}>{applyPreview.error}</div>}
                {applyPreview.applicable && (
                  <>
                    <div className="mono" style={{ fontSize: 11 }}>
                      修改 {applyPreview.modified_files.length} · 新建 {applyPreview.created_files.length} · 删除 {applyPreview.deleted_files.length}
                    </div>
                    <div style={{ display: "flex", gap: 6 }}>
                      <button
                        type="button"
                        className="btn btn-green btn-sm"
                        disabled={applyBusy}
                        onClick={() => void handleConfirmApply()}
                      >
                        确认应用并备份
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => setApplyPreview(null)}
                      >
                        取消
                      </button>
                    </div>
                  </>
                )}
              </div>
            )}

            {applyFeedback && (
              <div
                className="card-soft card-pad-sm"
                style={{
                  marginTop: 10,
                  borderColor: applyFeedback.kind === "ok" ? "var(--green-border)" : "var(--red-border)",
                  background: applyFeedback.kind === "ok" ? "var(--green-soft)" : "var(--red-soft)",
                  color: applyFeedback.kind === "ok" ? "var(--green)" : "var(--red)",
                  fontSize: 12,
                  display: "flex",
                  alignItems: "center",
                  gap: 6,
                }}
              >
                {applyFeedback.kind === "ok" ? <ShieldCheck size={14} /> : <ShieldAlert size={14} />}
                <span>{applyFeedback.text}</span>
              </div>
            )}
          </div>

          {/* Inspector Footer Actions */}
          <div className="wb-inspector-footer">
            <button
              type="button"
              className="btn btn-sm"
              disabled={!trace?.patch_diff}
              onClick={handleExportPatch}
            >
              <Download size={13} />
              导出 .patch
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={!isLiveConnected || !trace?.patch_diff || applyBusy}
              title={!isLiveConnected ? "需连接 FastAPI 实时后端" : "先执行 apply-preview 再应用"}
              onClick={() => void handlePreviewApply()}
            >
              <GitPullRequestArrow size={13} />
              应用到原项目
            </button>
            <button
              type="button"
              className="btn btn-amber btn-sm"
              disabled={!isLiveConnected || !trace || applyBusy}
              title={!isLiveConnected ? "需连接 FastAPI 实时后端" : "从字节级备份回滚"}
              onClick={() => void handleRollback()}
            >
              <Undo2 size={13} />
              一键回滚
            </button>
          </div>
        </div>
      </aside>
    </div>
  );
}
