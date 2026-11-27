import { useState } from "react";
import { X, FolderPlus } from "lucide-react";
import { api } from "../api";
import type { AssetInfo, LinkMode, TargetConvention } from "../types";

interface Props {
  roots: string[];
  assets: AssetInfo[];
  onClose: () => void;
  onCreated: (repoId?: string) => void;
}

export function BootstrapModal({ roots, assets, onClose, onCreated }: Props) {
  const [name, setName] = useState("");
  const [rootPath, setRootPath] = useState(roots[0] || "");
  const [template, setTemplate] = useState<"empty" | "python-uv" | "node-ts" | "go">("python-uv");
  const [description, setDescription] = useState("");
  const [initGit, setInitGit] = useState(true);
  const [attachMode, setAttachMode] = useState<LinkMode>("symlink");
  const [convention, setConvention] = useState<TargetConvention>("agents");
  const [selectedAssets, setSelectedAssets] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const attachable = assets.filter((a) => a.kind === "skill" || a.kind === "subagent");

  const toggleAsset = (id: string) => {
    setSelectedAssets((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleCreate = async () => {
    if (!name.trim()) {
      setError("Repository name is required.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.bootstrapRepo({
        name: name.trim(),
        root_path: rootPath || undefined,
        template,
        init_git: initGit,
        description: description.trim(),
        attach_asset_ids: selectedAssets,
        attach_mode: attachMode,
        attach_convention: convention,
      });
      onCreated(res.repo?.id);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div className="w-full max-w-2xl rounded-xl border border-slate-800 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2">
            <FolderPlus className="h-5 w-5 text-sky-400" />
            <div>
              <h2 className="text-base font-semibold text-white">Bootstrap New Repository</h2>
              <p className="text-xs text-slate-400">
                Create a new repo pre-wired with skills, subagents, and AGENTS.md
              </p>
            </div>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5 max-h-[75vh] overflow-y-auto">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Repository Name</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="my-new-service"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Starter Template</label>
              <select
                value={template}
                onChange={(e) => setTemplate(e.target.value as typeof template)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                <option value="python-uv">Python (uv + pyproject.toml)</option>
                <option value="node-ts">Node / TypeScript</option>
                <option value="go">Go module</option>
                <option value="empty">Empty (README + AGENTS.md)</option>
              </select>
            </div>
          </div>

          {roots.length > 1 && (
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Workspace Root</label>
              <select
                value={rootPath}
                onChange={(e) => setRootPath(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white"
              >
                {roots.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">Description</label>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Short description for README.md"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={initGit} onChange={(e) => setInitGit(e.target.checked)} />
              <span>Run git init</span>
            </label>
            <div className="flex items-center gap-2">
              <span className="text-slate-400">Attach mode:</span>
              <select
                value={attachMode}
                onChange={(e) => setAttachMode(e.target.value as LinkMode)}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs"
              >
                <option value="symlink">Symlink</option>
                <option value="copy">Copy / Pin</option>
              </select>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-slate-400">Layout:</span>
              <select
                value={convention}
                onChange={(e) => setConvention(e.target.value as TargetConvention)}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs"
              >
                <option value="agents">.agents/</option>
                <option value="claude">.claude/</option>
                <option value="both">Both</option>
              </select>
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Pre-wire Skills &amp; Subagents ({selectedAssets.length} selected)
            </label>
            <div className="max-h-48 space-y-1 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
              {attachable.map((a) => (
                <label
                  key={a.id}
                  className="flex items-center justify-between rounded px-2.5 py-1.5 text-xs hover:bg-slate-900 cursor-pointer"
                >
                  <div className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={selectedAssets.includes(a.id)}
                      onChange={() => toggleAsset(a.id)}
                    />
                    <span className="font-medium text-slate-200">{a.name}</span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                      {a.kind}
                    </span>
                  </div>
                  <span className="text-[11px] text-slate-500">{a.repo_name || a.scope}</span>
                </label>
              ))}
              {attachable.length === 0 && (
                <p className="p-2 text-xs text-slate-500">No skills or subagents discovered yet.</p>
              )}
            </div>
          </div>

          {error && (
            <div className="rounded-lg border border-red-900/60 bg-red-950/60 px-3 py-2 text-xs text-red-300">
              {error}
            </div>
          )}
        </div>

        <div className="flex justify-end gap-2 border-t border-slate-800 px-5 py-3">
          <button
            onClick={onClose}
            className="rounded-lg border border-slate-700 px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            onClick={handleCreate}
            disabled={submitting}
            className="rounded-lg bg-sky-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
          >
            {submitting ? "Creating..." : "Create Repository"}
          </button>
        </div>
      </div>
    </div>
  );
}
