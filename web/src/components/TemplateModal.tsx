import { useMemo, useState } from "react";
import { X, Bookmark, GitBranch, Shield, Terminal } from "lucide-react";
import { api } from "../api";
import type {
  AssetInfo,
  EngineInputSpec,
  EnvProfileSummary,
  ExecMode,
  IsolationMode,
  RepoInfo,
  RunnerAdapterInfo,
  TemplateRecord,
} from "../types";

interface Props {
  editingTemplate?: TemplateRecord | null;
  repos: RepoInfo[];
  assets: AssetInfo[];
  runners: RunnerAdapterInfo[];
  envProfiles: EnvProfileSummary[];
  onClose: () => void;
  onSaved: (tpl: TemplateRecord) => void;
}

export function TemplateModal({
  editingTemplate,
  repos,
  assets,
  runners,
  envProfiles,
  onClose,
  onSaved,
}: Props) {
  const runnableAssets = useMemo(
    () => assets.filter((a) => a.kind === "cli-engine" || a.kind === "skill" || a.kind === "subagent"),
    [assets]
  );

  const [name, setName] = useState(editingTemplate?.name || "");
  const [description, setDescription] = useState(editingTemplate?.description || "");
  const [selectedAssetId, setSelectedAssetId] = useState<string>(
    editingTemplate?.asset_id ?? runnableAssets[0]?.id ?? ""
  );
  const selectedAsset = useMemo(
    () => runnableAssets.find((a) => a.id === selectedAssetId) || null,
    [runnableAssets, selectedAssetId]
  );

  const isCliEngine = selectedAsset?.kind === "cli-engine";
  const engineMeta = isCliEngine ? (selectedAsset.metadata as Record<string, unknown>) : null;
  const engineInputs = (engineMeta?.inputs || {}) as Record<string, EngineInputSpec>;
  const engineExec = (engineMeta?.execution || {}) as {
    mode?: ExecMode;
    default_isolation?: IsolationMode;
  };

  const availableRunners = runners.filter((r) => r.available);
  const [runnerCli, setRunnerCli] = useState<string>(
    editingTemplate?.runner_cli || availableRunners[0]?.id || runners[0]?.id || "agy"
  );
  const [targetRepoId, setTargetRepoId] = useState<string>(
    editingTemplate?.target_repo_id || repos[0]?.id || ""
  );
  const [prompt, setPrompt] = useState(editingTemplate?.prompt || "");
  const [inputs, setInputs] = useState<Record<string, unknown>>(() => {
    if (editingTemplate?.inputs) return { ...editingTemplate.inputs };
    const init: Record<string, unknown> = {};
    for (const [k, s] of Object.entries(engineInputs)) {
      if (s.default !== undefined && s.default !== null) init[k] = s.default;
    }
    return init;
  });
  const [isolation, setIsolation] = useState<IsolationMode>(
    editingTemplate?.isolation_mode || (isCliEngine ? engineExec.default_isolation || "direct" : "worktree")
  );
  const [execMode, setExecMode] = useState<ExecMode>(
    editingTemplate?.exec_mode || (isCliEngine ? engineExec.mode || "stream" : "stream")
  );
  const [envProfile, setEnvProfile] = useState(editingTemplate?.env_profile || "");
  const [loadTargetDotenv, setLoadTargetDotenv] = useState(Boolean(editingTemplate?.load_target_dotenv));
  const [autoApprove, setAutoApprove] = useState(Boolean(editingTemplate?.auto_approve));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleAssetChange = (id: string) => {
    setSelectedAssetId(id);
    const next = runnableAssets.find((a) => a.id === id);
    if (next?.kind === "cli-engine") {
      const m = next.metadata as Record<string, unknown>;
      const ex = (m.execution || {}) as { mode?: ExecMode; default_isolation?: IsolationMode };
      setExecMode(ex.mode || "stream");
      setIsolation(ex.default_isolation || "direct");
      const nextInputs: Record<string, unknown> = {};
      const specs = (m.inputs || {}) as Record<string, EngineInputSpec>;
      for (const [k, s] of Object.entries(specs)) {
        if (s.default !== undefined && s.default !== null) nextInputs[k] = s.default;
      }
      setInputs(nextInputs);
    } else {
      setExecMode("stream");
      setIsolation("worktree");
    }
  };

  const handleSave = async () => {
    if (!name.trim()) {
      setError("Template name is required.");
      return;
    }
    setSubmitting(true);
    setError(null);
    const payload = {
      name: name.trim(),
      description: description.trim(),
      asset_id: selectedAssetId || null,
      adapter: (isCliEngine ? "cli-engine" : "coding-cli") as "cli-engine" | "coding-cli",
      runner_cli: isCliEngine ? null : runnerCli,
      target_repo_id: targetRepoId || null,
      prompt,
      inputs: isCliEngine ? inputs : {},
      isolation_mode: isolation,
      exec_mode: execMode,
      env_profile: envProfile || null,
      load_target_dotenv: loadTargetDotenv,
      auto_approve: isCliEngine ? false : autoApprove,
    };
    try {
      const saved = editingTemplate
        ? await api.updateTemplate(editingTemplate.id, payload)
        : await api.createTemplate(payload);
      onSaved(saved);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="w-full max-w-2xl rounded-xl border border-slate-800 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2">
            <Bookmark className="h-4 w-4 text-amber-400" />
            <div>
              <h2 className="text-base font-semibold text-white">
                {editingTemplate ? `Edit Template “${editingTemplate.name}”` : "Create Run Template"}
              </h2>
              <p className="text-xs text-slate-400">
                Save an engine, skill, or subagent with preset parameters &amp; target repo to reuse manually or on a schedule
              </p>
            </div>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5 max-h-[75vh] overflow-y-auto">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Template Name</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="VulnBox Deep Scan (simplify)"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Description (optional)</label>
              <input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Runs sandboxed scan with --deep flag"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Action / Asset</label>
              <select
                value={selectedAssetId}
                onChange={(e) => handleAssetChange(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                <option value="">Freeform Coding Agent Task</option>
                {runnableAssets.map((a) => (
                  <option key={a.id} value={a.id}>
                    [{a.kind}] {a.name} ({a.repo_name || a.scope})
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Default Target Repository</label>
              <select
                value={targetRepoId}
                onChange={(e) => setTargetRepoId(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                {repos.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {isCliEngine ? (
            <div className="space-y-2.5 rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="text-xs font-semibold text-sky-300">Preset CLI Engine Parameters</div>
              {Object.entries(engineInputs).map(([key, spec]) => (
                <div key={key}>
                  <label className="mb-1 block text-xs text-slate-300">
                    {spec.label || key}
                    {spec.required && <span className="ml-1 text-rose-400">*</span>}
                  </label>
                  {spec.type === "enum" ? (
                    <select
                      value={String(inputs[key] ?? spec.default ?? "")}
                      onChange={(e) => setInputs((p) => ({ ...p, [key]: e.target.value }))}
                      className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                    >
                      {(spec.values || []).map((v) => (
                        <option key={v} value={v}>
                          {v}
                        </option>
                      ))}
                    </select>
                  ) : spec.type === "repo" ? (
                    <select
                      value={String(inputs[key] ?? "")}
                      onChange={(e) => setInputs((p) => ({ ...p, [key]: e.target.value }))}
                      className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                    >
                      <option value="">Use Default Target Repository selected above</option>
                      {repos.map((r) => (
                        <option key={r.id} value={r.path}>
                          {r.name}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      value={String(inputs[key] ?? "")}
                      onChange={(e) => setInputs((p) => ({ ...p, [key]: e.target.value }))}
                      placeholder={spec.description || String(spec.default ?? "")}
                      className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                    />
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-2.5">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">Coding CLI Runtime</label>
                <select
                  value={runnerCli}
                  onChange={(e) => setRunnerCli(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                >
                  {runners.map((r) => (
                    <option key={r.id} value={r.id} disabled={!r.available}>
                      {r.name} {r.available ? "" : "(unavailable)"}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">Preset Prompt</label>
                <textarea
                  rows={2}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder="Task instructions saved with this template..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2.5 text-xs">
            <div className="flex items-center gap-2 text-slate-300">
              <GitBranch className="h-3.5 w-3.5 text-violet-400" />
              <select
                value={isolation}
                onChange={(e) => setIsolation(e.target.value as IsolationMode)}
                className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs"
              >
                <option value="direct">Direct Path</option>
                <option value="worktree">Git Worktree</option>
              </select>
            </div>
            <div className="flex items-center gap-2 text-slate-300">
              <Terminal className="h-3.5 w-3.5 text-emerald-400" />
              <select
                value={execMode}
                onChange={(e) => setExecMode(e.target.value as ExecMode)}
                className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs"
              >
                <option value="stream">Stream Logs</option>
                <option value="pty">Interactive PTY</option>
              </select>
            </div>
            <div className="flex items-center gap-2 text-slate-300">
              <Shield className="h-3.5 w-3.5 text-amber-400" />
              <select
                value={envProfile}
                onChange={(e) => setEnvProfile(e.target.value)}
                className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs"
              >
                <option value="">Shell env only</option>
                {envProfiles.map((p) => (
                  <option key={p.name} value={p.name}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
            <label className="flex items-center gap-1.5 text-slate-400 cursor-pointer">
              <input
                type="checkbox"
                checked={loadTargetDotenv}
                onChange={(e) => setLoadTargetDotenv(e.target.checked)}
              />
              <span>Target .env</span>
            </label>
          </div>

          {!isCliEngine && (
            <label className="flex items-center gap-2 rounded-lg border border-amber-800/50 bg-amber-950/20 px-3 py-2 text-xs text-amber-200 cursor-pointer">
              <input
                type="checkbox"
                checked={autoApprove}
                onChange={(e) => setAutoApprove(e.target.checked)}
              />
              <span>Auto-approve tool permissions for headless / scheduled runs</span>
            </label>
          )}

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
            onClick={handleSave}
            disabled={submitting}
            className="rounded-lg bg-amber-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
          >
            {submitting ? "Saving..." : editingTemplate ? "Save Changes" : "Save Template"}
          </button>
        </div>
      </div>
    </div>
  );
}
