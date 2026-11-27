import { useState } from "react";
import { X, Link2, Copy, Globe } from "lucide-react";
import { api } from "../api";
import type { AssetInfo, LinkMode, RepoInfo, TargetConvention } from "../types";

interface Props {
  asset: AssetInfo;
  repos: RepoInfo[];
  onClose: () => void;
  onSuccess: () => void;
}

export function AttachModal({ asset, repos, onClose, onSuccess }: Props) {
  const [selectedRepos, setSelectedRepos] = useState<string[]>([]);
  const [attachGlobal, setAttachGlobal] = useState(false);
  const [mode, setMode] = useState<LinkMode>("symlink");
  const [convention, setConvention] = useState<TargetConvention>("agents");
  const [overwrite, setOverwrite] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleRepo = (id: string) => {
    setSelectedRepos((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleSubmit = async () => {
    if (selectedRepos.length === 0 && !attachGlobal) {
      setError("Select at least one target repository or global folder.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await api.attachAsset(asset.id, {
        target_repo_ids: selectedRepos,
        attach_global: attachGlobal,
        mode,
        convention,
        overwrite,
      });
      onSuccess();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div className="w-full max-w-xl rounded-xl border border-slate-800 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-white">Attach “{asset.name}” to Repos</h2>
            <p className="text-xs text-slate-400">
              {asset.kind} · Source: <span className="font-mono">{asset.repo_name || asset.scope}</span>
            </p>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5">
          {/* Link mode */}
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">Sharing Mode</label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setMode("symlink")}
                className={`flex items-start gap-2.5 rounded-lg border p-3 text-left transition ${
                  mode === "symlink"
                    ? "border-sky-500 bg-sky-500/10 text-sky-100"
                    : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                }`}
              >
                <Link2 className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
                <div>
                  <div className="text-xs font-semibold">Symlink (Recommended)</div>
                  <div className="text-[11px] text-slate-400">Live sync from canonical source</div>
                </div>
              </button>
              <button
                type="button"
                onClick={() => setMode("copy")}
                className={`flex items-start gap-2.5 rounded-lg border p-3 text-left transition ${
                  mode === "copy"
                    ? "border-sky-500 bg-sky-500/10 text-sky-100"
                    : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                }`}
              >
                <Copy className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <div>
                  <div className="text-xs font-semibold">Copy / Pin</div>
                  <div className="text-[11px] text-slate-400">Self-contained + drift tracking</div>
                </div>
              </button>
            </div>
          </div>

          {/* Convention */}
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Target Directory Convention
            </label>
            <div className="flex gap-2">
              {(["agents", "claude", "both"] as TargetConvention[]).map((c) => (
                <button
                  key={c}
                  type="button"
                  onClick={() => setConvention(c)}
                  className={`rounded-md border px-3 py-1.5 text-xs font-medium ${
                    convention === c
                      ? "border-sky-500 bg-sky-500/15 text-sky-200"
                      : "border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {c === "agents" ? ".agents/" : c === "claude" ? ".claude/" : "Both (.agents + .claude)"}
                </button>
              ))}
            </div>
          </div>

          {/* Global option */}
          <label className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs text-slate-200 cursor-pointer">
            <input
              type="checkbox"
              checked={attachGlobal}
              onChange={(e) => setAttachGlobal(e.target.checked)}
              className="rounded border-slate-700"
            />
            <Globe className="h-3.5 w-3.5 text-emerald-400" />
            <span>Install globally (~/.agents or ~/.claude)</span>
          </label>

          {/* Repo list */}
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Target Repositories ({selectedRepos.length} selected)
            </label>
            <div className="max-h-52 space-y-1 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
              {repos.map((r) => {
                const isSelf = r.id === asset.repo_id;
                return (
                  <label
                    key={r.id}
                    className={`flex items-center justify-between rounded px-2.5 py-1.5 text-xs ${
                      isSelf ? "opacity-50" : "hover:bg-slate-900 cursor-pointer"
                    }`}
                  >
                    <div className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        disabled={isSelf}
                        checked={selectedRepos.includes(r.id)}
                        onChange={() => toggleRepo(r.id)}
                      />
                      <span className="font-medium text-slate-200">{r.name}</span>
                      {isSelf && <span className="text-[10px] text-slate-500">(source repo)</span>}
                    </div>
                    <span className="font-mono text-[11px] text-slate-500">{r.git_branch || "no-git"}</span>
                  </label>
                );
              })}
            </div>
          </div>

          <label className="flex items-center gap-2 text-xs text-slate-400 cursor-pointer">
            <input
              type="checkbox"
              checked={overwrite}
              onChange={(e) => setOverwrite(e.target.checked)}
            />
            <span>Overwrite if destination already exists</span>
          </label>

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
            onClick={handleSubmit}
            disabled={submitting}
            className="rounded-lg bg-sky-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
          >
            {submitting ? "Attaching..." : "Attach Asset"}
          </button>
        </div>
      </div>
    </div>
  );
}
