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
      setError("Could not open native folder picker. Paste a local directory path instead.");
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!rootPath.trim()) {
      setError("Enter a local repository folder path.");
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
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Open local folder">
      <div className="modal-card">
        <div className="modal-head">
          <div>
            <h2 className="modal-title">Open Local Folder</h2>
            <p className="modal-sub">Register a local directory to explore, edit, and verify in sandbox.</p>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>

        <form className="modal-form" onSubmit={(e) => void handleSubmit(e)}>
          <label className="field-label">
            <span>Folder Path</span>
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
                  Browse
                </button>
              )}
            </div>
          </label>

          <label className="field-label">
            <span>Display Name (optional)</span>
            <input
              type="text"
              className="text-input"
              placeholder="Auto-detected from folder name"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>

          <label className="field-label">
            <span>Default Test Command</span>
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
              Cancel
            </button>
            <button type="submit" className="btn-primary-terra" disabled={busy}>
              {busy ? "Opening…" : "Open Folder"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
