import { useState } from "react";
import {
  Check,
  ChevronDown,
  ExternalLink,
  FolderGit2,
  FolderPlus,
  GitBranch,
  Loader2,
  MessageSquarePlus,
  PanelLeftClose,
} from "lucide-react";
import type { HealthResponse, LocalProject, SessionSummary } from "../types";
import { consoleUrl } from "../utils/api";
import { formatCompactTokens, formatRelativeTime } from "../utils/format";

interface LeftRailProps {
  projects: LocalProject[];
  selectedProject: LocalProject | null;
  gitBranch: string | null;
  isGit: boolean;
  sessions: SessionSummary[];
  activeSessionId: string | null;
  activeRunId: string | null;
  health: HealthResponse | null;
  isLiveConnected: boolean;
  onSelectProject: (projectId: string) => void;
  onOpenFolder: () => void;
  onNewThread: () => void;
  onSelectSession: (session: SessionSummary) => void;
  onCollapse: () => void;
}

function sessionStatusKind(status: string): "running" | "waiting" | "passed" | "failed" | "idle" {
  const s = status.toLowerCase();
  if (s === "running" || s === "pending") return "running";
  if (s === "waiting_approval") return "waiting";
  if (s === "completed") return "passed";
  if (s === "failed" || s === "aborted") return "failed";
  return "idle";
}

export function LeftRail({
  projects,
  selectedProject,
  gitBranch,
  isGit,
  sessions,
  activeSessionId,
  activeRunId,
  health,
  isLiveConnected,
  onSelectProject,
  onOpenFolder,
  onNewThread,
  onSelectSession,
  onCollapse,
}: LeftRailProps) {
  const [projectMenuOpen, setProjectMenuOpen] = useState(false);

  const storageLabel = (health?.storage_backend || "sqlite").toLowerCase().includes("mysql")
    ? "MySQL"
    : "SQLite";
  const busLabel = (health?.event_bus || "memory").toLowerCase().includes("redis")
    ? "Redis"
    : "Memory";
  const mcpCount = health?.mcp_status?.connected_count ?? 0;

  return (
    <aside className="left-rail" aria-label="Projects and thread history">
      <div className="rail-header">
        <div className="brand-lockup">
          <span className="brand-serif">TraceCode</span>
          <span className="brand-v3-pill">v3</span>
        </div>
        <button
          type="button"
          className="icon-btn"
          onClick={onCollapse}
          title="Collapse sidebar"
          aria-label="Collapse sidebar"
        >
          <PanelLeftClose size={16} />
        </button>
      </div>

      <div className="rail-section-tight">
        <button type="button" className="new-thread-btn" onClick={onNewThread}>
          <MessageSquarePlus size={15} />
          <span>New Thread</span>
        </button>
      </div>

      <div className="rail-project-wrap">
        <div className="rail-micro-label">Workspace</div>
        <button
          type="button"
          className="project-selector"
          onClick={() => setProjectMenuOpen((v) => !v)}
          aria-expanded={projectMenuOpen}
        >
          <FolderGit2 size={14} className="project-icon" />
          <div className="project-selector-text">
            <span className="project-name">
              {selectedProject?.name ?? "No project selected"}
            </span>
            {isGit && gitBranch && (
              <span className="git-branch-chip mono">
                <GitBranch size={10} />
                {gitBranch}
              </span>
            )}
          </div>
          <ChevronDown size={14} className="muted-icon" />
        </button>

        {projectMenuOpen && (
          <div className="project-popover">
            <div className="project-popover-list">
              {projects.length === 0 ? (
                <div className="popover-empty">No registered local folders yet.</div>
              ) : (
                projects.map((proj) => {
                  const active = proj.project_id === selectedProject?.project_id;
                  return (
                    <button
                      key={proj.project_id}
                      type="button"
                      className={`project-option ${active ? "active" : ""}`}
                      onClick={() => {
                        onSelectProject(proj.project_id);
                        setProjectMenuOpen(false);
                      }}
                    >
                      <div className="project-option-main">
                        <span className="project-option-name">{proj.name}</span>
                        <span className="project-option-path mono">{proj.root_path}</span>
                      </div>
                      {active && <Check size={13} className="terra-icon" />}
                    </button>
                  );
                })
              )}
            </div>
            <div className="project-popover-foot">
              <button
                type="button"
                className="project-open-btn"
                onClick={() => {
                  setProjectMenuOpen(false);
                  onOpenFolder();
                }}
              >
                <FolderPlus size={13} />
                <span>Open Local Folder</span>
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="rail-sessions">
        <div className="rail-micro-label">Threads</div>
        {sessions.length === 0 ? (
          <div className="rail-empty-sessions">
            {isLiveConnected
              ? "Start a conversation to save multi-turn history here."
              : "Connecting to local TraceCode backend…"}
          </div>
        ) : (
          <div className="session-list">
            {sessions.map((sess) => {
              const active =
                (activeSessionId && sess.session_id === activeSessionId) ||
                (!activeSessionId && activeRunId && sess.latest_run_id === activeRunId);
              const kind = sessionStatusKind(sess.latest_status);
              return (
                <button
                  key={sess.session_id}
                  type="button"
                  className={`session-item ${active ? "active" : ""}`}
                  onClick={() => onSelectSession(sess)}
                  title={sess.title}
                >
                  <span className="session-dot-slot">
                    {kind === "running" ? (
                      <Loader2 size={11} className="spin terra-icon" />
                    ) : (
                      <span className={`session-dot ${kind}`} />
                    )}
                  </span>
                  <div className="session-item-body">
                    <div className="session-item-title">{sess.title || "Untitled thread"}</div>
                    <div className="session-item-meta tabular">
                      <span>
                        {sess.turn_count} {sess.turn_count === 1 ? "turn" : "turns"}
                      </span>
                      <span>·</span>
                      <span>{formatCompactTokens(sess.total_tokens)} tok</span>
                      {sess.updated_at && (
                        <>
                          <span>·</span>
                          <span>{formatRelativeTime(sess.updated_at)}</span>
                        </>
                      )}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="rail-footer">
        <div className="infra-strip">
          <span className={`infra-live-dot ${isLiveConnected ? "online" : ""}`} />
          {isLiveConnected ? (
            <span className="infra-strip-text tabular">
              {storageLabel} · {busLabel} · MCP {mcpCount}
            </span>
          ) : (
            <span className="infra-strip-text">Offline · retrying</span>
          )}
        </div>
        <a
          href={consoleUrl()}
          className="console-link"
          target="_blank"
          rel="noreferrer noopener"
        >
          <span>Eval &amp; Replay Console</span>
          <ExternalLink size={12} />
        </a>
      </div>
    </aside>
  );
}
