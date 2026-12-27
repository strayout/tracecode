import { useEffect, useRef, useState } from "react";
import {
  Check, ChartColumn, ChevronDown, Circle, CirclePlus, CodeXml, Folder, FolderOpen,
  FolderPlus, GitBranch, GitCompareArrows, Loader2, Moon, PanelLeft, Search, Sun, X,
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
  onModels: () => void;
  onNewThread: () => void;
  onSelectSession: (session: SessionSummary) => void;
  onCollapse: () => void;
  filesOpen: boolean;
  onFiles: () => void;
  onCode: () => void;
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
  onModels,
  onNewThread,
  onSelectSession,
  onCollapse, filesOpen, onFiles, onCode,
}: LeftRailProps) {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === "dark");
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [details, setDetails] = useState(false);
  const search = useRef<HTMLInputElement>(null);
  const footer = useRef<HTMLElement>(null);
  const filtered = sessions.filter(s => (s.title || "未命名会话").toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const closeSearch = () => { setQuery(""); setSearching(false); };

  useEffect(() => {
    const keydown = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if (e.key === "Escape") { setDetails(false); closeSearch(); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearching(true);
        search.current?.focus();
      }
    };
    const outside = (e: PointerEvent) => {
      if (!footer.current?.contains(e.target as Node)) setDetails(false);
    };
    window.addEventListener("keydown", keydown);
    window.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("keydown", keydown);
      window.removeEventListener("pointerdown", outside);
    };
  }, []);

  return (
    <aside className="left-rail" aria-label="项目和对话记录">
      <header className="rail-header">
        <button type="button" className="icon-btn" onClick={onCollapse} title="收起侧栏" aria-label="收起侧栏">
          <PanelLeft size={17} />
        </button>
        <strong>TraceCode</strong>
        <button className="icon-btn" title="搜索会话 (Ctrl K)" aria-label="搜索会话" onClick={() => searching ? closeSearch() : setSearching(true)}>
          <Search size={17} />
        </button>
      </header>
      <nav className="rail-actions" aria-label="工作台导航">
        <div className="workspace-switcher">
          <button aria-pressed={!filesOpen} onClick={onCode}><CodeXml size={16} />代码</button>
          <button aria-pressed={filesOpen} onClick={onFiles}><FolderOpen size={15} />文件</button>
          <a title="打开评测控制台" href={consoleUrl()} target="_blank" rel="noreferrer noopener"><ChartColumn size={15} />评测</a>
        </div>
        <button className="nav-row" onClick={() => { closeSearch(); onNewThread(); }}>
          <CirclePlus size={18} fill="currentColor" className="new-session-icon" />新建会话
        </button>
        <button className="nav-row" onClick={onOpenFolder}><FolderPlus size={17} />打开本地文件夹</button>
        <button className="nav-row" onClick={onModels}><GitCompareArrows size={17} />多模型对比</button>
        {searching && (
          <div className="nav-row rail-search">
            <Search size={16} />
            <input autoFocus ref={search} aria-label="搜索当前项目的会话" placeholder="搜索会话" value={query}
              onChange={e => setQuery(e.target.value)}
              onKeyDown={e => {
                if (!e.nativeEvent.isComposing && e.key === "Enter" && filtered.length) {
                  onSelectSession(filtered[0]); closeSearch();
                }
              }} />
            <button className="icon-btn" aria-label="关闭搜索" onClick={closeSearch}><X size={15} /></button>
          </div>
        )}
      </nav>
      <section className="rail-sessions">
        <header className="rail-label">{searching ? "搜索结果" : "最近会话"}</header>
        <div className="rail-list">
          {!filtered.length && <p className="rail-empty">{query.trim() ? "没有匹配的会话" : "暂无会话"}</p>}
          {filtered.map(sess => {
            const active = activeSessionId ? sess.session_id === activeSessionId : Boolean(activeRunId && sess.latest_run_id === activeRunId);
            const kind = sessionStatusKind(sess.latest_status);
            return (
              <button key={sess.session_id} className="nav-row session-row" aria-current={active ? "true" : undefined}
                onClick={() => { onSelectSession(sess); closeSearch(); }}
                title={`${sess.title || "未命名会话"} · ${sess.turn_count} 轮 · ${formatCompactTokens(sess.total_tokens)} Token`}>
                {kind === "running" ? <Loader2 size={15} className="spin terra-icon" /> :
                  <Circle size={10} className={kind} />}
                <span className="truncate">{sess.title || "未命名会话"}</span>
                <small>{formatRelativeTime(sess.updated_at)}</small>
              </button>
            );
          })}
        </div>
      </section>
      {projects.length > 0 && (
        <section className="rail-projects">
          <header className="rail-label">项目</header>
          <div className="rail-list">
            {projects.map(proj => {
              const active = proj.project_id === selectedProject?.project_id;
              return <button key={proj.project_id} className="nav-row project-row" title={proj.root_path}
                aria-current={active ? "page" : undefined}
                onClick={() => { closeSearch(); onSelectProject(proj.project_id); }}>
                {active ? <FolderOpen size={16}/> : <Folder size={16}/>}
                <span className="truncate">{proj.name}</span>
                {active && <Check size={14} className="project-check"/>}
              </button>;
            })}
          </div>
        </section>
      )}
      <footer className="rail-footer" ref={footer}>
        {details && <div className="backend-details">
          <strong>服务信息</strong>
          <div>数据存储<span>{health?.storage_backend ?? "—"}</span></div>
          <div>事件总线<span>{health?.event_bus === "memory" ? "内存" : health?.event_bus ?? "—"}</span></div>
          <div>MCP 连接<span>{health?.mcp_status?.connected_count ?? 0}</span></div>
          {isGit && gitBranch && <div><GitBranch size={14} /><span className="truncate">{gitBranch}</span></div>}
        </div>}
        <button type="button" className="nav-row backend-status" aria-expanded={details} onClick={() => setDetails(v => !v)}>
          <span className="machine">TC<i className={isLiveConnected ? "online" : ""} /></span>
          <span>TraceCode<small>{isLiveConnected ? "本地环境" : "未连接"}</small></span>
          <ChevronDown size={14} />
        </button>
        <button className="icon-btn" aria-label={dark ? "切换浅色" : "切换深色"} title={dark ? "切换浅色" : "切换深色"}
          onClick={() => {
            const theme = dark ? "light" : "dark";
            document.documentElement.dataset.theme = theme;
            setDark(!dark);
            try { localStorage.setItem("tracecode.theme", theme); } catch { /* session only */ }
          }}>{dark ? <Sun size={17}/> : <Moon size={17}/>}</button>
      </footer>
    </aside>
  );
}
