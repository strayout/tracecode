import type { Profile } from "../utils/models";
import type { ModelTab } from "./ModelDialog";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ArrowUp, Check, ChevronDown, Settings2, GitCompareArrows, SlidersHorizontal, CirclePlus, ChevronsRight, Plus, Scale, ShieldCheck, Square, type LucideIcon } from "lucide-react";
import type { PermissionMode, SlashCommandDef, WorkbenchMode } from "../types";
import { formatCompactTokens, formatPct } from "../utils/format";
import { SLASH_COMMANDS, SlashMenu } from "./SlashMenu";

interface ComposerProps {
  value: string;
  onChange: (val: string) => void;
  onSend: () => void;
  onStop: () => void;
  onSlashCommand: (cmd: SlashCommandDef) => void;
  permissionMode: PermissionMode;
  onChangePermission: (mode: PermissionMode) => void;
  strategyMode: WorkbenchMode;
  onChangeStrategy: (mode: WorkbenchMode) => void;
  goalJudge: boolean;
  onToggleGoalJudge: () => void;
  disabled: boolean;
  isRunning: boolean;
  hasActiveRun: boolean;
  contextChars: number;
  totalTokens: number;
  cacheHitRate: number | null;
  starters: { id: string; title: string; subtitle: string; icon: LucideIcon }[];
  onStarter: (id: string) => void;
  profile?: Profile;
  profiles: Profile[];
  onSelectProfile: (profile: Profile) => void;
  onManage: (tab: ModelTab) => void;
  welcome: boolean;
  placeholder?: string;
}

const PERMISSION_LABELS: Record<PermissionMode, string> = {
  default: "修改前询问",
  accept_edits: "自动接受编辑",
  plan_readonly: "只读规划",
};

const STRATEGY_LABELS: Record<WorkbenchMode, string> = {
  auto: "自动路由",
  dynamic: "按需升级工具",
  text: "文本模式",
  explore: "子代理探索",
  ast: "语法树分析",
  mock_honest: "模拟运行",
};

export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  onSlashCommand,
  permissionMode,
  onChangePermission,
  strategyMode,
  onChangeStrategy,
  goalJudge,
  onToggleGoalJudge,
  disabled,
  isRunning,
  hasActiveRun,
  contextChars,
  totalTokens,
  cacheHitRate,
  placeholder, profile, profiles, onSelectProfile, onManage, welcome, starters, onStarter,
}: ComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const [menu, setMenu] = useState<"tasks" | "strategy" | "profiles" | null>(null);
  const toolbar = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menu) return;
    const outside = (e: PointerEvent) => {
      if (!toolbar.current?.contains(e.target as Node)) setMenu(null);
    };
    const escape = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") setMenu(null);
    };
    window.addEventListener("pointerdown", outside);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("pointerdown", outside);
      window.removeEventListener("keydown", escape);
    };
  }, [menu]);
  const [slashIdx, setSlashIdx] = useState(0);

  const slashOpen = value.startsWith("/") && !value.includes("\n");
  const filteredCommands = useMemo(() => {
    if (!slashOpen || menu) return [];
    const query = value.trim().toLowerCase();
    if (query === "/") return SLASH_COMMANDS;
    return SLASH_COMMANDS.filter(
      (c) =>
        c.command.startsWith(query) ||
        c.label.toLowerCase().includes(query.slice(1))
    );
  }, [slashOpen, value, menu]);

  useEffect(() => {
    setSlashIdx(0);
  }, [value]);

  // Auto-resize textarea height smoothly.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value, welcome]);

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
    if (slashOpen && filteredCommands.length > 0) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const delta = e.key === "ArrowDown" ? 1 : -1;
        setSlashIdx(i => {
          for (let n = 1; n <= filteredCommands.length; n++) {
            const j = (i + n * delta + filteredCommands.length) % filteredCommands.length;
            if (!filteredCommands[j].requiresRun || hasActiveRun) return j;
          }
          return i;
        });
        return;
      }
      if (e.key === "Escape") {
        e.stopPropagation();
        e.preventDefault();
        onChange("");
        return;
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        const chosen = filteredCommands[Math.min(slashIdx, filteredCommands.length - 1)];
        if (chosen && !(chosen.requiresRun && !hasActiveRun)) {
          onSlashCommand(chosen);
        }
        return;
      }
    }

    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!disabled && !isRunning && value.trim()) {
        onSend();
      }
    }
  };

  return (
    <div className="composer-wrap">
      {slashOpen && filteredCommands.length > 0 && (
        <SlashMenu
          items={filteredCommands}
          activeIndex={slashIdx}
          hasActiveRun={hasActiveRun}
          onHover={setSlashIdx}
          onSelect={onSlashCommand}
        />
      )}

      <div className="composer-box">
        <textarea
          ref={textareaRef}
          className="composer-textarea"
          aria-label="任务描述"
          rows={welcome ? 2 : 1}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder ?? "描述任务，输入 / 查看命令"}
          disabled={disabled}
        />

        <div className="composer-toolbar" ref={toolbar}>
          {menu === "tasks" && <div className="compose-menu starter-menu">
            {starters.map(card => <button type="button" key={card.id} title={card.subtitle}
              onClick={() => { setMenu(null); onStarter(card.id); }}>
              <card.icon size={16}/>{card.title}
            </button>)}
            <button type="button" onClick={() => { onToggleGoalJudge(); setMenu(null); }} aria-pressed={goalJudge}>
              <Scale size={16}/>目标检查{goalJudge && <Check size={14}/>}
            </button>
          </div>}
          {menu === "profiles" && <div className="compose-menu profiles-menu">
            <div className="menu-caption">选择模型 · 下一轮生效</div>
            <div className="profile-options">{profiles.map(p =>
              <button key={p.id} type="button" disabled={!p.configured} title={p.base_url || p.name}
                onClick={() => { onSelectProfile(p); setMenu(null); }}>
                <span className="truncate">{p.model}<small>{p.name}{!p.configured && " · 未配置"}</small></span>
                {strategyMode !== "mock_honest" && p.id === profile?.id && <Check size={15}/>}
              </button>
            )}</div>
            <button onClick={() => { setMenu(null); onManage("add"); }}><CirclePlus size={15}/>添加模型</button>
            <button onClick={() => { setMenu(null); onManage("compare"); }}><GitCompareArrows size={15}/>多模型对比</button>
            <button onClick={() => { setMenu(null); onManage("models"); }}><Settings2 size={15}/>管理模型与密钥</button>
          </div>}
          {menu === "strategy" && <div className="compose-menu strategy-menu">
            <div className="menu-caption">执行策略</div>
            {(Object.keys(STRATEGY_LABELS) as WorkbenchMode[]).map(mode =>
              <button type="button" key={mode} aria-pressed={strategyMode === mode}
                onClick={() => { onChangeStrategy(mode); setMenu(null); }}>
                {STRATEGY_LABELS[mode]}{strategyMode === mode && <Check size={14}/>}
              </button>)}
          </div>}
          <div className="composer-pills">
            <button type="button" className="icon-btn add-task" aria-expanded={menu === "tasks"}
              title="快捷任务与目标检查" aria-label="快捷任务与目标检查"
              onClick={() => setMenu(menu === "tasks" ? null : "tasks")}><Plus size={20}/></button>
            <label className="composer-pill-select" title="编辑权限" data-mode={permissionMode}>
              {permissionMode === "accept_edits" ? <ChevronsRight size={17}/> : <ShieldCheck size={15}/>}
              <select
                value={permissionMode}
                onChange={(e) => onChangePermission(e.target.value as PermissionMode)}
                aria-label="编辑权限"
              >
                {(Object.keys(PERMISSION_LABELS) as PermissionMode[]).map((key) => (
                  <option key={key} value={key}>
                    {PERMISSION_LABELS[key]}
                  </option>
                ))}
              </select>
              <ChevronDown size={13} />
            </label>

            {goalJudge && <button type="button" className="icon-btn goal-active" title="关闭目标检查" aria-label="关闭目标检查" onClick={onToggleGoalJudge}><Scale size={15}/></button>}
          </div>
          <div className="composer-right">
            <button className="icon-btn strategy-trigger" type="button" aria-expanded={menu === "strategy"}
              aria-label="执行策略" title={"执行策略 · " + STRATEGY_LABELS[strategyMode]}
              onClick={() => setMenu(menu === "strategy" ? null : "strategy")}>
              <SlidersHorizontal size={15}/>
            </button>
            <button className="model-strategy" type="button" aria-expanded={menu === "profiles"}
              aria-label="选择模型" title={profile ? profile.name + " · " + profile.model : "选择模型"}
              onClick={() => setMenu(menu === "profiles" ? null : "profiles")}>
              <span className="truncate">{strategyMode === "mock_honest" ? "模拟运行" :
                profile?.configured ? profile.model : "选择模型"}</span><ChevronDown size={14}/>
            </button>
            <div className="composer-telemetry tabular" title="用量、缓存命中率及上下文长度">
              {totalTokens > 0 && <span>{formatCompactTokens(totalTokens)} Token</span>}
              {cacheHitRate !== null && <span>· {formatPct(cacheHitRate, 0)} 缓存</span>}
              {contextChars > 0 && <span>· {(contextChars / 1000).toFixed(1)}k 字符</span>}
            </div>

            {isRunning ? (
              <button
                type="button"
                className="send-btn stop"
                onClick={onStop}
                title="停止运行"
                aria-label="停止运行"
              >
                <Square size={15} fill="currentColor" />
              </button>
            ) : (
              <button
                type="button"
                className="send-btn"
                onClick={onSend}
                disabled={disabled || !value.trim()}
                title="发送（Enter）"
                aria-label="发送消息"
              >
                <ArrowUp size={19} strokeWidth={2.2} />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
