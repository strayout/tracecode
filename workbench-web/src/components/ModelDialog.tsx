import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowUpRight, Check, CirclePlus, GitCompareArrows, Loader2, RefreshCw, Trash2, X } from "lucide-react";
import { profilesRequest, type Catalog, type Profile, type Result } from "../utils/models";
import "./ModelDialog.css";

export type ModelTab = "models" | "add" | "compare";
type Props = {
  tab: ModelTab;
  catalog: Catalog;
  selected: string;
  onChange: (next: Catalog) => void;
  onSelect: (profile: Profile) => void;
  onClose: () => void;
};

const tabs = { models: "我的模型", add: "添加模型", compare: "多模型对比" } as const;
const protocols = {auto: "自动识别", chat: "Chat Completions", responses: "Responses"};
const samples = [
  ["代码审查", "请审查以下 Python 函数，解释潜在错误，并给出最小修复和两个测试。\n\ndef append_item(item, items=[]):\n    items.append(item)\n    return items"],
  ["边界测试", "为半开区间 [start, end) 的重叠判断设计 5 个有区分度的测试，给出输入和期望结果。"],
  ["实现方案", "设计一个可重试的任务队列，说明如何防止重复写入和恢复中断任务。限 200 字。"],
];
const uniqueIds = (text: string) => [...new Set(text.split(/[\s,，]+/).filter(Boolean))];
const errorText = (e: unknown) => e instanceof Error ? e.message : "操作失败，请重试。";

export function ModelDialog({ tab: initial, catalog, selected, onChange, onSelect, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [tab, setTab] = useState(initial);
  const [name, setName] = useState("");
  const [base, setBase] = useState("");
  const [key, setKey] = useState("");
  const [mode, setMode] = useState("auto");
  const [modelText, setModelText] = useState("");
  const [rates, setRates] = useState(["", ""]);
  const [available, setAvailable] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [remove, setRemove] = useState("");
  const [prompt, setPrompt] = useState(samples[0][1]);
  const [results, setResults] = useState<Result[]>([]);
  const [checked, setChecked] = useState(() => catalog.profiles.filter(p => p.configured)
    .sort((a,b) => Number(b.id === selected) - Number(a.id === selected)).slice(0, 2).map(p => p.id));
  const ids = uniqueIds(modelText);
  const credentials = () => ({ base_url: base.trim(), api_key: key.trim() });

  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);

  async function action(label: string, task: () => Promise<void>) {
    if (busy) return;
    setBusy(label);
    setError("");
    try { await task(); }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(""); }
  }
  function save(e: FormEvent) {
    e.preventDefault();
    void action("save", async () => {
      const added = await profilesRequest<Profile[]>("", {
        ...credentials(), name: name.trim(), api_mode: mode, models: ids,
        input_rate: rates[0] === "" ? null : Number(rates[0]),
        output_rate: rates[1] === "" ? null : Number(rates[1]),
      });
      setKey("");
      onChange({...catalog, profiles: [...catalog.profiles, ...added]});
      onSelect(added[0]);
    });
  }
  function discover() {
    void action("discover", async () => {
      const data = await profilesRequest<{models: string[]}>("/discover", credentials());
      setAvailable(data.models);
      setQuery("");
    });
  }
  function compare() {
    void action("compare", async () => {
      setResults([]);
      const responses = await profilesRequest<Result[]>("/compare", {profile_ids: checked, prompt});
      setResults(responses);
    });
  }
  function forget(p: Profile) {
    if (remove !== p.id) { setRemove(p.id); return; }
    void action("remove", async () => {
      await profilesRequest("/" + p.id, undefined, "DELETE");
      onChange({...catalog, profiles: catalog.profiles.filter(row => row.id !== p.id)});
      setChecked(old => old.filter(id => id !== p.id));
      setResults([]);
      setRemove("");
    });
  }
  function go(next: ModelTab) {
    setTab(next);
    setError("");
    setRemove("");
    if (next !== "add") { setKey(""); setAvailable([]); }
  }
  return (
    <dialog className="model-dialog" ref={dialog} aria-label="模型与服务"
      onCancel={e => { e.preventDefault(); if (!busy) onClose(); }}
      onKeyDown={e => e.stopPropagation()}>
      <header><h2>模型与服务</h2>
        <button className="icon-btn" aria-label="关闭模型设置" disabled={!!busy} onClick={onClose}><X size={18}/></button>
      </header>
      <nav>{(Object.keys(tabs) as ModelTab[]).map(t =>
        <button key={t} aria-pressed={tab === t} disabled={!!busy} onClick={() => go(t)}>{tabs[t]}</button>)}
      </nav>
      <div className="model-body">
        {error && <p role="alert" className="model-error">{error}</p>}
        {tab === "models" && <>
          <p className="model-note">选中的模型用于下一轮任务。继续已有会话时，新服务将收到近期对话摘要和任务所需的项目内容。</p>
          {catalog.profiles.map(p => <div className="profile-row" key={p.id}>
            <div className="profile-desc">
              <strong>{p.model}</strong>
              <small>{p.name} · {protocols[p.api_mode]}{p.base_url && " · " + p.base_url}</small>
              <small>{p.input_rate == null ? "未配置费率" : "每百万 Token　输入 ¥" + p.input_rate + "　输出 ¥" + p.output_rate}</small>
            </div>
            {!p.configured ? <small>未配置</small> :
              <button className="md-soft" disabled={!!busy} onClick={() => onSelect(p)}>
                {p.id === selected ? <><Check size={14}/>当前</> : "使用"}</button>}
            {p.id !== "default" && <button className="md-delete" title="删除模型配置" aria-label={"删除 " + p.model}
              disabled={!!busy} onClick={() => forget(p)}>{remove === p.id ? "确认删除" : <Trash2 size={15}/>}</button>}
          </div>)}
          <button className="md-soft" onClick={() => go("add")}><CirclePlus size={15}/>添加模型</button>
        </>}
        {tab === "add" && <form onSubmit={save} autoComplete="off">
          <fieldset disabled={!!busy}>
            <p className="model-note">支持 OpenAI 兼容接口。可连接多家服务，也可以在同一地址下添加多个模型。</p>
            <div className="md-pair">
              <label>服务名称（可选）<input placeholder="例如，个人中转" value={name} maxLength={48} onChange={e => setName(e.target.value)}/></label>
              <label>接口协议<select value={mode} onChange={e => setMode(e.target.value)}>
                {Object.entries(protocols).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
              </select></label>
            </div>
            <label>服务地址（Base URL）
              <input required type="url" value={base} placeholder="https://api.example.com/v1" autoComplete="off"
                onChange={e => { setBase(e.target.value); setAvailable([]); setKey(""); }}/></label>
            <label>API Key
              <input type="password" required autoComplete="new-password" value={key} placeholder="仅填写当前地址对应的密钥"
                onChange={e => { setKey(e.target.value); setAvailable([]); }}/></label>
            <small>{catalog.storage === "windows" ? "配置由当前 Windows 用户加密保存。" : "配置仅在当前服务进程中有效，重启后需重新填写。"} 更改地址会清空密钥。</small>
            <div className="md-line"><label htmlFor="model-ids">模型 ID</label>
              <button type="button" className="md-link" disabled={!key.trim() || !base.trim()} onClick={discover}>
                <RefreshCw size={13} className={busy === "discover" ? "spin" : ""}/>从服务读取模型</button></div>
            <input id="model-ids" required placeholder="输入模型 ID，多个用逗号分隔" value={modelText} onChange={e => setModelText(e.target.value)}/>
            {!!available.length && <div className="discovery">
              <input aria-label="搜索模型" placeholder={"搜索 " + available.length + " 个可用模型"} value={query} onChange={e => setQuery(e.target.value)}/>
              <div>{available.filter(m => m.toLowerCase().includes(query.toLowerCase())).map(m =>
                <button type="button" key={m} aria-pressed={ids.includes(m)}
                  onClick={() => setModelText((ids.includes(m) ? ids.filter(x => x !== m) : [...ids, m]).join(", "))}>
                  {ids.includes(m) && <Check size={13}/>}{m}
                </button>)}</div>
            </div>}
            <details><summary>估算费用（可选，人民币 / 百万 Token）</summary>
              <div className="md-pair">{["输入单价", "输出单价"].map((label,i) =>
                <label key={label}>{label}<input type="number" min="0" max="1000000" step="any" value={rates[i]}
                  placeholder="未配置" onChange={e => setRates(rates.map((v,j) => j === i ? e.target.value : v))}/></label>)}</div>
              <small>同批模型共用费率。不同价格请分批添加，不计缓存折扣。</small>
            </details>
            <div className="md-actions"><small>保存后使用第一个模型，不自动发起推理。</small>
              <button className="md-primary" disabled={!ids.length || !!busy}>{busy === "save" ? "保存中…" : "保存并使用"}</button></div>
          </fieldset>
        </form>}
        {tab === "compare" && <>
          <p className="model-note">选择 1 至 4 个模型试答同一问题。只发送下面的文本，不带文件和对话历史，不调用工具。每个模型请求最多输出 512 Token，按服务商规则计费。</p>
          <fieldset disabled={!!busy}>
            <div className="compare-options">
              {catalog.profiles.filter(p => p.configured).map(p =>
                <label key={p.id}><input type="checkbox" checked={checked.includes(p.id)}
                  disabled={!checked.includes(p.id) && checked.length >= 4}
                  onChange={e => { setResults([]); setChecked(e.target.checked ? [...checked, p.id] : checked.filter(id => id !== p.id)); }}/>
                  <span>{p.model} <small>{p.name}</small></span></label>)}
              <button className="md-link" onClick={() => go("add")}><CirclePlus size={14}/>添加模型</button>
            </div>
            <div className="md-samples">{samples.map(([label,value]) =>
              <button key={label} className="md-soft" onClick={() => {setPrompt(value);setResults([]);}}>{label}</button>)}</div>
            <textarea aria-label="对比提示词" rows={5} maxLength={8000} value={prompt} onChange={e => {setPrompt(e.target.value);setResults([]);}}/>
            <div className="md-actions"><small>已选择 {checked.length} 个模型</small>
              <button className="md-primary" disabled={!checked.length || !prompt.trim() || !!busy} onClick={compare}>
                {busy ? <Loader2 size={15} className="spin"/> : <GitCompareArrows size={15}/>}
                {busy ? "等待模型回复…" : checked.length === 1 ? "试运行" : "开始对比"}</button></div>
          </fieldset>
          <section className="compare-results" aria-live="polite">{results.map(r => {
            const profile = catalog.profiles.find(p => p.id === r.profile_id);
            return <article key={r.profile_id}>
              <strong>{r.model}</strong><small>{r.name} · {(r.duration_ms/1000).toFixed(2)} 秒</small>
              {r.ok ? <>
                <small>{r.usage?.total_tokens ? "输入 " + r.usage.prompt_tokens + " / 输出 " + r.usage.completion_tokens + " Token" : "服务未返回用量"}
                  {"　"}{r.cost_cny == null ? "费用未知" : "约 ¥" + r.cost_cny.toFixed(5)}</small>
                <pre>{r.text}</pre>
                {profile && <button className="md-link" onClick={() => onSelect(profile)}>在工作台使用<ArrowUpRight size={14}/></button>}
              </> : <p className="model-error">{r.error}</p>}
            </article>;
          })}</section>
        </>}
      </div>
    </dialog>
  );
}
