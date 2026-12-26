import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Bug,
  Compass,
  FlaskConical,
  GitBranch,
  PanelLeftOpen,
  PanelRightOpen,
  ArrowUpRight,
  Wand2,
  X,
} from "lucide-react";
import { ApprovalCard } from "./components/ApprovalCard";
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
    title: "Fix a failing test",
    subtitle: "Trace the failure and verify a minimal fix.",
    prompt: "Find the failing behavior in this repository, fix the root cause with minimal changes, and verify with tests.",
    permissionMode: "accept_edits",
    mode: "auto",
    icon: Bug,
  },
  {
    id: "plan-arch",
    title: "Plan a change",
    subtitle: "Map the code and outline the steps.",
    prompt: "Explore the codebase architecture in read-only mode and propose a concrete, low-risk implementation plan for the next improvement.",
    permissionMode: "plan_readonly",
    mode: "explore",
    icon: Compass,
  },
  {
    id: "edge-tests",
    title: "Review edge cases",
    subtitle: "Find boundary conditions the tests miss.",
    prompt: "Review the code for untested edge cases and error paths. Give specific input, expected output and relevant file locations without editing.",
    permissionMode: "plan_readonly",
    mode: "text",
    icon: FlaskConical,
  },
  {
    id: "refactor-explain",
    title: "Simplify a function",
    subtitle: "Refactor one hotspot and explain the diff.",
    prompt: "Inspect the main module structure using AST analysis, identify one high-value simplification, refactor carefully, and explain the trade-off.",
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
      if (e.key === "Escape" && !openFolderOpen && !e.isComposing) {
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
  }, [openFolderOpen]);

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

  // Health probe with 10x cold-start retries
  useEffect(() => {
    let cancelled = false;
    void probeHealthWithRetries(() => cancelled, 10).then((data) => {
      if (cancelled) return;
      if (data) {
        setHealth(data);
        setIsLiveConnected(true);
      } else {
        setIsLiveConnected(false);
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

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
      setTreeEntries([]);
      setGitBranch(null);
      setIsGit(false);
    } finally {
      setTreeLoading(false);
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
              reason: evt.reason ?? "Tool execution requires approval.",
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
            showNotice("err", evt.error ?? "Backend run encountered an error.");
          }
        } catch {
          // Ignore malformed chunk
        }
      };

      es.onerror = () => {
        if (eventSourceRef.current !== es) return;
        // EventSource automatically sends Last-Event-ID. Never re-submit the model request.
        if (es.readyState !== EventSource.CLOSED) {
          showNotice("info", "Reconnecting to the live run…");
          return;
        }
        showNotice("err", "The stream closed. Refresh to check the saved run.");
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
        showNotice("err", "Open a local project folder after connecting to the backend.");
        return;
      }
      const trimmed = promptText.trim();
      if (!trimmed || isRunning || loadingSession) return;
      const current = ++view.current;

      const perm = opts?.permissionOverride ?? permissionMode;
      const mode = opts?.modeOverride ?? strategyMode;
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
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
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
      showNotice("info", "Stop requested for active run.");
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
        showNotice("err", `Failed to load thread: ${err instanceof Error ? err.message : String(err)}`);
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
        `Compacted (${data.level}): ${formatInt(data.chars_before)} → ${formatInt(
          data.chars_after
        )} chars (-${pct})`
      );
      await fetchRunDetail(activeTrace.run_id);
    } catch (err) {
      showNotice("err", `Compact failed: ${err instanceof Error ? err.message : String(err)}`);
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
          showNotice("info", "Switched to Plan mode (read-only exploration).");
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
          void startRun("Run the project test suite and report real pytest exit codes and failures.");
          break;
        case "/apply":
          setInspectorOpen(true);
          setInspectorTab("changes");
          setApplyRequestNonce((n) => n + 1);
          break;
        case "/rollback":
          setInspectorOpen(true);
          setInspectorTab("changes");
          showNotice("info", "Review the patch, then choose Rollback to restore the backup.");
          break;
        case "/clear":
          handleNewThread();
          break;
        case "/explore":
          setStrategyMode("explore");
          showNotice("info", "Switched strategy to Explore Subagent.");
          break;
        case "/goal":
          setGoalJudge((v) => {
            const next = !v;
            showNotice("info", `/goal judge rubric evaluation ${next ? "enabled" : "disabled"}.`);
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
    return "New Thread";
  }, [activeSessionId, sessions, latestTurn]);

  return (
    <div className="wb-shell">
      {(railOpen || inspectorOpen) && (
        <button className={"panel-shade" + (inspectorOpen ? " inspecting" : "")} type="button"
          aria-label="Dismiss panel" onClick={() => {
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
          onSelectProject={(projectId) => {
            if (projectId !== selectedProjectId) {
              setSelectedProjectId(projectId);
              handleNewThread();
            }
          }}
          onOpenFolder={() => setOpenFolderOpen(true)}
          onNewThread={handleNewThread}
          onSelectSession={(sess) => void handleSelectSession(sess)}
          onCollapse={() => setRailOpen(false)}
        />
      )}

      {/* CENTER CONVERSATION COLUMN */}
      <main className="wb-center">
        <header className="wb-topbar">
          <div className="wb-topbar-left">
            {!railOpen && (
              <button
                type="button"
                className="icon-btn"
                onClick={() => { if (window.innerWidth < 820) setInspectorOpen(false); setRailOpen(true); }}
                title="Open sidebar"
                aria-label="Open sidebar"
              >
                <PanelLeftOpen size={16} />
              </button>
            )}
            <div className="wb-breadcrumb">
              <span className="wb-crumb-proj">{selectedProject?.name ?? "TraceCode"}</span>
              {isGit && gitBranch && (
                <span className="git-branch-chip mono">
                  <GitBranch size={10} />
                  {gitBranch}
                </span>
              )}
              <span className="wb-crumb-sep">/</span>
              <span className="wb-crumb-title truncate">{activeSessionTitle}</span>
            </div>
          </div>

          <div className="wb-topbar-right">
            {health?.model && (
              <span className="model-chip mono" title="Active LLM model">
                {health.model}
              </span>
            )}
            {!inspectorOpen && (
              <button
                type="button"
                className="icon-btn inspector-trigger"
                onClick={() => setInspectorOpen(true)}
                title="Open workspace inspector"
                aria-label="Open workspace inspector"
              >
                <PanelRightOpen size={16} />
                <span>{activeTrace?.modified_files?.length ? "Changes (" + activeTrace.modified_files.length + ")" : "Inspector"}</span>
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
              aria-label="Dismiss"
            >
              <X size={13} />
            </button>
          </div>
        )}

        <div className="wb-stream-scroll">
          <div className="wb-stream-inner">
            {loadingSession ? (
              <div className="welcome-empty">
                <p className="muted-sm">Loading conversation turns…</p>
              </div>
            ) : turns.length === 0 ? (
              <section className="welcome-empty">
                <svg className="welcome-mark" viewBox="0 0 48 48" aria-hidden="true" fill="none"
                  stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M17 12 5 24l12 12M31 12l12 12-12 12M28 6l-8 36" />
                </svg>
                <h1 className="welcome-heading">
                  What are we building in {selectedProject?.name ?? "your repo"}?
                </h1>
                <p className="welcome-sub">
                  {selectedProject ? "Review changes in a separate copy before applying them to your project." : "Choose a local project to start a thread."}
                </p>

                {!selectedProject && isLiveConnected && (
                  <button
                    type="button"
                    className="btn-primary-terra"
                    style={{ marginBottom: 24 }}
                    onClick={() => setOpenFolderOpen(true)}
                  >
                    Open Local Folder
                  </button>
                )}

                <div className="starter-grid">
                  {STARTER_CARDS.map((card) => {
                    const Icon = card.icon;
                    return (
                      <button
                        key={card.id}
                        type="button"
                        className="starter-card"
                        onClick={() => {
                          setPermissionMode(card.permissionMode);
                          setStrategyMode(card.mode);
                          setComposerText(card.prompt);
                        }}
                      >
                        <div className="starter-card-icon">
                          <Icon size={15} />
                        </div>
                        <div className="starter-card-title">{card.title}</div>
                        <ArrowUpRight size={14} className="starter-arrow" />
                        <div className="starter-card-sub">{card.subtitle}</div>
                      </button>
                    );
                  })}
                </div>
              </section>
            ) : (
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
                          "Execute the approved plan from the previous turn with minimal, verified changes and run tests.",
                          {
                            permissionOverride: permMode,
                            followUpFromRunId: turn.trace.run_id,
                          }
                        );
                      }}
                      onRefinePlan={() => {
                        setPermissionMode("plan_readonly");
                        setComposerText("Refine the plan: ");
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
            {pendingApproval && liveStatus === "waiting_approval" && (
              <ApprovalCard
                approval={pendingApproval}
                submitting={submittingApproval}
                onApprove={() => void handleApprovalDecision(true, "", false)}
                onReject={(note) => void handleApprovalDecision(false, note, false)}
                onAbort={() => void handleApprovalDecision(false, "Aborted by user", true)}
              />
            )}

            <Composer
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
                  ? "Connecting to local TraceCode backend (127.0.0.1:8799)…"
                  : !selectedProject
                    ? "Open a local folder from the left sidebar to begin…"
                    : "Ask TraceCode to explore, plan, edit, or verify… (Type / for commands)"
              }
            />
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
          rates={health?.estimated_cny_per_million}
          isLiveConnected={isLiveConnected}
        />
      )}

      <OpenFolderModal
        open={openFolderOpen}
        onClose={() => setOpenFolderOpen(false)}
        onCreated={(proj) => {
          setProjects((prev) => [proj, ...prev.filter((p) => p.project_id !== proj.project_id)]);
          setSelectedProjectId(proj.project_id);
          handleNewThread();
          showNotice("info", `Opened folder "${proj.name}".`);
        }}
      />
    </div>
  );
}
