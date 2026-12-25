import { useMemo, useState } from "react";
import {
  ArrowRight,
  BarChart3,
  CheckCircle2,
  Cpu,
  Layers,
  PlayCircle,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { AuditHighlight, BenchmarkSummary, TabKey } from "../types";
import { formatCny, formatInt, formatPct } from "../utils/format";

interface OverviewTabProps {
  summary: BenchmarkSummary;
  auditHighlights: AuditHighlight[];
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
    title: "控制面与状态机",
    filePath: "tracecode/server/app.py · manager.py · runtime/store.py",
    tagline: "FastAPI + SQLite + SSE 实时事件流 + 幂等去重",
    mechanisms: [
      "RunManager 维护线程安全 LiveRunState，通过 asyncio.Queue 桥接后台同步执行线程与异步 SSE 事件流。",
      "支持 client_request_id 双层幂等去重（内存表 + SQLite），防止前端重试触发重复 LLM 计费。",
      "高危写工具挂起于 threading.Event（WAITING_APPROVAL，180s 超时保护），审批决定经 POST /api/runs/{id}/approve 注入。",
    ],
    boundary: "控制面只负责调度、落盘与审批门禁，绝不直接在宿主机执行待测仓库代码。",
    takeaway:
      "为什么不直接用框架内置回调？把 Agent 状态机显式建模为 PENDING → RUNNING → WAITING_APPROVAL → COMPLETED/ABORTED，才能支持刷新重连回放（replay_full）和可审计的人机审批。",
  },
  {
    id: "agent-loop",
    step: "LAYER 02",
    title: "纯 Python Agent 主循环",
    filePath: "tracecode/runtime/loop.py · llm/openai_client.py",
    tagline: "零黑盒框架依赖 · 四重运行时护栏",
    mechanisms: [
      "预算硬护栏：max_steps、max_tokens（在执行工具和接受最终回答前判定）与 context_char_budget 渐进压缩（保留最近 4 条 → 1 条）。",
      "死循环熔断：单工具指纹与多工具批次指纹连续重复 3 次触发 repeat_loop_detected 熔断，第 2 次注入策略切换提示。",
      "原生 Responses API 项顺序保真（_responses_items），并在 finally 阶段强制采集 patch_diff（失败则标记 diff_capture_failed，绝不静默伪造通过）。",
    ],
    boundary: "所有模型输入输出、工具耗时、上下文字符数与护栏事件均逐拍落盘为结构化 StepRecord。",
    takeaway:
      "手写 ~380 行纯 Python 主循环比套用重框架更容易排查边界事故：Slice 2 中正是 H1 diff_capture_failed 护栏第一时间抓出 /tmp 丢失，避免静默产出空补丁。",
  },
  {
    id: "tool-contract",
    step: "LAYER 03",
    title: "工具契约层",
    filePath: "tracecode/tools/filesystem.py · ast_tools.py · execution.py",
    tagline: "强契约局部编辑 + Python AST 符号检索",
    mechanisms: [
      "replace_in_file 强制 old_text 在目标文件内唯一精确匹配；未命中时返回附近行号上下文，避免行号漂移破坏代码。",
      "search_ast 基于标准库 ast 解析类/函数签名与精确起止行号，与 search_text 形成可控消融变量。",
      "统一输出截断标记（truncated: true）与路径规范化检查（validate_rel_path），阻断 .. 路径穿越与越界写入。",
    ],
    boundary: "工具层不持有宿主机路径权限，所有文件读写与测试命令均代理至沙箱抽象接口 SandboxBackend。",
    takeaway:
      "task_04__oneshot 证明了强契约工具的双刃剑：严格匹配防住了静默误改，但在单轮无反馈模式下，仅多 1 个空格就会导致补丁未生效，而多步循环允许模型读报错后立刻自修。",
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
    title: "双阶段防作弊评测器",
    filePath: "tracecode/eval/harness.py · eval/benchmark.py",
    tagline: "Stage A Diff 策略审计 + Stage B 干净容器隐藏回归",
    mechanisms: [
      "Stage A：对 Agent 产出的标准 Git 补丁执行策略审计，解析真实修改文件清单并校验 diff 头防伪造；凡触碰 tests/ 目录即判 cheating_detected=true。",
      "Stage B：丢弃 Agent 工作区，在全新干净容器重新解压原始仓库、git apply --binary 补丁，随后分别执行可见测试与 Agent 从未见过的隐藏测试集。",
      "同时核算精确人民币估价（输入/输出分项单价）、localized_correct 定位命中率与成对模式消融差值。",
    ],
    boundary: "隐藏测试集全程不存在于 Agent 沙箱内，仅在评测阶段注入干净容器，从物理上消除「读题过关」或「改测试作弊」。",
    takeaway:
      "只看沙箱内 pytest exit=0 极易被欺骗：demo_anticheat_ledger 展示了改弱断言即可通过可见测试，但会在 Stage A + Stage B 双重防线下被立即捕获。",
  },
];

export function OverviewTab({
  summary,
  auditHighlights,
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
            TRACECODE · OBSERVABLE CODING AGENT RUNTIME
          </div>
          <h1 className="editorial-h1">
            可观测、可控、可复现的编程 Agent 运行时与消融评测台
          </h1>
          <p className="hero-lead">
            基于纯 Python 状态机、WSL2 Docker 硬化沙箱与双阶段防作弊评测构建。完整归档{" "}
            <strong className="tabular">{summary.tasks_count}</strong> 道多文件修复任务 ×{" "}
            <strong className="tabular">{summary.modes.length}</strong> 种执行模式共{" "}
            <strong className="tabular">{summary.runs_count}</strong> 次真实{" "}
            <span className="mono">{summary.models[0] || "gpt-6.3-astra"}</span> 实验轨迹，支持零后端离线白盒回放与实时 HITL 审批。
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
          <div className="section-kicker">BENCHMARK SNAPSHOT · SLICE 2</div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>基座模型</span>
            <span className="mono" style={{ fontWeight: 600 }}>
              {summary.models.join(", ")}
            </span>
          </div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>隔离沙箱</span>
            <span className="mono" style={{ fontWeight: 600 }}>
              {summary.sandbox_backends.join(", ")}
            </span>
          </div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>实验规模</span>
            <span className="tabular" style={{ fontWeight: 600 }}>
              {summary.tasks_count} 任务 × {summary.modes.length} 模式 = {summary.runs_count} 真实运行 + 1 演示
            </span>
          </div>
          <div className="hero-meta-row">
            <span style={{ color: "var(--ink-muted)" }}>代码定位命中率</span>
            <span className="badge badge-green tabular">
              {formatPct(metrics.text?.localized_rate, 0)} (36/36)
            </span>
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
