import { useEffect, useRef } from "react";
import type { SlashCommandDef } from "../types";

export const SLASH_COMMANDS: SlashCommandDef[] = [
  { command: "/plan", label: "只读规划", description: "先分析项目，暂不修改" },
  {
    command: "/compact",
    label: "压缩上下文",
    description: "压缩当前任务的上下文",
    requiresRun: true,
  },
  { command: "/diff", label: "查看变更", description: "查看补丁与文件差异" },
  { command: "/test", label: "运行测试", description: "运行项目测试并汇总结果" },
  {
    command: "/apply",
    label: "预览应用",
    description: "预览补丁对本地项目的影响",
    requiresRun: true,
  },
  {
    command: "/rollback",
    label: "回滚补丁",
    description: "在变更面板中确认恢复备份",
    requiresRun: true,
  },
  { command: "/clear", label: "新建会话", description: "结束当前视图，开始新会话" },
  { command: "/cost", label: "检查与费用", description: "查看耗时、缓存与测试记录" },
  { command: "/explore", label: "探索模式", description: "使用子代理进行探索" },
  { command: "/goal", label: "目标检查", description: "切换目标完成度评估" },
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
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    list.current?.children[activeIndex]?.scrollIntoView({ block: "nearest" });
  }, [activeIndex]);
  if (items.length === 0) return null;

  return (
    <div ref={list} className="slash-menu" role="listbox" aria-label="快捷命令">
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
            onMouseMove={() => { if (!disabled && activeIndex !== idx) onHover(idx); }}
            onMouseDown={e => e.preventDefault()}
            disabled={disabled}
            onClick={() => onSelect(item)}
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
