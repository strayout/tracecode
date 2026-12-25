import { useEffect, useState } from "react";
import { Activity, BarChart3, Compass, PlaySquare } from "lucide-react";
import { DEFAULT_REPLAY_RUN_ID, showcaseBundle } from "./data/bundle";
import type { BundleRun, HealthResponse, TabKey } from "./types";
import { OverviewTab } from "./views/OverviewTab";
import { ReplayTab } from "./views/ReplayTab";
import { AblationTab } from "./views/AblationTab";
import { LiveTab } from "./views/LiveTab";

const NAV_ITEMS: { key: TabKey; label: string; icon: typeof Compass }[] = [
  { key: "overview", label: "总览与架构", icon: Compass },
  { key: "replay", label: "白盒轨迹回放", icon: PlaySquare },
  { key: "ablation", label: "消融实验大盘", icon: BarChart3 },
  { key: "live", label: "实时沙箱与审批", icon: Activity },
];

export function App() {
  const [activeTab, setActiveTab] = useState<TabKey>("overview");
  const [runs, setRuns] = useState<BundleRun[]>(showcaseBundle.runs);
  const [selectedRunId, setSelectedRunId] = useState<string>(DEFAULT_REPLAY_RUN_ID);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [isLiveConnected, setIsLiveConnected] = useState<boolean>(false);

  useEffect(() => {
    // Skip /api/health immediately when opened via file:// to keep console 100% clean
    if (typeof window !== "undefined" && window.location.protocol === "file:") {
      setIsLiveConnected(false);
      setHealth(null);
      return;
    }

    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 2500);

    fetch("/api/health", { signal: controller.signal })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: HealthResponse | null) => {
        if (data && data.status === "ok") {
          setHealth(data);
          setIsLiveConnected(true);
        }
      })
      .catch(() => {
        setIsLiveConnected(false);
      })
      .finally(() => {
        window.clearTimeout(timer);
      });

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, []);

  const handleJumpToRun = (runId: string) => {
    setSelectedRunId(runId);
    setActiveTab("replay");
    window.scrollTo({ top: 0, behavior: "smooth" });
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

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand" onClick={() => setActiveTab("overview")}>
            <span className="brand-mark">TC</span>
            <span className="brand-title">TraceCode</span>
            <span className="brand-sub">可观测编程 Agent 运行时</span>
          </div>

          <nav className="nav-tabs" aria-label="主导航">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.key}
                  type="button"
                  className={`nav-tab ${activeTab === item.key ? "active" : ""}`}
                  onClick={() => setActiveTab(item.key)}
                >
                  <Icon size={14} />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>

          <div className={`conn-pill ${isLiveConnected ? "live" : ""}`}>
            <span className="conn-dot" />
            <span className="tabular">
              {isLiveConnected
                ? "实时控制面已连接"
                : `离线展示模式 · ${showcaseBundle.summary.runs_count} 次真实实验`}
            </span>
          </div>
        </div>
      </header>

      <main className={`page-container ${activeTab === "replay" ? "replay-mode" : ""}`}>
        {activeTab === "overview" && (
          <OverviewTab
            summary={showcaseBundle.summary}
            auditHighlights={showcaseBundle.audit_highlights}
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
            onRunCompleted={handleLiveRunCompleted}
            onJumpToRun={handleJumpToRun}
          />
        )}
      </main>
    </div>
  );
}
