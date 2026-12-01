import { useState } from "react";
import { X, Terminal, Search, CheckCircle2, AlertCircle, Plus } from "lucide-react";
import { api } from "../api";
import type { AssetInfo, CliProbeResponse, IsolationMode } from "../types";

interface Props {
  onClose: () => void;
  onRegistered: (asset: AssetInfo | null) => void;
}

export function RegisterCliModal({ onClose, onRegistered }: Props) {
  const [name, setName] = useState("");
  const [binary, setBinary] = useState("");
  const [baseArgsText, setBaseArgsText] = useState("");
  const [description, setDescription] = useState("");
  const [isolation, setIsolation] = useState<IsolationMode>("worktree");
  const [mutatesTarget, setMutatesTarget] = useState(true);
  const [probing, setProbing] = useState(false);
  const [probe, setProbe] = useState<CliProbeResponse | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const parseArgs = (txt: string): string[] =>
    txt
      .trim()
      .split(/\s+/)
      .map((s) => s.trim())
      .filter(Boolean);

  const handleProbe = async () => {
    if (!binary.trim()) {
      setError("Enter a CLI binary name (e.g. ruff, pytest, eslint) or executable path first.");
      return;
    }
    setProbing(true);
    setError(null);
    try {
      const res = await api.probeCliTool({
        binary: binary.trim(),
        base_args: parseArgs(baseArgsText),
      });
      setProbe(res);
      if (!res.available) {
        setError(res.error || `CLI '${binary.trim()}' not found`);
      } else if (!name.trim()) {
        const base = (res.resolved_path || binary.trim()).split("/").pop() || binary.trim();
        setName(base);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setProbing(false);
    }
  };

  const handleSave = async () => {
    if (!binary.trim() || !name.trim()) {
      setError("Both Tool Name and CLI Binary are required.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const res = await api.registerCliTool({
        name: name.trim(),
        binary: binary.trim(),
        description: description.trim(),
        base_args: parseArgs(baseArgsText),
        default_isolation: isolation,
        mutates_target: mutatesTarget,
      });
      onRegistered(res.asset);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <Terminal className="h-5 w-5 text-emerald-400" />
            <div>
              <h2 className="text-base font-semibold text-white">Register Local CLI Tool</h2>
              <p className="text-xs text-slate-400">
                Save any local CLI to run directly or wrap as a goal-driven agent with any model
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-700/60 bg-rose-950/50 px-3 py-2 text-xs text-rose-200">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              CLI Binary or Executable Path
            </label>
            <div className="flex gap-2">
              <input
                type="text"
                value={binary}
                onChange={(e) => setBinary(e.target.value)}
                placeholder="e.g. ruff, pytest, eslint, trivy, or /usr/bin/python3"
                className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder-slate-500"
              />
              <button
                type="button"
                onClick={handleProbe}
                disabled={probing}
                className="inline-flex items-center gap-1.5 rounded-lg border border-sky-700/60 bg-sky-950/50 px-3 py-2 text-xs font-medium text-sky-200 hover:bg-sky-900/60 disabled:opacity-50"
              >
                <Search className="h-3.5 w-3.5" />
                {probing ? "Probing..." : "Probe --help"}
              </button>
            </div>
          </div>

          {probe?.available && (
            <div className="space-y-1.5 rounded-lg border border-emerald-800/60 bg-emerald-950/30 p-3 text-xs">
              <div className="flex items-center gap-1.5 font-medium text-emerald-300">
                <CheckCircle2 className="h-3.5 w-3.5" />
                <span>Resolved:</span>
                <code className="font-mono text-[11px] text-emerald-200">{probe.resolved_path}</code>
              </div>
              {probe.version && (
                <div className="text-[11px] text-slate-300">Version: {probe.version}</div>
              )}
              {probe.help_text && (
                <pre className="max-h-28 overflow-y-auto rounded bg-slate-950/90 p-2 font-mono text-[10px] text-slate-400">
                  {probe.help_text.slice(0, 900)}
                </pre>
              )}
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">Display Name</label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Ruff Linter"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                Base Arguments (optional)
              </label>
              <input
                type="text"
                value={baseArgsText}
                onChange={(e) => setBaseArgsText(e.target.value)}
                placeholder="e.g. check --output-format concise"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder-slate-500"
              />
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-300">
              Description (optional)
            </label>
            <input
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What this CLI checks or automates..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500"
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-300">
                Default Isolation
              </label>
              <select
                value={isolation}
                onChange={(e) => setIsolation(e.target.value as IsolationMode)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                <option value="worktree">Git Worktree (isolated copy)</option>
                <option value="direct">Direct Path (read-only/in-place)</option>
              </select>
            </div>
            <label className="mt-6 flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={mutatesTarget}
                onChange={(e) => setMutatesTarget(e.target.checked)}
              />
              <span>May modify target repo files</span>
            </label>
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" />
            {saving ? "Registering..." : "Register CLI Tool"}
          </button>
        </div>
      </div>
    </div>
  );
}
