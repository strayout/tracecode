import { useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Archive,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  FileCode2,
  FileDiff,
  Folder,
  FolderOpen,
  FolderTree,
  Loader2,
  PanelRightClose,
  RotateCcw,
  Search,
  Sparkles,
  Terminal,
  Undo2,
  X,
  XCircle,
} from "lucide-react";
import type {
  ApplyPreviewResponse,
  ArtifactSummary,
  EvalResult,
  InspectorTab,
  LocalProject,
  ProjectFileResponse,
  ProjectTreeEntry,
  RunTrace,
} from "../types";
import { apiUrl, readErrorDetail } from "../utils/api";
import {
  compactionLabel,
  computeCacheHitRate,
  downloadTextFile,
  formatBytes,
  formatCny,
  formatInt,
  formatMs,
  formatPct,
  parsePytestOutcome,
  parseUnifiedDiff,
} from "../utils/format";
import { DiffViewer } from "./DiffViewer";
import { PatchVerification } from "./PatchVerification";

interface InspectorDrawerProps {
  tab: InspectorTab;
  onTabChange: (tab: InspectorTab) => void;
  onClose: () => void;
  project: LocalProject | null;
  trace: RunTrace | null;
  evalResult: EvalResult | null;
  treeEntries: ProjectTreeEntry[];
  treeLoading: boolean;
  onRefreshTree: () => void;
  onCompactRun: () => Promise<void>;
  compactBusy: boolean;
  applyRequestNonce: number;
  rates?: { input: number; output: number };
  isLiveConnected: boolean;
}

interface TreeNode {
  name: string;
  path: string;
  type: "file" | "dir";
  size_bytes?: number;
  children: TreeNode[];
}

function buildTree(entries: ProjectTreeEntry[]): TreeNode[] {
  const root: TreeNode[] = [];
  const dirMap = new Map<string, TreeNode>();

  const ensureDir = (dirPath: string): TreeNode => {
    const existing = dirMap.get(dirPath);
    if (existing) return existing;
    const parts = dirPath.split("/");
    const name = parts[parts.length - 1];
    const node: TreeNode = { name, path: dirPath, type: "dir", children: [] };
    dirMap.set(dirPath, node);
    if (parts.length === 1) {
      root.push(node);
    } else {
      const parent = ensureDir(parts.slice(0, -1).join("/"));
      parent.children.push(node);
    }
    return node;
  };

  for (const entry of entries) {
    const normalized = entry.path.replace(/\\/g, "/").replace(/^\/+/, "");
    if (!normalized) continue;
    if (entry.type === "dir") {
      ensureDir(normalized);
    } else {
      const parts = normalized.split("/");
      const fileNode: TreeNode = {
        name: parts[parts.length - 1],
        path: normalized,
        type: "file",
        size_bytes: entry.size_bytes,
        children: [],
      };
      if (parts.length === 1) {
        root.push(fileNode);
      } else {
        const parent = ensureDir(parts.slice(0, -1).join("/"));
        parent.children.push(fileNode);
      }
    }
  }

  const sortNodes = (nodes: TreeNode[]) => {
    nodes.sort((a, b) => {
      if (a.type !== b.type) return a.type === "dir" ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
    for (const n of nodes) {
      if (n.children.length > 0) sortNodes(n.children);
    }
  };
  sortNodes(root);
  return root;
}

export function InspectorDrawer({
  tab,
  onTabChange,
  onClose,
  project,
  trace,
  evalResult,
  treeEntries,
  treeLoading,
  onRefreshTree,
  onCompactRun,
  compactBusy,
  applyRequestNonce,
  rates,
  isLiveConnected,
}: InspectorDrawerProps) {
  // Apply / Rollback state
  const [applyPreview, setApplyPreview] = useState<ApplyPreviewResponse | null>(null);
  const [applyBusy, setApplyBusy] = useState(false);
  const [applyBanner, setApplyBanner] = useState<{
    kind: "ok" | "conflict" | "err";
    title: string;
    detail: string;
  } | null>(null);

  // Files viewer state
  const [treeFilter, setTreeFilter] = useState("");
  const [expandedDirs, setExpandedDirs] = useState<Set<string>>(() => new Set());
  const [selectedFilePath, setSelectedFilePath] = useState<string | null>(null);
  const [fileSlice, setFileSlice] = useState<ProjectFileResponse | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  // Artifacts state
  const [artifacts, setArtifacts] = useState<ArtifactSummary[]>([]);
  const [activeArtifact, setActiveArtifact] = useState<{
    id: string;
    content: string;
    rangeLabel?: string;
  } | null>(null);
  const [artifactLoading, setArtifactLoading] = useState(false);

  // Reset apply preview & artifacts when active run changes
  useEffect(() => {
    setApplyPreview(null);
    setApplyBanner(null);
    setActiveArtifact(null);

    if (!isLiveConnected || !trace?.run_id) {
      setArtifacts([]);
      return;
    }

    let cancelled = false;
    fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/artifacts`))
      .then((r) => (r.ok ? r.json() : []))
      .then((list) => {
        if (!cancelled && Array.isArray(list)) setArtifacts(list as ArtifactSummary[]);
      })
      .catch(() => {
        if (!cancelled) setArtifacts([]);
      });

    return () => {
      cancelled = true;
    };
  }, [isLiveConnected, trace?.run_id, trace?.status]);

  // Reset selected file when project changes
  useEffect(() => {
    setSelectedFilePath(null);
    setFileSlice(null);
    setFileError(null);
    setExpandedDirs(new Set());
  }, [project?.project_id]);

  // Trigger apply preview when requested via /apply slash command
  useEffect(() => {
    if (applyRequestNonce > 0 && trace?.run_id && isLiveConnected) {
      void handlePreviewApply();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applyRequestNonce]);

  const diffSections = useMemo(
    () => parseUnifiedDiff(trace?.patch_diff ?? ""),
    [trace?.patch_diff]
  );

  const totalAdditions = diffSections.reduce((acc, s) => acc + s.additions, 0);
  const totalDeletions = diffSections.reduce((acc, s) => acc + s.deletions, 0);

  const filteredEntries = useMemo(() => {
    const q = treeFilter.trim().toLowerCase();
    if (!q) return treeEntries;
    return treeEntries.filter((e) => e.path.toLowerCase().includes(q));
  }, [treeEntries, treeFilter]);

  const treeRoots = useMemo(() => buildTree(filteredEntries), [filteredEntries]);

  const costStats = useMemo(() => {
    if (!trace) return null;
    const steps = trace.steps || [];
    const sum = (fn: (s: (typeof steps)[number]) => number) =>
      steps.reduce((acc, s) => acc + fn(s), 0);

    const llmMs = trace.total_llm_ms ?? sum((s) => s.llm_ms ?? 0);
    const toolMs = trace.total_tool_exec_ms ?? sum((s) => s.tool_exec_ms ?? 0);
    const waitMs = trace.total_approval_wait_ms ?? sum((s) => s.approval_wait_ms ?? 0);
    const totalMs = llmMs + toolMs + waitMs;

    const promptTokens = trace.total_usage?.prompt_tokens ?? 0;
    const cachedTokens =
      trace.total_usage?.cached_prompt_tokens ?? evalResult?.cached_prompt_tokens ?? 0;
    const cacheRate = computeCacheHitRate(cachedTokens, promptTokens);

    const compactions: Array<{ step: number; level: string; before: number; after: number }> = [];
    const testRuns: Array<{ step: number; target: string; output: string; outcome: ReturnType<typeof parsePytestOutcome> }> = [];

    for (const s of steps) {
      if (s.compactions) {
        for (const c of s.compactions) {
          compactions.push({
            step: s.step_index,
            level: c.level,
            before: c.chars_before,
            after: c.chars_after,
          });
        }
      }
      s.tool_calls.forEach((tc, i) => {
        if (tc.name === "run_tests" || tc.name === "pytest") {
          const res = s.tool_results.find((r) => r.tool_call_id === tc.id) ?? s.tool_results[i];
          const out = res ? (res.ok ? res.output : res.error || res.output) : "";
          testRuns.push({
            step: s.step_index,
            target: String(tc.arguments?.target ?? "(default suite)"),
            output: out,
            outcome: parsePytestOutcome(out),
          });
        }
      });
    }

    return {
      llmMs,
      toolMs,
      waitMs,
      totalMs,
      promptTokens,
      completionTokens: trace.total_usage?.completion_tokens ?? 0,
      totalTokens: trace.total_usage?.total_tokens ?? evalResult?.total_tokens ?? 0,
      cachedTokens,
      cacheRate,
      compactions,
      testRuns,
      costCny: evalResult?.estimated_cost_cny ??
        (trace.model?.startsWith("mock") ? 0 : rates && trace.total_usage
          ? (rates.input * promptTokens + rates.output * trace.total_usage.completion_tokens) / 1e6
          : null),
    };
  }, [trace, evalResult, rates]);

  const handlePreviewApply = async () => {
    if (!trace || !isLiveConnected) return;
    setApplyBusy(true);
    setApplyBanner(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/apply-preview`));
      if (resp.status === 409) {
        const detail = await readErrorDetail(resp);
        setApplyBanner({
          kind: "conflict",
          title: "SHA-256 Conflict Detected (HTTP 409)",
          detail,
        });
        return;
      }
      if (!resp.ok) throw new Error(await readErrorDetail(resp));
      const data = (await resp.json()) as ApplyPreviewResponse;
      setApplyPreview(data);
      if (!data.applicable) {
        setApplyBanner({
          kind: "conflict",
          title: "Patch cannot be cleanly applied",
          detail: data.error || "Target repository state does not match patch baseline.",
        });
      }
    } catch (err) {
      setApplyBanner({
        kind: "err",
        title: "Preview failed",
        detail: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setApplyBusy(false);
    }
  };

  const handleApply = async () => {
    if (!trace || !isLiveConnected) return;
    setApplyBusy(true);
    setApplyBanner(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/apply`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (resp.status === 409) {
        const detail = await readErrorDetail(resp);
        setApplyBanner({
          kind: "conflict",
          title: "SHA-256 Conflict — Apply Blocked (HTTP 409)",
          detail,
        });
        return;
      }
      if (!resp.ok) throw new Error(await readErrorDetail(resp));
      const data = (await resp.json()) as {
        modified_files?: string[];
        created_files?: string[];
        deleted_files?: string[];
      };
      setApplyPreview(null);
      const count =
        (data.modified_files?.length ?? 0) +
        (data.created_files?.length ?? 0) +
        (data.deleted_files?.length ?? 0);
      setApplyBanner({
        kind: "ok",
        title: "Applied to project",
        detail: `Safely updated ${count} file(s) with byte-exact backup ready for rollback.`,
      });
      onRefreshTree();
    } catch (err) {
      setApplyBanner({
        kind: "err",
        title: "Apply failed",
        detail: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setApplyBusy(false);
    }
  };

  const handleRollback = async () => {
    if (!trace || !isLiveConnected) return;
    setApplyBusy(true);
    setApplyBanner(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/rollback`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (resp.status === 409) {
        const detail = await readErrorDetail(resp);
        setApplyBanner({
          kind: "conflict",
          title: "SHA-256 Conflict — Rollback Blocked (HTTP 409)",
          detail,
        });
        return;
      }
      if (!resp.ok) throw new Error(await readErrorDetail(resp));
      const data = (await resp.json()) as {
        restored_files?: string[];
        removed_files?: string[];
      };
      setApplyPreview(null);
      setApplyBanner({
        kind: "ok",
        title: "Rolled back cleanly",
        detail: `Restored ${data.restored_files?.length ?? 0} file(s), removed ${
          data.removed_files?.length ?? 0
        } created file(s).`,
      });
      onRefreshTree();
    } catch (err) {
      setApplyBanner({
        kind: "err",
        title: "Rollback failed",
        detail: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setApplyBusy(false);
    }
  };

  const loadFile = async (relPath: string, startLine = 1, endLine = 400) => {
    if (!project || !isLiveConnected) return;
    setSelectedFilePath(relPath);
    setFileLoading(true);
    setFileError(null);
    try {
      const qs = new URLSearchParams({
        path: relPath,
        start_line: String(startLine),
        end_line: String(endLine),
      });
      const resp = await fetch(
        apiUrl(`/api/projects/${encodeURIComponent(project.project_id)}/file?${qs.toString()}`)
      );
      if (!resp.ok) throw new Error(await readErrorDetail(resp));
      const data = (await resp.json()) as ProjectFileResponse;
      setFileSlice(data);
    } catch (err) {
      setFileSlice(null);
      setFileError(err instanceof Error ? err.message : String(err));
    } finally {
      setFileLoading(false);
    }
  };

  const openArtifact = async (artId: string) => {
    if (!trace || !isLiveConnected) return;
    setArtifactLoading(true);
    try {
      const resp = await fetch(
        apiUrl(
          `/api/runs/${encodeURIComponent(trace.run_id)}/artifacts/${encodeURIComponent(
            artId
          )}?start_line=1&end_line=200`
        )
      );
      if (!resp.ok) throw new Error(await readErrorDetail(resp));
      const data = (await resp.json()) as {
        content?: string;
        start_line?: number;
        end_line?: number;
        total_lines?: number;
      };
      const rangeLabel =
        data.total_lines !== undefined
          ? `L${data.start_line ?? 1}–${data.end_line ?? 200} of ${data.total_lines}`
          : undefined;
      setActiveArtifact({
        id: artId,
        content: data.content ?? "",
        rangeLabel,
      });
    } catch (err) {
      setActiveArtifact({
        id: artId,
        content: `Failed to load artifact: ${err instanceof Error ? err.message : String(err)}`,
      });
    } finally {
      setArtifactLoading(false);
    }
  };

  const toggleDir = (dirPath: string) => {
    setExpandedDirs((prev) => {
      const next = new Set(prev);
      if (next.has(dirPath)) next.delete(dirPath);
      else next.add(dirPath);
      return next;
    });
  };

  const renderTreeNodes = (nodes: TreeNode[], depth = 0) =>
    nodes.map((node) => {
      if (node.type === "dir") {
        const isOpen = treeFilter.trim().length > 0 || expandedDirs.has(node.path);
        return (
          <div key={node.path}>
            <button
              type="button"
              className="tree-row"
              style={{ paddingLeft: 10 + depth * 14 }}
              onClick={() => toggleDir(node.path)}
            >
              {isOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
              {isOpen ? (
                <FolderOpen size={13} className="tree-dir-icon" />
              ) : (
                <Folder size={13} className="tree-dir-icon" />
              )}
              <span className="tree-label">{node.name}</span>
            </button>
            {isOpen && renderTreeNodes(node.children, depth + 1)}
          </div>
        );
      }

      const active = selectedFilePath === node.path;
      return (
        <button
          key={node.path}
          type="button"
          className={`tree-row file ${active ? "active" : ""}`}
          style={{ paddingLeft: 24 + depth * 14 }}
          onClick={() => void loadFile(node.path)}
          title={node.path}
        >
          <FileCode2 size={13} className="tree-file-icon" />
          <span className="tree-label">{node.name}</span>
          {node.size_bytes !== undefined && (
            <span className="tree-size tabular">{formatBytes(node.size_bytes)}</span>
          )}
        </button>
      );
    });

  return (
    <aside className="inspector-drawer" aria-label="Workspace inspector">
      <div className="inspector-head">
        <div className="inspector-tabs">
          <button
            type="button"
            className={`inspector-tab ${tab === "changes" ? "active" : ""}`}
            onClick={() => onTabChange("changes")}
          >
            <FileDiff size={13} />
            <span>Changes</span>
            {diffSections.length > 0 && (
              <span className="inspector-count tabular">{diffSections.length}</span>
            )}
          </button>
          <button
            type="button"
            className={`inspector-tab ${tab === "files" ? "active" : ""}`}
            onClick={() => onTabChange("files")}
          >
            <FolderTree size={13} />
            <span>Files</span>
          </button>
          <button
            type="button"
            className={`inspector-tab ${tab === "checks" ? "active" : ""}`}
            onClick={() => onTabChange("checks")}
          >
            <Activity size={13} />
            <span>Checks &amp; Cost</span>
          </button>
        </div>

        <button
          type="button"
          className="icon-btn"
          onClick={onClose}
          title="Close inspector"
          aria-label="Close inspector"
        >
          <PanelRightClose size={16} />
        </button>
      </div>

      <div className="inspector-body">
        {/* TAB 1: CHANGES */}
        {tab === "changes" && (
          <div className="inspector-pane">
            {trace && diffSections.length > 0 && (
              <div className="changes-summary-bar">
                <div className="changes-stats tabular">
                  <span>{diffSections.length} file(s)</span>
                  <span className="diff-stat-add">+{totalAdditions}</span>
                  <span className="diff-stat-del">-{totalDeletions}</span>
                </div>
                <button
                  type="button"
                  className="btn-subtle-sm"
                  onClick={() => downloadTextFile(`${trace.run_id}.patch`, trace.patch_diff)}
                >
                  <Download size={12} />
                  Export .patch
                </button>
              </div>
            )}

            {trace && isLiveConnected && (
              <div className="apply-controls-row">
                <button
                  type="button"
                  className="btn-ghost-sm"
                  disabled={applyBusy || !trace.patch_diff}
                  onClick={() => void handlePreviewApply()}
                >
                  Preview Apply
                </button>
                <button
                  type="button"
                  className="btn-primary-terra-sm"
                  disabled={applyBusy || !trace.patch_diff}
                  onClick={() => void handleApply()}
                >
                  {applyBusy ? <Loader2 size={12} className="spin" /> : null}
                  Apply to Project
                </button>
                <button
                  type="button"
                  className="btn-ghost-sm"
                  disabled={applyBusy}
                  onClick={() => void handleRollback()}
                >
                  <Undo2 size={12} />
                  Rollback
                </button>
              </div>
            )}

            {project && trace?.workspace_type === "local_project" && trace.patch_diff && isLiveConnected &&
              ["completed", "failed", "aborted"].includes(trace.status) && (
                <PatchVerification key={trace.run_id + project.project_id}
                  runId={trace.run_id} projectId={project.project_id} disabled={applyBusy} />
              )}

            {applyBanner && (
              <div className={`apply-banner ${applyBanner.kind}`}>
                {applyBanner.kind === "ok" ? (
                  <CheckCircle2 size={14} />
                ) : applyBanner.kind === "conflict" ? (
                  <AlertTriangle size={14} />
                ) : (
                  <XCircle size={14} />
                )}
                <div>
                  <div className="apply-banner-title">{applyBanner.title}</div>
                  <div className="apply-banner-detail">{applyBanner.detail}</div>
                </div>
              </div>
            )}

            {applyPreview && (
              <div className="preview-box">
                <div className="preview-box-title">
                  Apply Preview · {applyPreview.applicable ? "Clean" : "Blocked"}
                </div>
                <div className="preview-box-meta mono">{applyPreview.target_root}</div>
                <div className="preview-box-files">
                  {applyPreview.modified_files.map((f) => (
                    <span key={`m-${f}`} className="preview-file-chip mod mono">
                      M {f}
                    </span>
                  ))}
                  {applyPreview.created_files.map((f) => (
                    <span key={`c-${f}`} className="preview-file-chip add mono">
                      A {f}
                    </span>
                  ))}
                  {applyPreview.deleted_files.map((f) => (
                    <span key={`d-${f}`} className="preview-file-chip del mono">
                      D {f}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {trace ? (
              <DiffViewer patchDiff={trace.patch_diff} />
            ) : (
              <div className="empty-subtle-box">
                Select or run a thread to inspect live diffs and apply patches.
              </div>
            )}
          </div>
        )}

        {/* TAB 2: FILES */}
        {tab === "files" && (
          <div className="inspector-pane files-pane">
            <div className="files-toolbar">
              <div className="search-input-wrap">
                <Search size={13} className="search-icon" />
                <input
                  type="text"
                  className="search-input"
                  placeholder="Filter files…"
                  value={treeFilter}
                  onChange={(e) => setTreeFilter(e.target.value)}
                />
                {treeFilter && (
                  <button
                    type="button"
                    className="search-clear"
                    onClick={() => setTreeFilter("")}
                    aria-label="Clear filter"
                  >
                    <X size={12} />
                  </button>
                )}
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={onRefreshTree}
                title="Refresh file tree"
                aria-label="Refresh file tree"
              >
                <RotateCcw size={13} />
              </button>
            </div>

            {selectedFilePath ? (
              <div className="file-viewer-wrap">
                <div className="file-viewer-head">
                  <button
                    type="button"
                    className="btn-subtle-sm"
                    onClick={() => {
                      setSelectedFilePath(null);
                      setFileSlice(null);
                      setFileError(null);
                    }}
                  >
                    ← Files
                  </button>
                  <span className="file-viewer-path mono" title={selectedFilePath}>
                    {selectedFilePath}
                  </span>
                </div>

                {fileLoading ? (
                  <div className="empty-subtle-box">
                    <Loader2 size={14} className="spin" /> Loading file…
                  </div>
                ) : fileError ? (
                  <div className="inline-error-banner">{fileError}</div>
                ) : fileSlice ? (
                  <>
                    <div className="file-range-bar tabular">
                      <span>
                        Lines {fileSlice.start_line}–{fileSlice.end_line} of {fileSlice.total_lines}
                      </span>
                      <div className="file-range-btns">
                        <button
                          type="button"
                          className="btn-subtle-sm"
                          disabled={fileSlice.start_line <= 1}
                          onClick={() =>
                            void loadFile(
                              fileSlice.path,
                              Math.max(1, fileSlice.start_line - 400),
                              Math.max(400, fileSlice.start_line - 1)
                            )
                          }
                        >
                          Prev
                        </button>
                        <button
                          type="button"
                          className="btn-subtle-sm"
                          disabled={fileSlice.end_line >= fileSlice.total_lines}
                          onClick={() =>
                            void loadFile(
                              fileSlice.path,
                              fileSlice.end_line + 1,
                              fileSlice.end_line + 400
                            )
                          }
                        >
                          Next
                        </button>
                      </div>
                    </div>
                    <div className="code-viewer-lines">
                      {fileSlice.content.replace(/\r\n/g, "\n").split("\n").map((line, i) => (
                        <div key={i} className="code-viewer-row">
                          <span className="code-viewer-ln tabular">
                            {fileSlice.start_line + i}
                          </span>
                          <span className="code-viewer-text">{line || " "}</span>
                        </div>
                      ))}
                    </div>
                  </>
                ) : null}
              </div>
            ) : treeLoading ? (
              <div className="empty-subtle-box">
                <Loader2 size={14} className="spin" /> Loading repository tree…
              </div>
            ) : treeRoots.length === 0 ? (
              <div className="empty-subtle-box">
                {project
                  ? treeFilter
                    ? "No files match your filter."
                    : "No files returned for this project."
                  : "Open a local project folder to browse files."}
              </div>
            ) : (
              <div className="file-tree-list">{renderTreeNodes(treeRoots)}</div>
            )}
          </div>
        )}

        {/* TAB 3: CHECKS & COST */}
        {tab === "checks" && (
          <div className="inspector-pane">
            {!trace || !costStats ? (
              <div className="empty-subtle-box">
                Run a task to view test exit codes, latency breakdown, token caching, and artifacts.
              </div>
            ) : (
              <>
                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">Token &amp; Cache Efficiency</span>
                    <button
                      type="button"
                      className="btn-subtle-sm"
                      disabled={compactBusy || !isLiveConnected}
                      onClick={() => void onCompactRun()}
                    >
                      {compactBusy ? (
                        <Loader2 size={12} className="spin" />
                      ) : (
                        <Sparkles size={12} />
                      )}
                      Compact
                    </button>
                  </div>
                  <div className="metric-grid">
                    <div className="metric-cell">
                      <span className="metric-label">Total Tokens</span>
                      <span className="metric-val tabular">{formatInt(costStats.totalTokens)}</span>
                    </div>
                    <div className="metric-cell">
                      <span className="metric-label">Cache Hit</span>
                      <span className="metric-val tabular sage">
                        {costStats.cacheRate !== null
                          ? formatPct(costStats.cacheRate, 1)
                          : "—"}
                      </span>
                    </div>
                    <div className="metric-cell">
                      <span className="metric-label">Prompt / Out</span>
                      <span className="metric-val tabular small">
                        {formatInt(costStats.promptTokens)} / {formatInt(costStats.completionTokens)}
                      </span>
                    </div>
                    <div className="metric-cell">
                      <span className="metric-label" title="Current configured rates before cache discounts. Not a provider invoice.">Est. cost · CNY</span>
                      <span className="metric-val tabular">
                        {costStats.costCny !== null ? formatCny(costStats.costCny, 3) : "—"}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">
                      <Clock size={12} /> Latency Breakdown
                    </span>
                    <span className="inspector-card-meta tabular">
                      {formatMs(costStats.totalMs)}
                    </span>
                  </div>
                  {costStats.totalMs > 0 ? (
                    <>
                      <div className="latency-bar">
                        <div
                          className="latency-seg llm"
                          style={{ width: `${(costStats.llmMs / costStats.totalMs) * 100}%` }}
                          title={`LLM: ${formatMs(costStats.llmMs)}`}
                        />
                        <div
                          className="latency-seg tool"
                          style={{ width: `${(costStats.toolMs / costStats.totalMs) * 100}%` }}
                          title={`Tools: ${formatMs(costStats.toolMs)}`}
                        />
                        <div
                          className="latency-seg wait"
                          style={{ width: `${(costStats.waitMs / costStats.totalMs) * 100}%` }}
                          title={`Approval wait: ${formatMs(costStats.waitMs)}`}
                        />
                      </div>
                      <div className="latency-legend tabular">
                        <span>
                          <i className="legend-dot llm" /> LLM {formatMs(costStats.llmMs)}
                        </span>
                        <span>
                          <i className="legend-dot tool" /> Tools {formatMs(costStats.toolMs)}
                        </span>
                        <span>
                          <i className="legend-dot wait" /> Wait {formatMs(costStats.waitMs)}
                        </span>
                      </div>
                    </>
                  ) : (
                    <div className="muted-sm">No timing breakdown recorded for this run.</div>
                  )}
                </div>

                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">
                      <Terminal size={12} /> Real Pytest Checks
                    </span>
                    <span className="inspector-card-meta tabular">
                      {costStats.testRuns.length} run(s)
                    </span>
                  </div>
                  {costStats.testRuns.length === 0 ? (
                    <div className="muted-sm">No pytest calls executed in this turn.</div>
                  ) : (
                    <div className="checks-list">
                      {costStats.testRuns.map((tr, idx) => (
                        <div key={idx} className="check-item">
                          <div className="check-item-head">
                            <span className="mono check-target">
                              Step {tr.step} · {tr.target}
                            </span>
                            <span
                              className={`pytest-badge ${
                                tr.outcome.state === "pass"
                                  ? "pass"
                                  : tr.outcome.state === "unknown"
                                    ? "neutral"
                                    : "fail"
                              } tabular`}
                            >
                              {tr.outcome.label}
                            </span>
                          </div>
                          <pre className="check-output">{tr.output.slice(0, 1200) || "(empty)"}</pre>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">
                      <Sparkles size={12} /> Compaction Events
                    </span>
                    <span className="inspector-card-meta tabular">
                      {costStats.compactions.length}
                    </span>
                  </div>
                  {costStats.compactions.length === 0 ? (
                    <div className="muted-sm">No context compaction triggered yet.</div>
                  ) : (
                    <div className="compaction-list">
                      {costStats.compactions.map((c, idx) => {
                        const savedPct =
                          c.before > 0 ? Math.max(0, (c.before - c.after) / c.before) : 0;
                        return (
                          <div key={idx} className="compaction-row tabular">
                            <span className="inline-meta-chip chip-amber">
                              {compactionLabel(c.level)}
                            </span>
                            <span>Step {c.step}</span>
                            <span className="muted-sm">
                              {formatInt(c.before)} → {formatInt(c.after)} ch (-{formatPct(savedPct, 0)})
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">
                      <Archive size={12} /> Offloaded Artifacts
                    </span>
                    <span className="inspector-card-meta tabular">{artifacts.length}</span>
                  </div>
                  {artifacts.length === 0 ? (
                    <div className="muted-sm">No offloaded artifacts for this run.</div>
                  ) : (
                    <div className="artifact-list">
                      {artifacts.map((art) => (
                        <button
                          key={art.artifact_id}
                          type="button"
                          className={`artifact-row ${
                            activeArtifact?.id === art.artifact_id ? "active" : ""
                          }`}
                          onClick={() => void openArtifact(art.artifact_id)}
                        >
                          <span className="mono truncate">{art.artifact_id}</span>
                          {art.size_bytes !== undefined && (
                            <span className="tree-size tabular">{formatBytes(art.size_bytes)}</span>
                          )}
                        </button>
                      ))}
                    </div>
                  )}

                  {artifactLoading && (
                    <div className="muted-sm" style={{ marginTop: 8 }}>
                      <Loader2 size={12} className="spin" /> Loading artifact…
                    </div>
                  )}

                  {activeArtifact && !artifactLoading && (
                    <div className="artifact-reader">
                      <div className="artifact-reader-head">
                        <span className="mono truncate">{activeArtifact.id}</span>
                        <span className="muted-sm tabular">{activeArtifact.rangeLabel}</span>
                      </div>
                      <pre className="tool-detail-pre artifact-pre">{activeArtifact.content}</pre>
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
