import { useState } from "react";
import { ArrowUpRight, ChevronDown, Download } from "lucide-react";
import archive from "../../../benchmarks/holdout/evidence.json";
import probe from "../../../benchmarks/holdout/compatibility.json";
import { formatCny, formatDuration, formatInt } from "../utils/format";
import "./HoldoutPanel.css";

const {protocol, runs} = archive;
type Attempt = (typeof runs)[number];
const names: Record<string, string> = {
  humanize_329: "文件大小跨单位舍入",
  "more-itertools-1276": "反转非整数步长区间",
  "parse-223": "时间戳的微秒精度",
};
const cost = ({usage}: Attempt) =>
  (usage.prompt_tokens * protocol.pricing_cny_per_1m.input +
   usage.completion_tokens * protocol.pricing_cny_per_1m.output) / 1e6;
const solved = (r: Attempt) => r.status === "completed" && r.original_verdict.regression_pass;
const totals = protocol.modes.map(mode => {
  const subset = runs.filter(r => r.mode === mode);
  const count = subset.filter(solved).length;
  const total = subset.reduce((c, r) => c + cost(r), 0);
  return {mode, count, n: subset.length, total, perSolve: count ? total / count : null};
});
const matched = runs.filter(r => Object.entries(r.original_verdict).every(([key,value]) =>
  r.replay_verdict[key as keyof typeof r.replay_verdict] === value)).length;
const download = "data:application/json;charset=utf-8," + encodeURIComponent(JSON.stringify(archive, null, 2));
const versions = ["base", "upstream", "text", "ast"] as const;

function Compatibility() {
  return (
    <details className="ho-compat">
      <summary>追加检查 · humanize 的上游修复与 text 补丁均在 3 种自定义格式上抛出异常</summary>
      <p>阅读补丁后追加，未计入原始评分。对同一组输入分别运行修改前的源码、上游合并版本与两份模型补丁。</p>
      <div className="ho-table">
        <table>
          <thead><tr><th>字节数</th><th>格式</th><th>修改前</th><th>上游修复</th><th>TEXT</th><th>AST</th></tr></thead>
          <tbody>{probe.cases.map(([size, fmt], index) =>
            <tr key={index}><td>{size}</td><td>{fmt}</td>
              {versions.map(version => {
                const item = probe.outputs[version][index];
                return <td key={version} className={"error" in item ? "ho-bad" : ""}>
                  {"error" in item ? item.error : item.value}
                </td>;
              })}
            </tr>
          )}</tbody>
        </table>
      </div>
    </details>
  );
}
const metrics = {
  tokens: {label: "Token", value: (r: Attempt) => r.usage.total_tokens, format: formatInt},
  price: {label: "估价", value: cost, format: (v: number) => formatCny(v, 3)},
  time: {label: "用时", value: (r: Attempt) => r.duration_sec, format: formatDuration},
};

function Evidence({ run }: { run: Attempt }) {
  const result = run.original_verdict;
  return (
    <div className="ho-detail">
      <div><b>{run.mode.toUpperCase()}</b> · {run.steps_count} 步 · {formatDuration(run.duration_sec)} · {formatCny(cost(run), 3)}</div>
      <div>可见 {result.visible_pass ? "通过" : "失败"} · 隐藏 {result.hidden_pass ? "通过" : "失败"} · {run.stop_reason}</div>
      <div className="mono">SHA-256 {run.patch_sha256.slice(0, 16)}…</div>
      <details>
        <summary>查看工具调用与补丁</summary>
        <ol>{run.tools.map((calls, i) => <li key={i}>{calls.join(" + ") || "无工具调用"}</li>)}</ol>
        <pre tabIndex={0}>{run.patch_diff || "未生成补丁"}</pre>
      </details>
    </div>
  );
}

export function HoldoutPanel() {
  const [metric, selectMetric] = useState<keyof typeof metrics>("tokens");
  const [expanded, expand] = useState("");
  const measure = metrics[metric];
  const max = Math.max(1, ...runs.map(measure.value));
  return (
    <section className="card ho" aria-label="上游留出集">
      <div className="ho-head">
        <div>
          <div className="section-kicker">HOLDOUT · {protocol.model} · {matched}/{runs.length} 判定复现</div>
          <h2>新仓库里的同题对照</h2>
          <p>每个 PR 各跑一次。成功要求正常结束并通过可见、隐藏测试。点开任务查看补丁。</p>
        </div>
        <a className="ho-download" download="tracecode-holdout.json" href={download}>
          <Download size={14}/> 导出证据
        </a>
      </div>
      <div className="ho-toolbar">
        {totals.map(t => <span key={t.mode}>
          <b className={"ho-" + t.mode}>{t.mode.toUpperCase()}</b> 成功 {t.count}/{t.n} · 每次成功 {formatCny(t.perSolve, 3)}
        </span>)}
        <div className="ho-switch" role="group" aria-label="比较指标">
          {(Object.keys(metrics) as (keyof typeof metrics)[]).map(m =>
            <button key={m} aria-pressed={m === metric} onClick={() => selectMetric(m)}>{metrics[m].label}</button>
          )}
        </div>
      </div>
      {protocol.tasks.map(task => {
        const pair = protocol.modes.map(m => runs.find(r => r.task_id === task.task_id && r.mode === m)!);
        const open = expanded === task.task_id;
        return <div className="ho-row" key={task.task_id}>
          <button className="ho-toggle" aria-expanded={open} onClick={() => expand(open ? "" : task.task_id)}>
            <span className="ho-task"><b>{names[task.task_id] ?? task.task_id}</b><small>{task.repository.split("/").pop()} #{task.pull_request.split("/").pop()}</small></span>
            <span className="ho-bars">{pair.map(run =>
              <span key={run.mode} className={"ho-track ho-" + run.mode}>
                <b>{run.mode.toUpperCase()}</b>
                <span className="ho-lane"><span style={{width: (100 * measure.value(run) / max) + "%"}} /></span>
                <span className="tabular">{measure.format(measure.value(run))}</span>
                <span className={solved(run) ? "ho-ok" : "ho-bad"}>{solved(run) ? "成功" : run.original_verdict.regression_pass ? "仅过测" : "未通过"}</span>
              </span>
            )}</span>
            <ChevronDown size={15} style={{transform: open ? "rotate(180deg)" : undefined}}/>
          </button>
          {open && <div className="ho-drawer">
            <a href={task.pull_request} target="_blank" rel="noreferrer">{task.repository} · 上游 PR <ArrowUpRight size={13}/></a>
            <div className="ho-pair">{pair.map(run => <Evidence key={run.mode} run={run}/>)}</div>
          </div>}
        </div>;
      })}
      <Compatibility />
      <p className="ho-note">同一 Docker 镜像 · 每次 {protocol.max_steps} 步 / {formatInt(protocol.max_tokens)} Token · 估价计入失败尝试，未扣缓存折扣。单次观测仅描述这组任务。</p>
    </section>
  );
}
