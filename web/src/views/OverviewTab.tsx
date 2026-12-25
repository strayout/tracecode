import { useMemo, useState } from "react";
import {
  ArrowRight,
  BarChart3,
  CheckCircle2,
  Cpu,
  Database,
  Layers,
  PlayCircle,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type {
  AuditHighlight,
  BackendStressSummary,
  BenchmarkSummary,
  TabKey,
  V2EvalSummary,
} from "../types";
import { formatCny, formatInt, formatPct } from "../utils/format";

interface OverviewTabProps {
  summary: BenchmarkSummary;
  auditHighlights: AuditHighlight[];
  backendStress?: BackendStressSummary | null;
  v2Eval?: V2EvalSummary | null;
  onNavigateTab: (tab: TabKey) => void;
  onJumpToRun: (runId: string) => void;
}

interface ArchLayer {
  id: string;
  step: string;
  title: string;
  filePath: string;
  tagline: string;
  mechanisms: string[];
  boundary: string;
  takeaway: string;
}

const ARCH_LAYERS: ArchLayer[] = [
  {
    id: "control-plane",
    step: "LAYER 01",
    title: "控制面 · MySQL 8 + Redis 7 + Tauri 2",
    filePath: "tracecode/server/app.py · storage/ · event_bus.py · desktop/",
    tagline: "FastAPI + MySQL 8 / SQLite + Redis 7 Streams SSE + Tauri 2 桌面壳",
    mechanisms: [
      "支持 MySQL 8 / SQLite 双后端持久化与 Redis 7 Streams / 内存双事件总线，断线后基于 Last-Event-ID 无损补发事件。",
      "双层幂等去重（内存表 + DB 唯一键），并发风暴下零重复计费与参数冲突 409 拦截。",
      "原生 Tauri 2 桌面壳集成目录选择器与 Local Workspace 导入，支持 apply-preview / 字节级备份应用 / 一键回滚。",
    ],
    boundary: "控制面仅负责调度、持久化、事件分发与审批门禁，绝不直接在宿主机执行待测仓库代码。",
    takeaway:
      "将 Agent 状态机显式建模为 PENDING → RUNNING → WAITING_APPROVAL → COMPLETED/ABORTED，并结合检查点续跑（checkpoint_step）与 Redis Streams，实现可中断、可恢复、不断流。",
  },
  {
    id: "agent-loop",
    step: "LAYER 02",
    title: "Agent 主循环 · L1–L4 压缩与并行",
    filePath: "tracecode/runtime/loop.py · context.py · hooks.py",
    tagline: "L1–L4 分层压缩 + ReadFileState + 并行只读工具 + Hooks/Permissions",
    mechanisms: [
      "L1–L4 四级上下文压缩：L1 大输出卸盘为 Artifact、L2 微压缩历史工具体、L3 摘要折叠、L4 响应式超限自救。",
      "ReadFileState 追踪已读文件版本与哈希，防止盲改覆盖；只读工具自动并行合批执行并记录 parallel_saved_ms。",
      "Hooks 与分级权限引擎（default / accept_edits / plan_readonly），结合 approval_id 绑定与实时 text_delta 流式输出。",
    ],
    boundary: "所有模型输入输出、llm_ms/tool_exec_ms/approval_wait_ms 拆账、缓存命中与压缩事件均逐拍落盘为 StepRecord。",
    takeaway:
      "相比黑盒框架，自研纯 Python 主循环可精细掌控 Prompt Caching 命中率、死循环熔断与编辑失败自恢复统计，长会话也能稳定收敛。",
  },
  {
    id: "tool-contract",
    step: "LAYER 03",
    title: "工具契约与 stdio MCP",
    filePath: "tracecode/tools/filesystem.py · ast_tools.py · mcp/",
    tagline: "强契约局部编辑 + Python AST 符号检索 + stdio MCP 客户端",
    mechanisms: [
      "replace_in_file 强制 old_text 在目标文件内唯一精确匹配；未命中时返回附近行号上下文并统计 edit_failure / edit_recovery。",
      "search_ast 基于标准库 ast 解析类/函数签名与精确起止行号，与 search_text 形成可控消融变量。",
      "内置 stdio MCP 客户端按配置挂载外部工具服务器，健康状态与连接/降级计数实时暴露于 /api/health 与 Studio 顶栏。",
    ],
    boundary: "工具层不持有宿主机路径权限，所有文件读写与测试命令均代理至沙箱抽象接口 SandboxBackend。",
    takeaway:
      "task_04__oneshot 证明了强契约工具的双刃剑：严格匹配防住了静默误改，但在单轮无反馈模式下仅多 1 个空格就会失败，而多步循环允许模型读报错后立刻自修。",
  },
  {
    id: "docker-sandbox",
    step: "LAYER 04",
    title: "WSL2 Docker 硬化沙箱",
    filePath: "tracecode/sandbox/docker_wsl.py · docker/Dockerfile",
    tagline: "6 项内核级安全约束 + 持久化工作区挂载",
    mechanisms: [
      "核心硬化参数：--network=none、--read-only、--cap-drop=ALL、--security-opt=no-new-privileges、--pids-limit 64、--memory 512m --cpus 1 --user 1000:1000。",
      "仅挂载 /tmp:rw,nosuid,nodev,size=64m 与隔离工作区 /var/lib/tracecode_ws/<run_id>:/workspace:rw，避免 /tmp 被宿主机或守护进程清空。",
      "通过 wsl -d <distro> -e 直接 exec（零 shell 拼接注入），超时后主动 docker rm -f 并 inspect 校验容器确实消失。",
    ],
    boundary: "待测代码在无网络、无提权、只读根文件系统、受限 PID/CPU/内存的独立 Linux 容器内运行，完全与 Windows 宿主机与 API 密钥隔离。",
    takeaway:
      "安全边界不能只靠 Prompt 约束。将每条 pytest 命令放入瞬态硬化容器并用 base64/tar 传输工作区，既消除 CRLF/路径差异，又杜绝逃逸和外联。",
  },
  {
    id: "anticheat-eval",
    step: "LAYER 05",
    title: "双阶段防作弊与多套件评测",
    filePath: "tracecode/eval/harness.py · eval/benchmark.py",
    tagline: "Stage A Diff 审计 + Stage B 干净容器回归 + V2 / mini-SWE 对照",
    mechanisms: [
      "Stage A：对 Agent 产出的标准 Git 补丁执行策略审计，解析真实修改文件清单并校验 diff 头防伪造；凡触碰 tests/ 目录即判 cheating_detected=true。",
      "Stage B：丢弃 Agent 工作区，在全新干净容器重新解压原始仓库、git apply --binary 补丁，分别执行可见与隐藏测试集。",
      "支持 Slice 2 经典消融、v1_legacy vs V2 压力套件对照以及 TraceCode V2 vs mini-SWE-agent 真实工程 Bug 同条件对照。",
    ],
    boundary: "隐藏测试集全程不存在于 Agent 沙箱内，仅在评测阶段注入干净容器，从物理上消除「读题过关」或「改测试作弊」。",
    takeaway:
      "只看沙箱内 pytest exit=0 极易被欺骗：demo_anticheat_ledger 展示了改弱断言即可通过可见测试，但会在 Stage A + Stage B 双重防线下被立即捕获。",
  },
];

export function OverviewTab({
  summary,
  auditHighlights,
  backendStress,
  v2Eval,
  onNavigateTab,
  onJumpToRun,
}: OverviewTabProps) {
  const [activeLayerId, setActiveLayerId] = useState<string>(ARCH_LAYERS[0].id);

  const metrics = useMemo(() => {
    const oneshot = summary.by_mode["oneshot"];
    const text = summary.by_mode["text"];
    const ast = summary.by_mode["ast"];
    const allModes = Object.values(summary.by_mode);
    const totalCostCny = allModes.reduce((acc, m) => acc + (m.total_cost_cny || 0), 0);
    const totalCheats = allModes.reduce((acc, m) => acc + (m.cheating_count || 0), 0);
    const totalCompleted = allModes.reduce(
      (acc, m) => acc + (m.run_statuses?.completed ?? 0),
      0
    );
    const astOverheadPct =
      text && ast && text.total_tokens > 0
        ? ((ast.total_tokens - text.total_tokens) / text.total_tokens) * 100
        : 0;
    return {
      oneshot,
      text,
      ast,
      totalCostCny,
      totalCheats,
      totalCompleted,
      astOverheadPct,
    };
  }, [summary]);

  const activeLayer = ARCH_LAYERS.find((l) => l.id === activeLayerId) ?? ARCH_LAYERS[0];

  return (
    <div>
      {/* Hero */}
      <section className="card hero-panel">
        <div>
          <div className="section-kicker" style={{ marginBottom: 8 }}>
            TRACECODE V2.0 · STUDIO CONSOLE & OBSERVABLE CODING AGENT RUNTIME
          </div>
          <h1 className="editorial-h1">
            TraceCode v2.0：可观测、可恢复、可治理的编程 Agent 运行时
          </h1>
          <p className="hero-lead">
            集成 L1–L4 上下文压缩、ReadFileState 版本守卫、并行只读工具、Hooks/分级权限、stdio MCP、MySQL 8 + Redis 7 Streams 与 Tauri 2 桌面工作台。完整归档 Slice 2{" "}
            <strong className="tabular">{summary.tasks_count}</strong> 道任务 ×{" "}
            <strong className="tabular">{summary.modes.length}</strong> 模式共{" "}
            <strong className="tabular">{summary.runs_count}</strong> 次真实实验
            {v2Eval ? (
              <>
                {" "}及 V2 扩展评测 <strong className="tabular">{v2Eval.total_runs}</strong> 次运行
              </>
            ) : null}
            ，支持零后端离线白盒回放与实时 HITL 审批。
          </p>
          <div className="hero-actions">
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => onNavigateTab("replay")}
            >
              <PlayCircle size={15} />
              查看白盒轨迹回放
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => onNavigateTab("ablation")}
            >
              <BarChart3 size={15} />
              进入消融实验大盘
            </button>
          </div>
        </div>

        <div className="hero-meta-box">
          <div className="section-kicker">BENCHMARK SNAPSHOT · V2.0</div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>基座模型</span>
            <span className="mono" style={{ fontWeight: 600 }}>
              {v2Eval?.model || summary.models.join(", ")}
            </span>
          </div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>隔离沙箱 / 栈</span>
            <span className="mono" style={{ fontWeight: 600 }}>
              {summary.sandbox_backends.join(", ")} · MySQL8 + Redis7
            </span>
          </div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>实验规模</span>
            <span className="tabular" style={{ fontWeight: 600 }}>
              {summary.runs_count} Slice 2{v2Eval ? ` + ${v2Eval.total_runs} V2` : ""} 真实运行
            </span>
          </div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>核心能力</span>
            <span className="badge badge-blue">L1–L4 · 并行 · MCP · Tauri 2</span>
          </div>
        </div>
      </section>

      {/* 4 Dynamic KPI Cards */}
      <section className="kpi-grid">
        <div className="card kpi-card">
          <div className="kpi-label">
            <span>隐藏回归通过率</span>
            <CheckCircle2 size={15} style={{ color: "var(--green)" }} />
          </div>
          <div className="kpi-value" style={{ color: "var(--green)" }}>
            {formatPct(metrics.text?.regression_pass_rate, 1)}
          </div>
          <div className="kpi-sub">
            text / ast 均为{" "}
            <strong>
              {metrics.text?.regression_pass_count}/{metrics.text?.tasks_total}
            </strong>{" "}
            vs oneshot{" "}
            <span style={{ color: "var(--red)", fontWeight: 600 }}>
              {metrics.oneshot?.regression_pass_count}/{metrics.oneshot?.tasks_total} (
              {formatPct(metrics.oneshot?.regression_pass_rate, 1)})
            </span>
          </div>
        </div>

        <div className="card kpi-card">
          <div className="kpi-label">
            <span>平均步数与 Token 对比</span>
            <Cpu size={15} style={{ color: "var(--blue)" }} />
          </div>
          <div className="kpi-value">
            {metrics.text?.avg_steps.toFixed(2)} / {metrics.ast?.avg_steps.toFixed(2)} 步
          </div>
          <div className="kpi-sub">
            text 均耗 {formatInt(metrics.text?.avg_tokens)} tok · ast 均耗{" "}
            {formatInt(metrics.ast?.avg_tokens)} tok（
            <span style={{ color: "var(--amber)", fontWeight: 600 }}>
              +{metrics.astOverheadPct.toFixed(2)}%
            </span>
            ）
          </div>
        </div>

        <div className="card kpi-card">
          <div className="kpi-label">
            <span>真实实验总估价（36 次）</span>
            <Sparkles size={15} style={{ color: "var(--amber)" }} />
          </div>
          <div className="kpi-value">{formatCny(metrics.totalCostCny, 2)}</div>
          <div className="kpi-sub">
            oneshot {formatCny(metrics.oneshot?.total_cost_cny, 2)} · text{" "}
            {formatCny(metrics.text?.total_cost_cny, 2)} · ast{" "}
            {formatCny(metrics.ast?.total_cost_cny, 2)}
          </div>
        </div>

        <div className="card kpi-card">
          <div className="kpi-label">
            <span>安全隔离与审计状态</span>
            <ShieldCheck size={15} style={{ color: "var(--green)" }} />
          </div>
          <div className="kpi-value">0 泄漏 · 0 异常</div>
          <div className="kpi-sub">
            {metrics.totalCompleted}/{summary.runs_count} 正常完结 · 真实实验作弊检出{" "}
            {metrics.totalCheats} 次（附真实 Docker 防作弊抓包演示）
          </div>
        </div>
      </section>

      {/* Interactive 5-Layer Architecture Flow */}
      <section className="arch-section">
        <div className="section-head">
          <div>
            <div className="section-kicker">SYSTEM ARCHITECTURE · 5 LAYERS</div>
            <h2 className="editorial-h2">五层可观测架构流（点击任意层级展开实现细节）</h2>
          </div>
          <span style={{ fontSize: 12, color: "var(--ink-muted)", display: "inline-flex", alignItems: "center", gap: 5 }}>
            <Layers size={14} />
            当前展开：{activeLayer.step} · {activeLayer.title}
          </span>
        </div>

        <div className="arch-flow">
          {ARCH_LAYERS.map((layer) => {
            const selected = layer.id === activeLayer.id;
            return (
              <button
                key={layer.id}
                type="button"
                className={`arch-node ${selected ? "selected" : ""}`}
                onClick={() => setActiveLayerId(layer.id)}
              >
                <span className="arch-step-num">{layer.step}</span>
                <span className="arch-node-title">{layer.title}</span>
                <span style={{ fontSize: 12, color: "var(--ink-muted)", lineHeight: 1.45 }}>
                  {layer.tagline}
                </span>
                <span className="arch-node-file">{layer.filePath.split(" · ")[0]}</span>
              </button>
            );
          })}
        </div>

        <div className="arch-detail-drawer">
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 6 }}>
              <span className="badge badge-blue badge-mono">{activeLayer.step}</span>
              <strong style={{ fontSize: 16 }}>{activeLayer.title}</strong>
              <span className="badge badge-mono">{activeLayer.filePath}</span>
            </div>
            <div className="section-kicker" style={{ marginTop: 10 }}>
              核心机制
            </div>
            <ul className="arch-list">
              {activeLayer.mechanisms.map((m, i) => (
                <li key={i}>{m}</li>
              ))}
            </ul>
          </div>

          <div className="interview-box">
            <div>
              <div className="section-kicker" style={{ color: "var(--green)" }}>
                安全与隔离边界
              </div>
              <p style={{ margin: "4px 0 0", fontSize: 13, color: "var(--ink)", lineHeight: 1.6 }}>
                {activeLayer.boundary}
              </p>
            </div>
            <div style={{ borderTop: "1px dashed var(--border-strong)", paddingTop: 10 }}>
              <div className="section-kicker" style={{ color: "var(--blue)" }}>
                工程取舍与面试要点
              </div>
              <p style={{ margin: "4px 0 0", fontSize: 13, color: "var(--ink-muted)", lineHeight: 1.6 }}>
                {activeLayer.takeaway}
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* 3 Real Empirical Discoveries */}
      <section style={{ marginBottom: 24 }}>
        <div className="section-head">
          <div>
            <div className="section-kicker">EMPIRICAL FINDINGS · SLICE 2</div>
            <h2 className="editorial-h2">三项真实实验发现（直面数据，不做包装）</h2>
          </div>
        </div>

        <div className="discoveries-grid">
          <div className="card discovery-card">
            <div>
              <span className="badge badge-red" style={{ marginBottom: 8 }}>
                发现 01 · 唯一失败根因
              </span>
              <div className="discovery-title">
                task_04__oneshot 失败真相：不是模型想错，而是多 1 个空格
              </div>
              <p className="discovery-body" style={{ marginTop: 8 }}>
                在 <span className="mono">task_04_mini_template_engine</span> 中，oneshot 可见测试{" "}
                <strong>4/4 全部通过</strong>，隐藏测试为 <strong>2 项失败 / 8 项通过</strong>。白盒回放揭示：模型发出的第 1 个{" "}
                <span className="mono">replace_in_file</span> 因 <span className="mono">old_text</span>{" "}
                逗号前多 1 个空格未命中而失败；单轮无反馈循环无法修正，而 text/ast 在多步循环中立即修复并全过。
              </p>
            </div>
            <div>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onJumpToRun("task_04_mini_template_engine__oneshot")}
              >
                打开 task_04__oneshot 现场轨迹
                <ArrowRight size={13} />
              </button>
            </div>
          </div>

          <div className="card discovery-card">
            <div>
              <span className="badge badge-blue" style={{ marginBottom: 8 }}>
                发现 02 · 消融反直觉结论
              </span>
              <div className="discovery-title">
                AST 符号定位的真实代价：12/12 调用 search_ast，整体多耗 +10.93% Token
              </div>
              <p className="discovery-body" style={{ marginTop: 8 }}>
                ast 模式在 <strong>12/12</strong> 个任务中均主动调用了 <span className="mono">search_ast</span>（共 13 次），在{" "}
                <span className="mono">task_04</span> 上省下 <strong>6,436 tok</strong>；但在 31–565 行中小型仓库里，模型仍调用了同样{" "}
                <strong>62 次</strong> <span className="mono">read_file</span>，总 Token 多耗{" "}
                <strong>+{metrics.astOverheadPct.toFixed(2)}%</strong>（输入 Token 增 <strong>+11.66%</strong>，占总增量 <strong>99.87%</strong>）。
              </p>
            </div>
            <div>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onNavigateTab("ablation")}
              >
                查看 12 任务 Token 消融对比
                <ArrowRight size={13} />
              </button>
            </div>
          </div>

          <div className="card discovery-card">
            <div>
              <span className="badge badge-amber" style={{ marginBottom: 8 }}>
                发现 03 · 护栏真救场
              </span>
              <div className="discovery-title">
                H1 护栏捕获 /tmp 意外清空（diff_capture_failed）→ 迁移工作区恢复 36/36
              </div>
              <p className="discovery-body" style={{ marginTop: 8 }}>
                Slice 2 首轮长跑期间 WSL2 <span className="mono">/tmp</span> 工作目录曾被意外清理，若无{" "}
                <span className="mono">finally</span> 阶段的 H1 采集护栏，空 diff 将被静默吞掉。护栏准确抛出{" "}
                <span className="mono">diff_capture_failed</span>，团队随即将挂载根目录迁至{" "}
                <span className="mono">/var/lib/tracecode_ws</span> 并重跑恢复完整 36/36 归档。
              </p>
            </div>
            <div>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onJumpToRun("demo_anticheat_ledger")}
              >
                查看真实 Docker 防作弊抓包演示
                <ArrowRight size={13} />
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* Audit Highlights Footer Strip */}
      {backendStress && (
        <section style={{ marginBottom: 24 }}>
          <div className="section-head">
            <div>
              <div className="section-kicker">BACKEND STRESS BENCHMARK · REAL INFRA</div>
              <h2 className="editorial-h2">后端高并发与可靠性压测摘要</h2>
            </div>
            <span className="badge badge-green badge-mono">
              <Database size={12} />
              {backendStress.storage_backend} + {backendStress.event_bus}
            </span>
          </div>
          <div className="stress-grid">
            <div className="card stress-card">
              <span className="kpi-label">并发写入吞吐</span>
              <span className="kpi-value" style={{ fontSize: 22 }}>
                {backendStress.mysql_concurrent_writes.throughput_qps.toFixed(1)} QPS
              </span>
              <span className="kpi-sub">
                {backendStress.mysql_concurrent_writes.total_traces} traces / {backendStress.mysql_concurrent_writes.workers} workers · p50 {backendStress.mysql_concurrent_writes.p50_ms.toFixed(1)}ms · p95 {backendStress.mysql_concurrent_writes.p95_ms.toFixed(1)}ms
              </span>
            </div>

            <div className="card stress-card">
              <span className="kpi-label">幂等风暴去重</span>
              <span className="kpi-value" style={{ fontSize: 22, color: "var(--green)" }}>
                {backendStress.idempotency_storm.duplicate_executions} 重复执行
              </span>
              <span className="kpi-sub">
                {backendStress.idempotency_storm.concurrent_requests} 并发 → {backendStress.idempotency_storm.unique_created} 创建 / {backendStress.idempotency_storm.deduplicated} 去重 · 冲突返回 {backendStress.idempotency_storm.param_mismatch_status}
              </span>
            </div>

            <div className="card stress-card">
              <span className="kpi-label">Redis Streams 无损重放</span>
              <span className="kpi-value" style={{ fontSize: 22, color: "var(--blue)" }}>
                {formatPct(backendStress.redis_streams_sse.lossless_replay_rate, 1)}
              </span>
              <span className="kpi-sub">
                {backendStress.redis_streams_sse.throughput_eps.toFixed(0)} ev/s · 断线 seq={backendStress.redis_streams_sse.disconnect_at_seq} 补发 {backendStress.redis_streams_sse.actual_replayed}/{backendStress.redis_streams_sse.expected_replayed}
              </span>
            </div>

            <div className="card stress-card">
              <span className="kpi-label">检查点续跑恢复率</span>
              <span className="kpi-value" style={{ fontSize: 22, color: "var(--green)" }}>
                {formatPct(backendStress.checkpoint_recovery.recovery_rate, 0)}
              </span>
              <span className="kpi-sub">
                成功恢复 {backendStress.checkpoint_recovery.recovered}/{backendStress.checkpoint_recovery.tested} 次中断运行
              </span>
            </div>
          </div>
        </section>
      )}

      <section>
        <div className="section-head">
          <div>
            <div className="section-kicker">INDEPENDENT AUDIT TRAIL</div>
            <h2 className="editorial-h2">独立代码与数据审计记录</h2>
          </div>
        </div>
        <div className="audit-strip">
          {auditHighlights.map((item) => (
            <div key={item.phase} className="card audit-item">
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                <strong style={{ fontSize: 13.5 }}>{item.phase}</strong>
                <span className="badge badge-green">{item.verdict}</span>
              </div>
              <p style={{ margin: 0, fontSize: 12.5, color: "var(--ink-muted)", lineHeight: 1.6 }}>
                {item.summary}
              </p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
