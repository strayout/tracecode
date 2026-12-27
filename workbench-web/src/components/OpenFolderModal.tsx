import { useState, type FormEvent } from "react";
import { FolderOpen, X } from "lucide-react";
import { apiUrl, getTauriInvoke, readErrorDetail } from "../utils/api";
import type { LocalProject } from "../types";

interface OpenFolderModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (project: LocalProject) => void;
}

export function OpenFolderModal({ open, onClose, onCreated }: OpenFolderModalProps) {
  const [rootPath, setRootPath] = useState("");
  const [name, setName] = useState("");
  const [testCmd, setTestCmd] = useState("pytest -q");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  const hasTauriPicker = Boolean(getTauriInvoke());

  const handleBrowse = async () => {
    const invoke = getTauriInvoke();
    if (!invoke) return;
    setError(null);
    try {
      const picked = await invoke("pick_directory");
      if (typeof picked === "string" && picked.trim()) {
        const clean = picked.trim();
        setRootPath(clean);
        if (!name.trim()) {
          const parts = clean.split(/[\\/]/).filter(Boolean);
          if (parts.length > 0) setName(parts[parts.length - 1]);
        }
      }
    } catch {
      setError("无法打开文件夹选择器，请直接粘贴本地路径。");
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!rootPath.trim()) {
      setError("请填写本地项目路径。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const resp = await fetch(apiUrl("/api/projects"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          root_path: rootPath.trim(),
          name: name.trim() || undefined,
          default_test_cmd: testCmd.trim() || "pytest -q",
        }),
      });
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const created = (await resp.json()) as LocalProject;
      onCreated(created);
      setRootPath("");
      setName("");
      setTestCmd("pytest -q");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onKeyDown={e => { if (e.key === "Escape" && !e.nativeEvent.isComposing && !busy) onClose(); }} role="dialog" aria-modal="true" aria-label="打开本地项目">
      <div className="modal-card">
        <div className="modal-head">
          <div>
            <h2 className="modal-title">打开本地项目</h2>
            <p className="modal-sub">选择项目目录，后续修改和验证将在沙箱副本中进行。</p>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="关闭">
            <X size={16} />
          </button>
        </div>

        <form className="modal-form" onSubmit={(e) => void handleSubmit(e)}>
          <label className="field-label">
            <span>文件夹路径</span>
            <div className="path-input-row">
              <input
                type="text"
                className="text-input mono"
                placeholder="D:\projects\my-repo"
                value={rootPath}
                onChange={(e) => setRootPath(e.target.value)}
                autoFocus
              />
              {hasTauriPicker && (
                <button type="button" className="btn-ghost-border" onClick={() => void handleBrowse()}>
                  <FolderOpen size={14} />
                  浏览
                </button>
              )}
            </div>
          </label>

          <label className="field-label">
            <span>项目名称（可选）</span>
            <input
              type="text"
              className="text-input"
              placeholder="默认使用文件夹名称"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>

          <label className="field-label">
            <span>默认测试命令</span>
            <input
              type="text"
              className="text-input mono"
              placeholder="pytest -q"
              value={testCmd}
              onChange={(e) => setTestCmd(e.target.value)}
            />
          </label>

          {error && <div className="inline-error-banner">{error}</div>}

          <div className="modal-footer">
            <button type="button" className="btn-subtle" onClick={onClose} disabled={busy}>
              取消
            </button>
            <button type="submit" className="btn-primary-terra" disabled={busy}>
              {busy ? "正在打开…" : "打开项目"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
