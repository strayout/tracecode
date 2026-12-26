import type { SlashCommandDef } from "../types";

export const SLASH_COMMANDS: SlashCommandDef[] = [
  { command: "/plan", label: "Plan mode", description: "Switch to read-only planning mode" },
  {
    command: "/compact",
    label: "Compact context",
    description: "Run context compaction on active run",
    requiresRun: true,
  },
  { command: "/diff", label: "Show changes", description: "Open Changes & Diff inspector" },
  { command: "/test", label: "Run tests", description: "Ask agent to run project tests and summarize" },
  {
    command: "/apply",
    label: "Preview apply",
    description: "Preview applying current patch to local project",
    requiresRun: true,
  },
  {
    command: "/rollback",
    label: "Rollback patch",
    description: "Open Changes to confirm restoration of the backup",
    requiresRun: true,
  },
  { command: "/clear", label: "New thread", description: "Clear active view and start a fresh thread" },
  { command: "/cost", label: "Checks & cost", description: "Open latency, token cache, and checks tab" },
  { command: "/explore", label: "Explore strategy", description: "Switch strategy to Explore Subagent" },
  { command: "/goal", label: "Toggle goal judge", description: "Enable or disable /goal rubric evaluation" },
];

interface SlashMenuProps {
  items: SlashCommandDef[];
  activeIndex: number;
  hasActiveRun: boolean;
  onSelect: (cmd: SlashCommandDef) => void;
  onHover: (idx: number) => void;
}

export function SlashMenu({
  items,
  activeIndex,
  hasActiveRun,
  onSelect,
  onHover,
}: SlashMenuProps) {
  if (items.length === 0) return null;

  return (
    <div className="slash-menu" role="listbox" aria-label="Slash commands">
      {items.map((item, idx) => {
        const disabled = Boolean(item.requiresRun && !hasActiveRun);
        return (
          <button
            key={item.command}
            type="button"
            role="option"
            aria-selected={idx === activeIndex}
            className={`slash-item ${idx === activeIndex ? "active" : ""} ${
              disabled ? "disabled" : ""
            }`}
            onMouseEnter={() => onHover(idx)}
            onMouseDown={(e) => {
              e.preventDefault();
              if (!disabled) onSelect(item);
            }}
          >
            <span className="slash-cmd mono">{item.command}</span>
            <span className="slash-label">{item.label}</span>
            <span className="slash-desc">{item.description}</span>
          </button>
        );
      })}
    </div>
  );
}
