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
import { PatchVerification, type VerificationReport } from "./PatchVerification";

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
  const [verification, setVerification] = useState<VerificationReport | null>(null);
  const [verifying, setVerifying] = useState(false);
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
            target: String(tc.arguments?.target ?? "（默认测试集）"),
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
          title: "文件摘要冲突（HTTP 409）",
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
          title: "补丁存在冲突",
          detail: data.error || "项目当前状态与补丁基线不一致。",
        });
      }
    } catch (err) {
      setApplyBanner({
        kind: "err",
        title: "预览失败",
        detail: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setApplyBusy(false);
    }
  };

  const handleApply = async () => {
    if (!trace || !isLiveConnected || verifying || applyBusy) return;
    setApplyBusy(true);
    setApplyBanner(null);
    try {
      const resp = await fetch(apiUrl(`/api/runs/${encodeURIComponent(trace.run_id)}/apply`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(verification ? {
          precondition: {
            snapshot_sha256: verification.snapshot_sha256,
            patch_sha256: verification.patch_sha256,
          },
        } : {}),
      });
      if (resp.status === 409) {
        const detail = await readErrorDetail(resp);
        setApplyBanner({
          kind: "conflict",
          title: "文件已更改，已阻止应用（HTTP 409）",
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
      setVerification(null);
      const count =
        (data.modified_files?.length ?? 0) +
        (data.created_files?.length ?? 0) +
        (data.deleted_files?.length ?? 0);
      setApplyBanner({
        kind: "ok",
        title: "已应用到本地项目",
        detail: `已更新 ${count} 个文件，已保留可回滚的原始备份。`,
      });
      onRefreshTree();
    } catch (err) {
      setApplyBanner({
        kind: "err",
        title: "应用失败",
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
          title: "文件已更改，已阻止回滚（HTTP 409）",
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
      setVerification(null);
      setApplyBanner({
        kind: "ok",
        title: "已回滚",
        detail: `已恢复 ${data.restored_files?.length ?? 0} 个文件，已删除 ${
          data.removed_files?.length ?? 0
        } 个新增文件。`,
      });
      onRefreshTree();
    } catch (err) {
      setApplyBanner({
        kind: "err",
        title: "回滚失败",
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
        content: `加载产物失败， ${err instanceof Error ? err.message : String(err)}`,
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
    <aside className="inspector-drawer" aria-label="工作区">
      <div className="inspector-head">
        <div className="inspector-tabs">
          <button
            type="button"
            className={`inspector-tab ${tab === "changes" ? "active" : ""}`}
            onClick={() => onTabChange("changes")}
          >
            <FileDiff size={13} />
            <span>变更</span>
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
            <span>文件</span>
          </button>
          <button
            type="button"
            className={`inspector-tab ${tab === "checks" ? "active" : ""}`}
            onClick={() => onTabChange("checks")}
          >
            <Activity size={13} />
            <span>检查与费用</span>
          </button>
        </div>

        <button
          type="button"
          className="icon-btn"
          onClick={onClose}
          title="关闭工作区"
          aria-label="关闭工作区"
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
                  <span>{diffSections.length} 个文件</span>
                  <span className="diff-stat-add">+{totalAdditions}</span>
                  <span className="diff-stat-del">-{totalDeletions}</span>
                </div>
                <button
                  type="button"
                  className="btn-subtle-sm"
                  onClick={() => downloadTextFile(`${trace.run_id}.patch`, trace.patch_diff)}
                >
                  <Download size={12} />
                  导出补丁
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
                  预览应用
                </button>
                <button
                  type="button"
                  className="btn-primary-terra-sm"
                  disabled={applyBusy || verifying || !trace.patch_diff}
                  onClick={() => void handleApply()}
                >
                  {applyBusy ? <Loader2 size={12} className="spin" /> : null}
                  {verification && ["failed", "inconclusive"].includes(verification.verdict)
                    ? "忽略检查并应用" : "应用到项目"}
                </button>
                <button
                  type="button"
                  className="btn-ghost-sm"
                  disabled={applyBusy || verifying}
                  onClick={() => void handleRollback()}
                >
                  <Undo2 size={12} />
                  回滚
                </button>
              </div>
            )}

            {project && trace?.workspace_type === "local_project" && trace.patch_diff && isLiveConnected &&
              ["completed", "failed", "aborted"].includes(trace.status) && (
                <PatchVerification key={trace.run_id + project.project_id}
                  report={verification} setReport={setVerification}
                  busy={verifying} setBusy={setVerifying}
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
                  预览结果 · {applyPreview.applicable ? "无冲突" : "存在冲突"}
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
                选择已有对话或运行任务后，可在这里查看差异和应用补丁。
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
                  placeholder="搜索项目文件…"
                  value={treeFilter}
                  onChange={(e) => setTreeFilter(e.target.value)}
                />
                {treeFilter && (
                  <button
                    type="button"
                    className="search-clear"
                    onClick={() => setTreeFilter("")}
                    aria-label="清空搜索"
                  >
                    <X size={12} />
                  </button>
                )}
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={onRefreshTree}
                title="刷新文件列表"
                aria-label="刷新文件列表"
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
                    ← 文件
                  </button>
                  <span className="file-viewer-path mono" title={selectedFilePath}>
                    {selectedFilePath}
                  </span>
                </div>

                {fileLoading ? (
                  <div className="empty-subtle-box">
                    <Loader2 size={14} className="spin" /> 正在加载文件…
                  </div>
                ) : fileError ? (
                  <div className="inline-error-banner">{fileError}</div>
                ) : fileSlice ? (
                  <>
                    <div className="file-range-bar tabular">
                      <span>
                        第 {fileSlice.start_line}–{fileSlice.end_line} 行，共 {fileSlice.total_lines} 行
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
                          上一页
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
                          下一页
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
                <Loader2 size={14} className="spin" /> 正在加载项目文件…
              </div>
            ) : treeRoots.length === 0 ? (
              <div className="empty-subtle-box">
                {project
                  ? treeFilter
                    ? "没有匹配的文件。"
                    : "当前项目暂无文件。"
                  : "打开本地项目后即可浏览文件。"}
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
                运行任务后，可在这里查看测试结果、耗时、缓存和运行产物。
              </div>
            ) : (
              <>
                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">Token 用量与缓存</span>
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
                      压缩上下文
                    </button>
                  </div>
                  <div className="metric-grid">
                    <div className="metric-cell">
                      <span className="metric-label">Token 总量</span>
                      <span className="metric-val tabular">{formatInt(costStats.totalTokens)}</span>
                    </div>
                    <div className="metric-cell">
                      <span className="metric-label">缓存命中率</span>
                      <span className="metric-val tabular sage">
                        {costStats.cacheRate !== null
                          ? formatPct(costStats.cacheRate, 1)
                          : "—"}
                      </span>
                    </div>
                    <div className="metric-cell">
                      <span className="metric-label">输入 / 输出</span>
                      <span className="metric-val tabular small">
                        {formatInt(costStats.promptTokens)} / {formatInt(costStats.completionTokens)}
                      </span>
                    </div>
                    <div className="metric-cell">
                      <span className="metric-label" title="按运行费率估算，未扣缓存折扣。实际费用以账单为准。">预计费用（元）</span>
                      <span className="metric-val tabular">
                        {costStats.costCny !== null ? formatCny(costStats.costCny, 3) : "—"}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">
                      <Clock size={12} /> 耗时分布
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
                          title={`模型 ${formatMs(costStats.llmMs)}`}
                        />
                        <div
                          className="latency-seg tool"
                          style={{ width: `${(costStats.toolMs / costStats.totalMs) * 100}%` }}
                          title={`工具 ${formatMs(costStats.toolMs)}`}
                        />
                        <div
                          className="latency-seg wait"
                          style={{ width: `${(costStats.waitMs / costStats.totalMs) * 100}%` }}
                          title={`等待审批 ${formatMs(costStats.waitMs)}`}
                        />
                      </div>
                      <div className="latency-legend tabular">
                        <span>
                          <i className="legend-dot llm" /> 模型 {formatMs(costStats.llmMs)}
                        </span>
                        <span>
                          <i className="legend-dot tool" /> 工具 {formatMs(costStats.toolMs)}
                        </span>
                        <span>
                          <i className="legend-dot wait" /> 等待 {formatMs(costStats.waitMs)}
                        </span>
                      </div>
                    </>
                  ) : (
                    <div className="muted-sm">本次运行暂无耗时记录。</div>
                  )}
                </div>

                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">
                      <Terminal size={12} /> pytest 测试结果
                    </span>
                    <span className="inspector-card-meta tabular">
                      {costStats.testRuns.length} 次
                    </span>
                  </div>
                  {costStats.testRuns.length === 0 ? (
                    <div className="muted-sm">本轮未执行 pytest。</div>
                  ) : (
                    <div className="checks-list">
                      {costStats.testRuns.map((tr, idx) => (
                        <div key={idx} className="check-item">
                          <div className="check-item-head">
                            <span className="mono check-target">
                              第 {tr.step} 步 · {tr.target}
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
                          <pre className="check-output">{tr.output.slice(0, 1200) || "（空）"}</pre>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="inspector-card">
                  <div className="inspector-card-head">
                    <span className="inspector-card-title">
                      <Sparkles size={12} /> 上下文压缩记录
                    </span>
                    <span className="inspector-card-meta tabular">
                      {costStats.compactions.length}
                    </span>
                  </div>
                  {costStats.compactions.length === 0 ? (
                    <div className="muted-sm">尚未触发上下文压缩。</div>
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
                            <span>第 {c.step} 步</span>
                            <span className="muted-sm">
                              {formatInt(c.before)} → {formatInt(c.after)} 字符 (-{formatPct(savedPct, 0)})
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
                      <Archive size={12} /> 运行产物
                    </span>
                    <span className="inspector-card-meta tabular">{artifacts.length}</span>
                  </div>
                  {artifacts.length === 0 ? (
                    <div className="muted-sm">本次运行暂无产物。</div>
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
                      <Loader2 size={12} className="spin" /> 正在加载产物…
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
