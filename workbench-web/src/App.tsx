import { ModelDialog, type ModelTab } from "./components/ModelDialog";
import { profilesRequest, rememberProfile, savedProfile, type Catalog, type Profile } from "./utils/models";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Bug,
  Compass,
  FlaskConical,
  GitBranch,
  PanelLeftOpen,
  PanelRightOpen,
  FolderOpen,
  ChevronDown,
  Monitor,
  FolderPlus,
  Check,
  ShieldCheck,
  Wand2,
  X,
} from "lucide-react";
import { ApprovalCard } from "./components/ApprovalCard";
import { TraceMark } from "./components/TraceMark";
import { Composer } from "./components/Composer";
import { InspectorDrawer } from "./components/InspectorDrawer";
import { LeftRail } from "./components/LeftRail";
import { OpenFolderModal } from "./components/OpenFolderModal";
import { TurnView } from "./components/TurnView";
import type {
  ApprovalRequest,
  CompactResponse,
  HealthResponse,
  InspectorTab,
  LiveToolActivity,
  LocalProject,
  PermissionMode,
  ProjectTreeEntry,
  ProjectTreeResponse,
  RunDetailResponse,
  RunStatus,
  RunTrace,
  RunTurn,
  SessionSummary,
  SlashCommandDef,
  StartWorkspaceRunResponse,
  StreamEvent,
  WorkbenchMode,
} from "./types";
import { apiUrl, probeHealthWithRetries, readErrorDetail } from "./utils/api";
import {
  computeCacheHitRate,
  createClientRequestId,
  formatInt,
  formatPct,
} from "./utils/format";

interface StarterCard {
  id: string;
  title: string;
  subtitle: string;
  prompt: string;
  permissionMode: PermissionMode;
  mode: WorkbenchMode;
  icon: typeof Bug;
}

const STARTER_CARDS: StarterCard[] = [
  {
    id: "fix-bug",
    title: "修复失败测试",
    subtitle: "定位失败原因并验证最小修复",
    prompt: "请定位项目中失败的测试，分析根因，做最小修改，并重新运行测试验证修复。",
    permissionMode: "accept_edits",
    mode: "auto",
    icon: Bug,
  },
  {
    id: "plan-arch",
    title: "梳理项目架构",
    subtitle: "只读分析项目结构和改进方向",
    prompt: "请只读分析项目的目录结构、核心模块和调用关系，给出具体的改进计划，暂不修改文件。",
    permissionMode: "plan_readonly",
    mode: "explore",
    icon: Compass,
  },
  {
    id: "edge-tests",
    title: "检查边界情况",
    subtitle: "找出测试遗漏的边界条件",
    prompt: "请检查测试尚未覆盖的边界条件和异常路径，列出相关文件、示例输入和预期结果，暂不修改代码。",
    permissionMode: "plan_readonly",
    mode: "text",
    icon: FlaskConical,
  },
  {
    id: "refactor-explain",
    title: "重构代码",
    subtitle: "简化一处复杂逻辑并说明改动",
    prompt: "请用 AST 分析核心模块，选择一处值得简化的复杂逻辑，保持行为不变并说明重构前后的取舍。",
    permissionMode: "default",
    mode: "ast",
    icon: Wand2,
  },
];

function makePlaceholderTrace(
  runId: string,
  prompt: string,
  mode: WorkbenchMode,
  permissionMode: PermissionMode,
  projectId: string,
  sessionId: string | null,
  parentRunId: string | null
): RunTrace {
  return {
    run_id: runId,
    task_id: projectId,
    mode,
    permission_mode: permissionMode,
    prompt,
    model: "",
    sandbox_backend: "",
    status: "running",
    steps: [],
    final_summary: "",
    patch_diff: "",
    modified_files: [],
    total_usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
    workspace_type: "local_project",
    session_id: sessionId,
    parent_run_id: parentRunId,
    started_at: new Date().toISOString(),
    finished_at: null,
    stop_reason: "",
    error: null,
  };
}

export function App() {
  // Layout toggles
  const [railOpen, setRailOpen] = useState(() => window.innerWidth >= 820);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("changes");
  const [openFolderOpen, setOpenFolderOpen] = useState(false);

  // Backend & project state
  const [catalog, setCatalog] = useState<Catalog>({profiles: [], storage: "memory"});
  const [modelTab, setModelTab] = useState<ModelTab | null>(null);
  const [profileId, setProfileId] = useState(savedProfile);
  const profile = catalog.profiles.find(p => p.id === profileId);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [isLiveConnected, setIsLiveConnected] = useState(false);
  const [projects, setProjects] = useState<LocalProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [treeEntries, setTreeEntries] = useState<ProjectTreeEntry[]>([]);
  const [treeLoading, setTreeLoading] = useState(false);
  const [gitBranch, setGitBranch] = useState<string | null>(null);
  const [isGit, setIsGit] = useState(false);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);

  // Active conversation thread
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<RunTurn[]>([]);
  const [loadingSession, setLoadingSession] = useState(false);

  // Live SSE streaming state
  const [liveRunId, setLiveRunId] = useState<string | null>(null);
  const [liveStatus, setLiveStatus] = useState<RunStatus | "idle">("idle");
  const [streamingText, setStreamingText] = useState("");
  const [liveTools, setLiveTools] = useState<LiveToolActivity[]>([]);
  const [liveCompactions, setLiveCompactions] = useState<
    Array<{ level: string; chars_before: number; chars_after: number }>
  >([]);
  const [liveParallelSavedMs, setLiveParallelSavedMs] = useState(0);
  const [liveParallelCount, setLiveParallelCount] = useState(0);
  const [pendingApproval, setPendingApproval] = useState<ApprovalRequest | null>(null);
  const [submittingApproval, setSubmittingApproval] = useState(false);

  // Composer state
  const [composerText, setComposerText] = useState("");
  const [permissionMode, setPermissionMode] = useState<PermissionMode>("accept_edits");
  const [strategyMode, setStrategyMode] = useState<WorkbenchMode>("auto");
  const [goalJudge, setGoalJudge] = useState(false);
  const [startingRun, setStartingRun] = useState(false);
  const [compactBusy, setCompactBusy] = useState(false);

  // Nonces to invoke Inspector actions cleanly from slash commands
  const [applyRequestNonce, setApplyRequestNonce] = useState(0);
  const view = useRef(0);
  const selectedRef = useRef(selectedProjectId);
  selectedRef.current = selectedProjectId;
  const detailRequest = useRef(0);

  // Toast / Error notices
  const [notice, setNotice] = useState<{ kind: "info" | "err"; text: string } | null>(null);

  const eventSourceRef = useRef<EventSource | null>(null);
  const streamBottomRef = useRef<HTMLDivElement | null>(null);
  const liveRunIdRef = useRef<string | null>(null);
  liveRunIdRef.current = liveRunId;

  const selectedProject = useMemo(
    () => projects.find((p) => p.project_id === selectedProjectId) ?? null,
    [projects, selectedProjectId]
  );

  const latestTurn = turns.length > 0 ? turns[turns.length - 1] : null;
  const activeTrace = latestTurn?.trace ?? null;
  const activeEval = latestTurn?.eval ?? null;
  const isRunning = startingRun || liveStatus === "running" || liveStatus === "waiting_approval";

  const showNotice = useCallback((kind: "info" | "err", text: string) => {
    setNotice({ kind, text });
  }, []);

  useEffect(() => {
    const narrow = window.matchMedia("(max-width: 819px)");
    function fold() {
      if (narrow.matches) {
        setInspectorOpen(false);
        setRailOpen(false);
      }
    }
    function escape(e: KeyboardEvent) {
      if (e.key === "Escape" && !modelTab && !openFolderOpen && !e.isComposing) {
        setInspectorOpen(false);
        setApplyRequestNonce(0);
        if (narrow.matches) setRailOpen(false);
      }
    }
    narrow.addEventListener("change", fold);
    window.addEventListener("keydown", escape);
    return () => {
      narrow.removeEventListener("change", fold);
      window.removeEventListener("keydown", escape);
    };
  }, [openFolderOpen, modelTab]);

  // Auto-dismiss info notices
  useEffect(() => {
    if (!notice || notice.kind === "err") return;
    const t = window.setTimeout(() => setNotice(null), 4200);
    return () => window.clearTimeout(t);
  }, [notice]);

  // Smooth auto-scroll on stream deltas or new turns
  useEffect(() => {
    streamBottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length, streamingText, pendingApproval?.approval_id]);

  const closeStream = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => closeStream();
  }, [closeStream]);

  const [probeId, retryProbe] = useState(0);
  const [probeFailed, setProbeFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setProbeFailed(false);
    void probeHealthWithRetries(() => cancelled).then((data) => {
      if (cancelled) return;
      if (data) {
        setHealth(data);
        setIsLiveConnected(true);
      } else {
        setProbeFailed(true);
        setIsLiveConnected(false);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [probeId]);

  useEffect(() => {
    if (!isLiveConnected) return;
    if (!health?.model_profiles) {
      showNotice("err", "当前后端不支持模型管理。请通过新版启动脚本或桌面客户端启动。");
      return;
    }
    let alive = true;
    void profilesRequest<Catalog>().then(next => {
      if (alive) setCatalog(next);
    }).catch(e => {
      if (alive) showNotice("err", e instanceof Error ? e.message : "读取配置失败。");
    });
    return () => { alive = false; };
  }, [isLiveConnected, showNotice, health]);

  const openModelTab = useCallback((tab: ModelTab) => {
    if (!health?.model_profiles) {
      showNotice("err", "请先连接支持模型管理的本地服务。");
      return;
    }
    if (window.innerWidth < 820) setRailOpen(false);
    setModelTab(tab);
  }, [health, showNotice]);

  const chooseProfile = (next: Profile) => {
    rememberProfile(next.id);
    setProfileId(next.id);
    setModelTab(null);
    if (strategyMode === "mock_honest") setStrategyMode("auto");
    const switched = activeTrace && activeTrace.model_binding?.profile_id !== next.id;
    showNotice("info", "下一轮将使用 " + next.name + " · " + next.model +
      (switched ? "，继续会话会发送近期对话摘要和任务所需的项目内容。" : ""));
  };

  const fetchProjects = useCallback(async () => {
    try {
      const resp = await fetch(apiUrl("/api/projects"));
      if (!resp.ok) return;
      const list = (await resp.json()) as LocalProject[];
      if (!Array.isArray(list)) return;
      setProjects(list);
      setSelectedProjectId((prev) => {
        if (prev && list.some((p) => p.project_id === prev)) return prev;
        return list[0]?.project_id ?? null;
      });
    } catch {
      // Ignore transient network hiccup
    }
  }, []);

  const fetchProjectTree = useCallback(async (projectId: string) => {
    setTreeLoading(true);
    try {
      const resp = await fetch(
        apiUrl(`/api/projects/${encodeURIComponent(projectId)}/tree?max_entries=300`)
      );
      if (selectedRef.current !== projectId) return;
      if (!resp.ok) {
        setTreeEntries([]);
        setGitBranch(null);
        setIsGit(false);
        return;
      }
      const data = (await resp.json()) as ProjectTreeResponse;
      if (selectedRef.current !== projectId) return;
      setTreeEntries(Array.isArray(data.entries) ? data.entries : []);
      setGitBranch(data.git_branch ?? null);
      setIsGit(Boolean(data.is_git));
    } catch {
      if (selectedRef.current !== projectId) return;
      setTreeEntries([]);
      setGitBranch(null);
      setIsGit(false);
    } finally {
      if (selectedRef.current === projectId) setTreeLoading(false);
    }
  }, []);

  const fetchProjectSessions = useCallback(async (projectId: string) => {
    try {
      const resp = await fetch(
        apiUrl(`/api/projects/${encodeURIComponent(projectId)}/sessions`)
      );
      if (!resp.ok) return;
      const data = (await resp.json()) as SessionSummary[];
      if (selectedRef.current === projectId && Array.isArray(data)) setSessions(data);
    } catch {
      // Ignore transient error
    }
  }, []);

  useEffect(() => {
    if (!isLiveConnected) return;
    void fetchProjects();
  }, [isLiveConnected, fetchProjects]);

  useEffect(() => {
    if (!isLiveConnected || !selectedProjectId) {
      setTreeEntries([]);
      setSessions([]);
      setGitBranch(null);
      setIsGit(false);
      return;
    }
    setSessions([]);
    setTreeEntries([]);
    setGitBranch(null);
    setIsGit(false);
    void fetchProjectTree(selectedProjectId);
    void fetchProjectSessions(selectedProjectId);
  }, [isLiveConnected, selectedProjectId, fetchProjectTree, fetchProjectSessions]);

  const upsertTurnData = useCallback((runId: string, trace: RunTrace, ev: RunTurn["eval"]) => {
    setTurns((prev) => {
      const idx = prev.findIndex((t) => t.trace.run_id === runId);
      if (idx === -1) {
        return [...prev, { trace, eval: ev }];
      }
      const existing = prev[idx];
      const next = [...prev];
      next[idx] = {
        ...existing,
        trace: {
          ...existing.trace,
          ...trace,
          escalation_events: trace.escalation_events?.length ? trace.escalation_events : existing.trace.escalation_events,
          prompt: trace.prompt ?? existing.trace.prompt,
          permission_mode: trace.permission_mode ?? existing.requested_permission_mode,
        },
        eval: ev ?? existing.eval,
      };
      return next;
    });
  }, []);

  const fetchRunDetail = useCallback(
    async (runId: string) => {
      const request = ++detailRequest.current;
      const current = view.current;
      try {
        const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(runId)}`));
        if (!resp.ok) return;
        const data = (await resp.json()) as RunDetailResponse;
        if (current !== view.current || request !== detailRequest.current) return;
        if (data.trace) {
          upsertTurnData(runId, data.trace, data.eval ?? null);
          if (data.trace.session_id) {
            setActiveSessionId((cur) => cur ?? data.trace.session_id ?? null);
          }
          if (data.pending_approval) {
            setPendingApproval(data.pending_approval);
          }
        }
      } catch {
        // Ignore transient hiccup
      }
    },
    [upsertTurnData]
  );

  const attachEventStream = useCallback(
    (runId: string, projectId: string) => {
      closeStream();
      const es = new EventSource(apiUrl(`/api/runs/${encodeURIComponent(runId)}/stream`));
      eventSourceRef.current = es;

      es.onmessage = (msg) => {
        if (eventSourceRef.current !== es) return;
        try {
          const evt = JSON.parse(msg.data) as StreamEvent;
          if (evt.type === "heartbeat") return;

          if (evt.type === "run_started") {
            setLiveStatus("running");
            return;
          }

          if (evt.type === "text_delta") {
            if (typeof evt.delta === "string" && evt.delta.length > 0) {
              setStreamingText((prev) => prev + evt.delta);
            }
            return;
          }

          if (evt.type === "tool_call_started") {
            const toolName = evt.tool ?? evt.tool_call?.name ?? "tool";
            const callId =
              evt.tool_call_id ??
              evt.tool_call?.id ??
              `live-${evt.step_index ?? 0}-${toolName}-${Math.random().toString(16).slice(2, 6)}`;
            setLiveTools((prev) => {
              if (prev.some((t) => t.id === callId)) return prev;
              return [
                ...prev,
                {
                  id: callId,
                  step_index: evt.step_index ?? 0,
                  name: toolName,
                  arguments: evt.arguments ?? evt.tool_call?.arguments ?? {},
                  parallel: evt.parallel,
                  status: "running",
                },
              ];
            });
            return;
          }

          if (evt.type === "tool_result") {
            const callId = evt.tool_call_id ?? evt.tool_call?.id;
            const toolName = evt.tool ?? evt.tool_call?.name ?? "tool";
            setLiveTools((prev) => {
              let matched = false;
              const updated = prev.map((item) => {
                if (!matched && ((callId && item.id === callId) || (!callId && item.name === toolName && item.status === "running"))) {
                  matched = true;
                  return {
                    ...item,
                    status: evt.ok === false ? ("error" as const) : ("done" as const),
                    ok: evt.ok,
                    output: evt.output,
                    error: evt.error ?? null,
                    duration_ms: evt.duration_ms,
                  };
                }
                return item;
              });
              return updated;
            });
            return;
          }

          if (evt.type === "compaction") {
            if (evt.level) {
              setLiveCompactions((prev) => [
                ...prev,
                {
                  level: evt.level ?? "L1",
                  chars_before: evt.chars_before ?? 0,
                  chars_after: evt.chars_after ?? 0,
                },
              ]);
            }
            return;
          }

          if (evt.type === "escalation" && evt.step_index && evt.from_tier && evt.to_tier && evt.trigger) {
            const event = {
              step_index: evt.step_index, from_tier: evt.from_tier, to_tier: evt.to_tier,
              trigger: evt.trigger, reason: evt.reason ?? "", unlocked_tools: evt.unlocked_tools ?? [],
            };
            setTurns(prev => prev.map(turn => {
              if (turn.trace.run_id !== runId) return turn;
              const list = turn.trace.escalation_events ?? [];
              if (list.some(item => item.step_index === event.step_index)) return turn;
              return {...turn, trace: {...turn.trace, escalation_events: [...list, event]}};
            }));
            return;
          }

          if (evt.type === "step_completed") {
            setStreamingText("");
            if ((evt.parallel_batches ?? 0) > 0) {
              setLiveParallelCount((c) => c + (evt.parallel_batches ?? 0));
              setLiveParallelSavedMs((ms) => ms + (evt.parallel_saved_ms ?? 0));
            }
            void fetchRunDetail(runId);
            return;
          }

          if (evt.type === "approval_requested") {
            const req: ApprovalRequest = evt.approval ?? {
              approval_id: evt.approval_id,
              run_id: evt.run_id ?? runId,
              step_index: evt.step_index ?? 1,
              tool_call: evt.tool_call ?? {
                id: "approval-tc",
                name: evt.tool ?? "replace_in_file",
                arguments: evt.arguments ?? {},
              },
              reason: evt.reason ?? "此操作需要你批准。",
            };
            setPendingApproval((cur) => {
              if (
                cur &&
                ((cur.approval_id && req.approval_id && cur.approval_id === req.approval_id) ||
                  (cur.tool_call?.id && req.tool_call?.id && cur.tool_call.id === req.tool_call.id))
              ) {
                return cur;
              }
              return req;
            });
            setLiveStatus("waiting_approval");
            setTurns((prev) =>
              prev.map((t) =>
                t.trace.run_id === runId
                  ? { ...t, trace: { ...t.trace, status: "waiting_approval" } }
                  : t
              )
            );
            return;
          }

          if (evt.type === "approval_resolved") {
            const resolvedId = evt.approval_id;
            setPendingApproval((cur) =>
              cur && (!resolvedId || !cur.approval_id || cur.approval_id === resolvedId)
                ? null
                : cur
            );
            setLiveStatus("running");
            setTurns((prev) =>
              prev.map((t) =>
                t.trace.run_id === runId
                  ? { ...t, trace: { ...t.trace, status: "running" } }
                  : t
              )
            );
            return;
          }

          if (evt.type === "replay_full") {
            if (evt.trace) {
              upsertTurnData(runId, evt.trace, evt.eval ?? null);
            }
            return;
          }

          if (evt.type === "eval_completed") {
            if (evt.eval) {
              setTurns((prev) =>
                prev.map((t) => (t.trace.run_id === runId ? { ...t, eval: evt.eval ?? null } : t))
              );
            }
            return;
          }

          if (evt.type === "stream_end") {
            setLiveStatus(evt.status ?? "completed");
            setPendingApproval(null);
            setStreamingText("");
            es.close();
            if (eventSourceRef.current === es) eventSourceRef.current = null;
            void fetchRunDetail(runId);
            void fetchProjectSessions(projectId);
            void fetchProjectTree(projectId);
            return;
          }

          if (evt.type === "run_error" || evt.type === "eval_error") {
            showNotice("err", evt.error ?? "运行时发生错误。");
          }
        } catch {
          // Ignore malformed chunk
        }
      };

      es.onerror = () => {
        if (eventSourceRef.current !== es) return;
        // EventSource automatically sends Last-Event-ID. Never re-submit the model request.
        if (es.readyState !== EventSource.CLOSED) {
          showNotice("info", "正在重新连接当前任务…");
          return;
        }
        showNotice("err", "实时连接已断开，请刷新查看已保存的记录。");
        eventSourceRef.current = null;
        setLiveStatus("idle");
        void fetchRunDetail(runId);
      };
    },
    [closeStream, fetchRunDetail, fetchProjectSessions, fetchProjectTree, upsertTurnData, showNotice]
  );

  const startRun = useCallback(
    async (
      promptText: string,
      opts?: {
        permissionOverride?: PermissionMode;
        modeOverride?: WorkbenchMode;
        followUpFromRunId?: string | null;
      }
    ) => {
      if (!isLiveConnected || !selectedProject) {
        showNotice("err", "请先连接服务并打开本地项目。");
        return;
      }
      const trimmed = promptText.trim();
      if (!trimmed || isRunning || loadingSession) return;
      const current = ++view.current;

      const perm = opts?.permissionOverride ?? permissionMode;
      const mode = opts?.modeOverride ?? strategyMode;
      if (mode !== "mock_honest" && !profile?.configured) {
        openModelTab(catalog.profiles.some(p => p.configured) ? "models" : "add");
        return;
      }
      const parentRun = opts?.followUpFromRunId ?? (latestTurn?.trace.run_id ?? null);

      closeStream();
      setStartingRun(true);
      setStreamingText("");
      setLiveTools([]);
      setLiveCompactions([]);
      setLiveParallelSavedMs(0);
      setLiveParallelCount(0);
      setPendingApproval(null);
      setNotice(null);

      try {
        const resp = await fetch(apiUrl("/api/workspace/runs"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-TraceCode-Client": "workbench" },
          body: JSON.stringify({
            model_profile_id: mode === "mock_honest" ? "default" : profileId,
            project_id: selectedProject.project_id,
            prompt: trimmed,
            test_cmd: selectedProject.default_test_cmd || undefined,
            mode,
            permission_mode: perm,
            require_approval: perm === "default",
            goal_judge: goalJudge || undefined,
            follow_up_from_run_id: parentRun || undefined,
            session_id: activeSessionId || undefined,
            client_request_id: createClientRequestId(),
          }),
        });
        if (!resp.ok) {
          throw new Error(await readErrorDetail(resp));
        }
        const started = (await resp.json()) as StartWorkspaceRunResponse;
        if (view.current !== current) return;
        const resolvedSessionId = started.session_id ?? activeSessionId;
        if (resolvedSessionId) setActiveSessionId(resolvedSessionId);

        const placeholder = makePlaceholderTrace(
          started.run_id,
          trimmed,
          mode,
          perm,
          selectedProject.project_id,
          resolvedSessionId ?? null,
          parentRun
        );

        if (profile && mode !== "mock_honest") {
          placeholder.model = profile.model;
          placeholder.model_binding = {profile_id: profile.id, name: profile.name,
            input_rate: profile.input_rate, output_rate: profile.output_rate};
        }
        setTurns((prev) => [
          ...prev.filter((t) => t.trace.run_id !== started.run_id),
          {
            trace: placeholder,
            eval: null,
            user_prompt: trimmed,
            requested_permission_mode: perm,
          },
        ]);
        setLiveRunId(started.run_id);
        setLiveStatus("running");
        setComposerText("");
        attachEventStream(started.run_id, selectedProject.project_id);
        void fetchProjectSessions(selectedProject.project_id);
      } catch (err) {
        if (view.current !== current) return;
        showNotice("err", err instanceof Error ? err.message : String(err));
        setLiveStatus("failed");
      } finally {
        setStartingRun(false);
      }
    },
    [
      isLiveConnected,
      isRunning,
      loadingSession,
      selectedProject,
      profile, profileId, catalog, openModelTab,
      permissionMode,
      strategyMode,
      goalJudge,
      latestTurn,
      activeSessionId,
      closeStream,
      attachEventStream,
      fetchProjectSessions,
      showNotice,
    ]
  );

  const handleStopRun = useCallback(async () => {
    const rid = liveRunIdRef.current;
    if (!rid) return;
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(rid)}/stop`), {
        method: "POST",
      });
      if (!resp.ok) throw new Error(await readErrorDetail(resp));
      showNotice("info", "已请求停止当前任务。");
    } catch (err) {
      showNotice("err", err instanceof Error ? err.message : String(err));
    }
  }, [showNotice]);

  const handleApprovalDecision = useCallback(
    async (approved: boolean, note: string, abortRun: boolean) => {
      const rid = liveRunIdRef.current ?? pendingApproval?.run_id;
      if (!rid) return;
      const approvalId = pendingApproval?.approval_id;
      setSubmittingApproval(true);
      try {
        const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(rid)}/approve`), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            approved,
            note,
            abort_run: abortRun,
            approval_id: approvalId,
          }),
        });
        if (!resp.ok) throw new Error(await readErrorDetail(resp));
        setPendingApproval((cur) =>
          cur && (!approvalId || !cur.approval_id || cur.approval_id === approvalId) ? null : cur
        );
      } catch (err) {
        showNotice("err", err instanceof Error ? err.message : String(err));
      } finally {
        setSubmittingApproval(false);
      }
    },
    [pendingApproval, showNotice]
  );

  const handleNewThread = useCallback(() => {
    view.current++;
    setLoadingSession(false);
    if (window.innerWidth < 820) setRailOpen(false);
    setApplyRequestNonce(0);
    closeStream();
    setActiveSessionId(null);
    setTurns([]);
    setLiveRunId(null);
    setLiveStatus("idle");
    setStreamingText("");
    setLiveTools([]);
    setLiveCompactions([]);
    setLiveParallelSavedMs(0);
    setLiveParallelCount(0);
    setPendingApproval(null);
    setComposerText("");
    setNotice(null);
  }, [closeStream]);

  const handleSelectSession = useCallback(
    async (session: SessionSummary) => {
      const current = ++view.current;
      if (window.innerWidth < 820) setRailOpen(false);
      setTurns([]);
      setApplyRequestNonce(0);
      closeStream();
      setActiveSessionId(session.session_id);
      setLiveRunId(null);
      setLiveStatus("idle");
      setStreamingText("");
      setLiveTools([]);
      setLiveCompactions([]);
      setLiveParallelSavedMs(0);
      setLiveParallelCount(0);
      setPendingApproval(null);
      setLoadingSession(true);
      setNotice(null);
      try {
        const resp = await fetch(
          apiUrl(`/api/sessions/${encodeURIComponent(session.session_id)}/turns`)
        );
        if (!resp.ok) throw new Error(await readErrorDetail(resp));
        const data = (await resp.json()) as RunTurn[];
        if (current !== view.current) return;
        if (Array.isArray(data)) {
          setTurns(data);
          const last = data[data.length - 1];
          if (last?.trace.model_binding) setProfileId(last.trace.model_binding.profile_id);
          if (
            last &&
            (last.trace.status === "running" || last.trace.status === "waiting_approval") &&
            selectedProjectId
          ) {
            setLiveRunId(last.trace.run_id);
            setLiveStatus(last.trace.status);
            attachEventStream(last.trace.run_id, selectedProjectId);
          }
        }
      } catch (err) {
        showNotice("err", `加载对话失败， ${err instanceof Error ? err.message : String(err)}`);
      } finally {
        if (current === view.current) setLoadingSession(false);
      }
    },
    [closeStream, selectedProjectId, attachEventStream, showNotice]
  );

  const handleCompactRun = useCallback(async () => {
    if (!activeTrace || !isLiveConnected) return;
    setCompactBusy(true);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(activeTrace.run_id)}/compact`), {
        method: "POST",
      });
      if (!resp.ok) throw new Error(await readErrorDetail(resp));
      const data = (await resp.json()) as CompactResponse;
      const pct =
        data.chars_before > 0
          ? formatPct(Math.max(0, (data.chars_before - data.chars_after) / data.chars_before), 1)
          : "0%";
      showNotice(
        "info",
        `已压缩（${data.level}） ${formatInt(data.chars_before)} → ${formatInt(
          data.chars_after
        )} 字符（减少 ${pct}）`
      );
      await fetchRunDetail(activeTrace.run_id);
    } catch (err) {
      showNotice("err", `压缩失败， ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setCompactBusy(false);
    }
  }, [activeTrace, isLiveConnected, fetchRunDetail, showNotice]);

  const handleSlashCommand = useCallback(
    (cmd: SlashCommandDef) => {
      setComposerText("");
      switch (cmd.command) {
        case "/plan":
          setPermissionMode("plan_readonly");
          showNotice("info", "已切换到只读规划模式。");
          break;
        case "/compact":
          void handleCompactRun();
          break;
        case "/diff":
          setInspectorOpen(true);
          setInspectorTab("changes");
          break;
        case "/cost":
          setInspectorOpen(true);
          setInspectorTab("checks");
          break;
        case "/test":
          void startRun("请运行项目测试并汇总 pytest 实际退出码和失败原因。");
          break;
        case "/apply":
          setInspectorOpen(true);
          setInspectorTab("changes");
          setApplyRequestNonce((n) => n + 1);
          break;
        case "/rollback":
          setInspectorOpen(true);
          setInspectorTab("changes");
          showNotice("info", "请检查补丁，选择「回滚」恢复备份。");
          break;
        case "/clear":
          handleNewThread();
          break;
        case "/explore":
          setStrategyMode("explore");
          showNotice("info", "已切换到子代理探索模式。");
          break;
        case "/goal":
          setGoalJudge((v) => {
            const next = !v;
            showNotice("info", `目标检查已${next ? "开启" : "关闭"}。`);
            return next;
          });
          break;
      }
    },
    [handleCompactRun, handleNewThread, startRun, showNotice]
  );

  // Composer telemetry from active turn
  const composerTelemetry = useMemo(() => {
    if (!activeTrace) return { contextChars: 0, totalTokens: 0, cacheHitRate: null as number | null };
    const steps = activeTrace.steps || [];
    const lastStep = steps.length > 0 ? steps[steps.length - 1] : null;
    const promptTokens = activeTrace.total_usage?.prompt_tokens ?? 0;
    const cached =
      activeTrace.total_usage?.cached_prompt_tokens ?? activeEval?.cached_prompt_tokens ?? 0;
    return {
      contextChars: lastStep?.context_chars ?? 0,
      totalTokens: activeTrace.total_usage?.total_tokens ?? activeEval?.total_tokens ?? 0,
      cacheHitRate: computeCacheHitRate(cached, promptTokens),
    };
  }, [activeTrace, activeEval]);

  const activeSessionTitle = useMemo(() => {
    if (activeSessionId) {
      const match = sessions.find((s) => s.session_id === activeSessionId);
      if (match?.title) return match.title;
    }
    if (latestTurn) {
      return latestTurn.user_prompt ?? latestTurn.trace.prompt ?? latestTurn.trace.task_id;
    }
    return "新建会话";
  }, [activeSessionId, sessions, latestTurn]);

  const [folderMenu, setFolderMenu] = useState(false);
  const folderPicker = useRef<HTMLDivElement>(null);
  const pendingStarter = useRef<StarterCard | null>(null);
  const chooseProject = (projectId: string) => {
    setFolderMenu(false);
    if (window.innerWidth < 820) setRailOpen(false);
    if (projectId !== selectedProjectId) {
      setSelectedProjectId(projectId);
      handleNewThread();
    }
  };
  const startDraft = (card: StarterCard) => {
    setComposerText(card.prompt);
    setPermissionMode(card.permissionMode);
    setStrategyMode(card.mode);
    requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>(".composer-textarea")?.focus());
  };
  useEffect(() => {
    if (!folderMenu) return;
    const dismiss = (e: PointerEvent) => {
      if (!folderPicker.current?.contains(e.target as Node)) setFolderMenu(false);
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFolderMenu(false);
    };
    window.addEventListener("pointerdown", dismiss);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("pointerdown", dismiss);
      window.removeEventListener("keydown", escape);
    };
  }, [folderMenu]);
  const welcome = !loadingSession && turns.length === 0;
  return (
    <div className="wb-shell">
      {(railOpen || inspectorOpen) && (
        <button className={"panel-shade" + (inspectorOpen ? " inspecting" : "")} type="button"
          aria-label="收起面板" onClick={() => {
            if (window.innerWidth < 820) setRailOpen(false);
            setInspectorOpen(false);
            setApplyRequestNonce(0);
          }} />
      )}
      {railOpen && (
        <LeftRail
          projects={projects}
          selectedProject={selectedProject}
          gitBranch={gitBranch}
          isGit={isGit}
          sessions={sessions}
          activeSessionId={activeSessionId}
          activeRunId={activeTrace?.run_id ?? null}
          health={health}
          isLiveConnected={isLiveConnected}
          onSelectProject={chooseProject}
          filesOpen={inspectorOpen && inspectorTab === "files"}
          onFiles={() => {
            if (window.innerWidth < 820) setRailOpen(false);
            setInspectorTab("files");
            setInspectorOpen(true);
          }}
          onCode={() => {
            if (window.innerWidth < 820) setRailOpen(false);
            setInspectorOpen(false);
            setApplyRequestNonce(0);
          }}
          onOpenFolder={() => setOpenFolderOpen(true)}
          onModels={() => openModelTab("compare")}
          onNewThread={handleNewThread}
          onSelectSession={(sess) => void handleSelectSession(sess)}
          onCollapse={() => setRailOpen(false)}
        />
      )}

      {/* CENTER CONVERSATION COLUMN */}
      <main className={welcome ? "wb-center is-welcome" : "wb-center"}>
        <header className="wb-topbar">
          <div className="wb-topbar-left">
            {!railOpen && (
              <button
                type="button"
                className="icon-btn"
                onClick={() => { if (window.innerWidth < 820) setInspectorOpen(false); setRailOpen(true); }}
                title="展开侧栏"
                aria-label="展开侧栏"
              >
                <PanelLeftOpen size={16} />
              </button>
            )}
            {!welcome && <div className="wb-breadcrumb">
              <span className="wb-crumb-title truncate" title={activeSessionTitle}>{activeSessionTitle}</span>
            </div>}
          </div>

          <div className="wb-topbar-right">
            {probeFailed && (
              <button type="button" className="model-chip" onClick={() => retryProbe(n => n + 1)}>
                重新连接
              </button>
            )}
            {!inspectorOpen && (
              <button
                type="button"
                className="icon-btn inspector-trigger"
                onClick={() => { if (!activeTrace) setInspectorTab("files"); setInspectorOpen(true); }}
                title="打开工作区"
                aria-label="打开工作区"
              >
                <PanelRightOpen size={16} />
                <span>{activeTrace?.modified_files?.length ? "变更 (" + activeTrace.modified_files.length + ")" : ""}</span>
              </button>
            )}
          </div>
        </header>

        {notice && (
          <div className={`wb-toast ${notice.kind}`}>
            <AlertCircle size={14} />
            <span className="wb-toast-text">{notice.text}</span>
            <button
              type="button"
              className="icon-btn-sm"
              onClick={() => setNotice(null)}
              aria-label="关闭提示"
            >
              <X size={13} />
            </button>
          </div>
        )}

        <div className="wb-stream-scroll">
          <div className="wb-stream-inner">
            {loadingSession ? (
              <div className="welcome-empty">
                <p className="muted-sm">正在加载对话…</p>
              </div>
            ) : turns.length === 0 ? null : (
              <div className="turns-stack">
                {turns.map((turn, idx) => {
                  const isLiveTurn = Boolean(liveRunId && turn.trace.run_id === liveRunId);
                  const isLatestTurn = idx === turns.length - 1;
                  return (
                    <TurnView
                      key={turn.trace.run_id}
                      turn={turn}
                      isLiveTurn={isLiveTurn}
                      isLatestTurn={isLatestTurn}
                      streamingText={isLiveTurn ? streamingText : ""}
                      liveTools={isLiveTurn ? liveTools : []}
                      liveCompactions={isLiveTurn ? liveCompactions : []}
                      liveParallelSavedMs={isLiveTurn ? liveParallelSavedMs : 0}
                      liveParallelCount={isLiveTurn ? liveParallelCount : 0}
                      isRunning={isLiveTurn && isRunning}
                      onExecutePlan={(permMode) => {
                        setPermissionMode(permMode);
                        void startRun(
                          "按上一轮已批准的计划执行，尽量减少改动，并运行测试验证结果。",
                          {
                            permissionOverride: permMode,
                            followUpFromRunId: turn.trace.run_id,
                          }
                        );
                      }}
                      onRefinePlan={() => {
                        setPermissionMode("plan_readonly");
                        setComposerText("请调整计划，");
                      }}
                    />
                  );
                })}
                <div ref={streamBottomRef} />
              </div>
            )}
          </div>
        </div>

        {/* FLOATING HITL APPROVAL CARD + COMPOSER */}
        <div className="wb-composer-dock">
          <div className="wb-composer-inner">
            {welcome && <TraceMark />}
            {pendingApproval && liveStatus === "waiting_approval" && (
              <ApprovalCard
                approval={pendingApproval}
                submitting={submittingApproval}
                onApprove={() => void handleApprovalDecision(true, "", false)}
                onReject={(note) => void handleApprovalDecision(false, note, false)}
                onAbort={() => void handleApprovalDecision(false, "用户已停止任务", true)}
              />
            )}

            <Composer
              starters={STARTER_CARDS}
              onStarter={card => {
                const choice = STARTER_CARDS.find(c => c.id === card);
                if (!choice) return;
                if (selectedProject) startDraft(choice);
                else { pendingStarter.current = choice; setOpenFolderOpen(true); }
              }}
              profile={profile}
              profiles={catalog.profiles}
              onSelectProfile={chooseProfile}
              onManage={openModelTab}
              welcome={welcome}
              value={composerText}
              onChange={setComposerText}
              onSend={() => void startRun(composerText)}
              onStop={() => void handleStopRun()}
              onSlashCommand={handleSlashCommand}
              permissionMode={permissionMode}
              onChangePermission={setPermissionMode}
              strategyMode={strategyMode}
              onChangeStrategy={setStrategyMode}
              goalJudge={goalJudge}
              onToggleGoalJudge={() => setGoalJudge((v) => !v)}
              disabled={!isLiveConnected || !selectedProject || loadingSession}
              isRunning={isRunning}
              hasActiveRun={Boolean(activeTrace)}
              contextChars={composerTelemetry.contextChars}
              totalTokens={composerTelemetry.totalTokens}
              cacheHitRate={composerTelemetry.cacheHitRate}
              placeholder={
                !isLiveConnected
                  ? probeFailed
                    ? "本地服务不可用，请检查服务并重新连接。"
                    : "正在连接本地服务…"
                  : !selectedProject
                    ? "选择下方的文件夹，开始编程"
                    : "描述任务或提出问题，输入 / 查看命令"
              }
            />
            <div className="workspace-context">
              <span className="environment-label" title={health?.sandbox_backend}>
                <Monitor size={15}/>本地
              </span>
              <div className="folder-picker" ref={folderPicker}>
                <button className="context-project" aria-expanded={folderMenu} title={selectedProject?.root_path ?? "选择项目文件夹"}
                  onClick={() => projects.length ? setFolderMenu(v => !v) : setOpenFolderOpen(true)}>
                  <FolderOpen size={15}/><span className="truncate">{selectedProject?.name ?? "选择文件夹"}</span><ChevronDown size={13}/>
                </button>
                {folderMenu && <div className="folder-list">
                  {projects.map(p => <button key={p.project_id} title={p.root_path} onClick={() => chooseProject(p.project_id)}>
                    <FolderOpen size={15}/><span className="truncate">{p.name}</span>
                    {p.project_id === selectedProjectId && <Check size={14}/>}
                  </button>)}
                  <button onClick={() => {setFolderMenu(false); setOpenFolderOpen(true);}}>
                    <FolderPlus size={15}/>打开本地文件夹
                  </button>
                </div>}
              </div>
              {gitBranch && isGit && <span className="context-branch" title={gitBranch}>
                <GitBranch size={14}/><span className="truncate">{gitBranch}</span>
              </span>}
              <span className="context-isolation" title="修改先写入工作副本，应用补丁后才会更新本地项目">
                <ShieldCheck size={15}/>隔离工作区
              </span>
            </div>
          </div>
        </div>
      </main>

      {inspectorOpen && (
        <InspectorDrawer
          tab={inspectorTab}
          onTabChange={setInspectorTab}
          key={selectedProjectId + ":" + activeTrace?.run_id}
          onClose={() => { setInspectorOpen(false); setApplyRequestNonce(0); }}
          project={selectedProject}
          trace={activeTrace}
          evalResult={activeEval}
          treeEntries={treeEntries}
          treeLoading={treeLoading}
          onRefreshTree={() => {
            if (selectedProjectId) void fetchProjectTree(selectedProjectId);
          }}
          onCompactRun={handleCompactRun}
          compactBusy={compactBusy}
          applyRequestNonce={applyRequestNonce}
          rates={activeTrace?.model_binding
            ? (activeTrace.model_binding.input_rate != null && activeTrace.model_binding.output_rate != null
              ? {input: activeTrace.model_binding.input_rate, output: activeTrace.model_binding.output_rate}
              : undefined)
            : (activeTrace?.model === health?.model ? health?.estimated_cny_per_million : undefined)}
          isLiveConnected={isLiveConnected}
        />
      )}

      {modelTab && <ModelDialog tab={modelTab} catalog={catalog} selected={profileId} onSelect={chooseProfile}
        onChange={setCatalog} onClose={() => setModelTab(null)} />}

      <OpenFolderModal
        open={openFolderOpen}
        onClose={() => { pendingStarter.current = null; setOpenFolderOpen(false); }}
        onCreated={(proj) => {
          setProjects((prev) => [proj, ...prev.filter((p) => p.project_id !== proj.project_id)]);
          setSelectedProjectId(proj.project_id);
          handleNewThread();
          if (pendingStarter.current) startDraft(pendingStarter.current);
          showNotice("info", `已打开项目「${proj.name}」。`);
        }}
      />
    </div>
  );
}
