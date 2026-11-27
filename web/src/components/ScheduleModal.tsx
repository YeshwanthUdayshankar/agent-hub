import { useEffect, useMemo, useState } from "react";
import { X, Clock, Shield, GitBranch, Bookmark } from "lucide-react";
import { api } from "../api";
import type {
  AssetInfo,
  EngineInputSpec,
  EnvProfileSummary,
  IsolationMode,
  RepoInfo,
  RunnerAdapterInfo,
  ScheduleRecord,
  TemplateRecord,
} from "../types";

interface Props {
  initialTemplate?: TemplateRecord | null;
  templates: TemplateRecord[];
  repos: RepoInfo[];
  assets: AssetInfo[];
  runners: RunnerAdapterInfo[];
  envProfiles: EnvProfileSummary[];
  onClose: () => void;
  onCreated: (schedule: ScheduleRecord) => void;
}

const CRON_PRESETS = [
  { label: "Every 15m", expr: "*/15 * * * *" },
  { label: "Hourly", expr: "@hourly" },
  { label: "Daily 09:00", expr: "0 9 * * *" },
  { label: "Weekdays 08:30", expr: "30 8 * * 1-5" },
  { label: "Weekly Mon 09:00", expr: "0 9 * * 1" },
];

export function ScheduleModal({
  initialTemplate,
  templates,
  repos,
  assets,
  runners,
  envProfiles,
  onClose,
  onCreated,
}: Props) {
  const runnableAssets = useMemo(
    () => assets.filter((a) => a.kind === "cli-engine" || a.kind === "skill" || a.kind === "subagent"),
    [assets]
  );

  const [selectedTemplateId, setSelectedTemplateId] = useState<string>(initialTemplate?.id || "");
  const [name, setName] = useState(initialTemplate ? `${initialTemplate.name} (Scheduled)` : "");
  const [cronExpr, setCronExpr] = useState("0 9 * * *");
  const [upcoming, setUpcoming] = useState<string[]>([]);
  const [cronError, setCronError] = useState<string | null>(null);
  const [selectedAssetId, setSelectedAssetId] = useState<string>(
    initialTemplate?.asset_id ?? runnableAssets[0]?.id ?? ""
  );
  const selectedAsset = useMemo(
    () => runnableAssets.find((a) => a.id === selectedAssetId) || null,
    [runnableAssets, selectedAssetId]
  );

  const isCliEngine = selectedAsset?.kind === "cli-engine";
  const engineMeta = isCliEngine ? (selectedAsset.metadata as Record<string, unknown>) : null;
  const engineInputs = (engineMeta?.inputs || {}) as Record<string, EngineInputSpec>;
  const engineExec = (engineMeta?.execution || {}) as { default_isolation?: IsolationMode };

  const availableRunners = runners.filter((r) => r.available);
  const [runnerCli, setRunnerCli] = useState<string>(
    initialTemplate?.runner_cli || availableRunners[0]?.id || runners[0]?.id || "agy"
  );
  const [targetRepoId, setTargetRepoId] = useState<string>(
    initialTemplate?.target_repo_id || repos[0]?.id || ""
  );
  const [prompt, setPrompt] = useState(initialTemplate?.prompt || "");
  const [inputs, setInputs] = useState<Record<string, unknown>>(() => {
    if (initialTemplate?.inputs) return { ...initialTemplate.inputs };
    const init: Record<string, unknown> = {};
    for (const [k, s] of Object.entries(engineInputs)) {
      if (s.default !== undefined && s.default !== null) init[k] = s.default;
    }
    return init;
  });
  const [isolation, setIsolation] = useState<IsolationMode>(
    initialTemplate?.isolation_mode || (isCliEngine ? engineExec.default_isolation || "direct" : "worktree")
  );
  const [envProfile, setEnvProfile] = useState(initialTemplate?.env_profile || "");
  const [loadTargetDotenv, setLoadTargetDotenv] = useState(Boolean(initialTemplate?.load_target_dotenv));
  const [autoApprove, setAutoApprove] = useState(Boolean(initialTemplate?.auto_approve));
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleTemplateSelect = (tplId: string) => {
    setSelectedTemplateId(tplId);
    const tpl = templates.find((t) => t.id === tplId);
    if (!tpl) return;
    if (!name.trim()) setName(`${tpl.name} (Scheduled)`);
    setSelectedAssetId(tpl.asset_id || "");
    if (tpl.target_repo_id) setTargetRepoId(tpl.target_repo_id);
    if (tpl.runner_cli) setRunnerCli(tpl.runner_cli);
    setPrompt(tpl.prompt || "");
    setInputs({ ...(tpl.inputs || {}) });
    if (tpl.isolation_mode) setIsolation(tpl.isolation_mode);
    setEnvProfile(tpl.env_profile || "");
    setLoadTargetDotenv(Boolean(tpl.load_target_dotenv));
    setAutoApprove(Boolean(tpl.auto_approve));
  };

  useEffect(() => {
    let active = true;
    const timer = setTimeout(() => {
      if (!cronExpr.trim()) return;
      api
        .previewSchedule(cronExpr.trim())
        .then((res) => {
          if (!active) return;
          setUpcoming(res.upcoming);
          setCronError(null);
        })
        .catch((e) => {
          if (!active) return;
          setUpcoming([]);
          setCronError(e instanceof Error ? e.message : String(e));
        });
    }, 200);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [cronExpr]);

  const handleAssetChange = (id: string) => {
    setSelectedAssetId(id);
    const next = runnableAssets.find((a) => a.id === id);
    if (next?.kind === "cli-engine") {
      const m = next.metadata as Record<string, unknown>;
      const ex = (m.execution || {}) as { default_isolation?: IsolationMode };
      setIsolation(ex.default_isolation || "direct");
      const nextInputs: Record<string, unknown> = {};
      const specs = (m.inputs || {}) as Record<string, EngineInputSpec>;
      for (const [k, s] of Object.entries(specs)) {
        if (s.default !== undefined && s.default !== null) nextInputs[k] = s.default;
      }
      setInputs(nextInputs);
    } else {
      setIsolation("worktree");
    }
  };

  const handleCreate = async () => {
    if (!name.trim()) {
      setError("Schedule name is required.");
      return;
    }
    if (cronError) {
      setError(cronError);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const created = await api.createSchedule({
        name: name.trim(),
        cron_expr: cronExpr.trim(),
        enabled: true,
        template_id: selectedTemplateId || null,
        asset_id: selectedAssetId || null,
        adapter: isCliEngine ? "cli-engine" : "coding-cli",
        runner_cli: isCliEngine ? null : runnerCli,
        target_repo_id: targetRepoId || null,
        prompt,
        inputs: isCliEngine ? inputs : {},
        isolation_mode: isolation,
        env_profile: envProfile || null,
        load_target_dotenv: loadTargetDotenv,
        auto_approve: isCliEngine ? false : autoApprove,
      });
      onCreated(created);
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
            <Clock className="h-4 w-4 text-sky-400" />
            <div>
              <h2 className="text-base font-semibold text-white">Create Scheduled Action</h2>
              <p className="text-xs text-slate-400">
                Automatically run any engine, skill, or subagent on a recurring cron schedule
              </p>
            </div>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5 max-h-[75vh] overflow-y-auto">
          {templates.length > 0 && (
            <div className="rounded-lg border border-amber-800/40 bg-amber-950/15 p-3">
              <div className="flex items-center gap-2">
                <Bookmark className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                <span className="shrink-0 text-xs font-medium text-amber-200">Saved Template:</span>
                <select
                  value={selectedTemplateId}
                  onChange={(e) => handleTemplateSelect(e.target.value)}
                  className="flex-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white"
                >
                  <option value="">Custom schedule (no template)</option>
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>
              {selectedTemplateId && (
                <p className="mt-1.5 text-[11px] text-amber-300/75">
                  Linked to template — editing the template&apos;s parameters later automatically updates future runs of this schedule.
                </p>
              )}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Schedule Name</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Nightly security scan"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Cron Expression (min hour dom month dow)
              </label>
              <input
                value={cronExpr}
                onChange={(e) => setCronExpr(e.target.value)}
                placeholder="0 9 * * *"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {CRON_PRESETS.map((p) => (
              <button
                key={p.expr}
                type="button"
                onClick={() => setCronExpr(p.expr)}
                className={`rounded-md border px-2.5 py-1 text-[11px] transition ${
                  cronExpr === p.expr
                    ? "border-sky-500 bg-sky-500/15 text-sky-200"
                    : "border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200"
                }`}
              >
                {p.label} <span className="font-mono opacity-70">({p.expr})</span>
              </button>
            ))}
          </div>

          {cronError ? (
            <div className="rounded-lg border border-rose-900/60 bg-rose-950/40 px-3 py-2 text-xs text-rose-300">
              {cronError}
            </div>
          ) : upcoming.length > 0 ? (
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-[11px] text-slate-400">
              <span className="font-medium text-slate-300">Next runs: </span>
              {upcoming.map((ts) => new Date(ts).toLocaleString()).join("  ·  ")}
            </div>
          ) : null}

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
              <label className="mb-1 block text-xs font-medium text-slate-300">Target Repository</label>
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
              <div className="text-xs font-semibold text-sky-300">Engine Parameters</div>
              {Object.entries(engineInputs).map(([key, spec]) => (
                <div key={key}>
                  <label className="mb-1 block text-xs text-slate-300">{spec.label || key}</label>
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
                      <option value="">Use Target Repository selected above</option>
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
                      placeholder={String(spec.default ?? "")}
                      className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                    />
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-2.5">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">Coding CLI</label>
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
                <label className="mb-1 block text-xs font-medium text-slate-300">Prompt</label>
                <textarea
                  rows={2}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder="Instruction to execute on each scheduled run..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2.5 text-xs">
            <div className="flex items-center gap-2 text-slate-300">
              <GitBranch className="h-3.5 w-3.5 text-violet-400" />
              <span>Isolation:</span>
              <select
                value={isolation}
                onChange={(e) => setIsolation(e.target.value as IsolationMode)}
                className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs"
              >
                <option value="worktree">Git Worktree</option>
                <option value="direct">Direct Path</option>
              </select>
            </div>
            <div className="flex items-center gap-2 text-slate-300">
              <Shield className="h-3.5 w-3.5 text-amber-400" />
              <span>Env:</span>
              <select
                value={envProfile}
                onChange={(e) => setEnvProfile(e.target.value)}
                className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs"
              >
                <option value="">Shell only</option>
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
            <label className="flex items-start gap-2 rounded-lg border border-amber-800/50 bg-amber-950/20 px-3 py-2 text-xs text-amber-200 cursor-pointer">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={autoApprove}
                onChange={(e) => setAutoApprove(e.target.checked)}
              />
              <div>
                <div className="font-medium">Auto-approve tool permissions for unattended runs</div>
                <div className="text-[11px] text-amber-300/75">
                  Required for headless scheduled runs that invoke shell commands or edit files (use with Git Worktree isolation).
                </div>
              </div>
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
            onClick={handleCreate}
            disabled={submitting}
            className="rounded-lg bg-sky-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
          >
            {submitting ? "Saving..." : "Create Schedule"}
          </button>
        </div>
      </div>
    </div>
  );
}
