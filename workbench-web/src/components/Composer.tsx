import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ArrowUp, Compass, Scale, ShieldCheck, Square } from "lucide-react";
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
  placeholder?: string;
}

const PERMISSION_LABELS: Record<PermissionMode, string> = {
  default: "Ask before edits",
  accept_edits: "Auto-edit",
  plan_readonly: "Plan mode",
};

const STRATEGY_LABELS: Record<WorkbenchMode, string> = {
  auto: "Auto Router",
  text: "Text",
  explore: "Explore Subagent",
  ast: "AST",
  mock_honest: "Mock Honest",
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
  placeholder,
}: ComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const [slashIdx, setSlashIdx] = useState(0);

  const slashOpen = value.startsWith("/") && !value.includes("\n");
  const filteredCommands = useMemo(() => {
    if (!slashOpen) return [];
    const query = value.trim().toLowerCase();
    if (query === "/") return SLASH_COMMANDS;
    return SLASH_COMMANDS.filter(
      (c) =>
        c.command.startsWith(query) ||
        c.label.toLowerCase().includes(query.slice(1))
    );
  }, [slashOpen, value]);

  useEffect(() => {
    setSlashIdx(0);
  }, [value]);

  // Auto-resize textarea height smoothly.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value]);

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
    if (slashOpen && filteredCommands.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSlashIdx((i) => (i + 1) % filteredCommands.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setSlashIdx((i) => (i - 1 + filteredCommands.length) % filteredCommands.length);
        return;
      }
      if (e.key === "Escape") {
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
          rows={1}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder ?? "Ask TraceCode to explore, plan, edit, or test… (Type / for commands)"}
          disabled={disabled}
        />

        <div className="composer-toolbar">
          <div className="composer-pills">
            <label className="composer-pill-select" title="Permission mode">
              <ShieldCheck size={12} />
              <select
                value={permissionMode}
                onChange={(e) => onChangePermission(e.target.value as PermissionMode)}
                aria-label="Permission mode"
              >
                {(Object.keys(PERMISSION_LABELS) as PermissionMode[]).map((key) => (
                  <option key={key} value={key}>
                    {PERMISSION_LABELS[key]}
                  </option>
                ))}
              </select>
            </label>

            <label className="composer-pill-select" title="Routing strategy">
              <Compass size={12} />
              <select
                value={strategyMode}
                onChange={(e) => onChangeStrategy(e.target.value as WorkbenchMode)}
                aria-label="Strategy"
              >
                <option value="auto">{STRATEGY_LABELS.auto}</option>
                <option value="text">{STRATEGY_LABELS.text}</option>
                <option value="explore">{STRATEGY_LABELS.explore}</option>
                <option value="ast">{STRATEGY_LABELS.ast}</option>
                <option value="mock_honest">{STRATEGY_LABELS.mock_honest}</option>
              </select>
            </label>

            <button
              type="button"
              className={`composer-toggle-pill ${goalJudge ? "active" : ""}`}
              onClick={onToggleGoalJudge}
              title="Enable /goal judge rubric scoring"
            >
              <Scale size={12} />
              <span>/goal</span>
            </button>
          </div>

          <div className="composer-right">
            <div className="composer-telemetry tabular" title="Active context, tokens, and cache hit rate">
              {totalTokens > 0 && <span>{formatCompactTokens(totalTokens)} tok</span>}
              {cacheHitRate !== null && <span>· {formatPct(cacheHitRate, 0)} cache</span>}
              {contextChars > 0 && <span>· {(contextChars / 1000).toFixed(1)}k ch</span>}
            </div>

            {isRunning ? (
              <button
                type="button"
                className="send-btn stop"
                onClick={onStop}
                title="Stop run"
                aria-label="Stop run"
              >
                <Square size={12} fill="currentColor" />
              </button>
            ) : (
              <button
                type="button"
                className="send-btn"
                onClick={onSend}
                disabled={disabled || !value.trim()}
                title="Send (Enter)"
                aria-label="Send message"
              >
                <ArrowUp size={15} strokeWidth={2.2} />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
