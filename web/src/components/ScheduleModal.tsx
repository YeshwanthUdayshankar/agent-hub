import { useEffect, useMemo, useState } from "react";
import { X, Clock, Bookmark, Plus } from "lucide-react";
import { api } from "../api";
import type { AssetInfo, RepoInfo, ScheduleRecord, TemplateRecord } from "../types";

interface Props {
  initialTemplate?: TemplateRecord | null;
  templates: TemplateRecord[];
  repos: RepoInfo[];
  assets: AssetInfo[];
  onClose: () => void;
  onCreated: (schedule: ScheduleRecord) => void;
  onCreateTemplateFirst: () => void;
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
  onClose,
  onCreated,
  onCreateTemplateFirst,
}: Props) {
  const defaultTpl = initialTemplate || templates[0] || null;
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>(defaultTpl?.id || "");
  const [name, setName] = useState(defaultTpl ? `${defaultTpl.name} (Scheduled)` : "");
  const [cronExpr, setCronExpr] = useState("0 9 * * *");
  const [targetRepoOverride, setTargetRepoOverride] = useState<string>("");
  const [upcoming, setUpcoming] = useState<string[]>([]);
  const [cronError, setCronError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selectedTemplate = useMemo(
    () => templates.find((t) => t.id === selectedTemplateId) || null,
    [templates, selectedTemplateId]
  );

  const templateAsset = useMemo(
    () => (selectedTemplate?.asset_id ? assets.find((a) => a.id === selectedTemplate.asset_id) : null),
    [selectedTemplate, assets]
  );
  const templateRepo = useMemo(
    () =>
      selectedTemplate?.target_repo_id
        ? repos.find((r) => r.id === selectedTemplate.target_repo_id)
        : null,
    [selectedTemplate, repos]
  );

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

  const handleTemplateChange = (tplId: string) => {
    setSelectedTemplateId(tplId);
    const tpl = templates.find((t) => t.id === tplId);
    if (tpl) setName(`${tpl.name} (Scheduled)`);
  };

  const handleCreate = async () => {
    if (!selectedTemplateId) {
      setError("Select a Run Template to schedule.");
      return;
    }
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
        template_id: selectedTemplateId,
        target_repo_id: targetRepoOverride || null,
      });
      onCreated(created);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  const paramEntries = Object.entries(selectedTemplate?.inputs || {}).filter(
    ([, v]) => v !== "" && v !== null && v !== undefined
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="w-full max-w-xl rounded-xl border border-slate-800 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2">
            <Clock className="h-4 w-4 text-sky-400" />
            <div>
              <h2 className="text-base font-semibold text-white">Create Scheduled Action</h2>
              <p className="text-xs text-slate-400">
                Schedules always execute a saved Run Template on a recurring cron cadence
              </p>
            </div>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        {templates.length === 0 ? (
          <div className="space-y-4 p-6 text-center">
            <Bookmark className="mx-auto h-8 w-8 text-amber-400" />
            <div>
              <h3 className="text-sm font-semibold text-white">Create a Run Template First</h3>
              <p className="mt-1 text-xs text-slate-400">
                Save your CLI engine, skill, or subagent with its parameters &amp; target repository as a
                template, then schedule it here.
              </p>
            </div>
            <div className="flex justify-center gap-2 pt-1">
              <button
                onClick={onClose}
                className="rounded-lg border border-slate-700 px-3.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
              >
                Cancel
              </button>
              <button
                onClick={() => {
                  onClose();
                  onCreateTemplateFirst();
                }}
                className="flex items-center gap-1.5 rounded-lg bg-amber-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-500"
              >
                <Plus className="h-3.5 w-3.5" /> New Template
              </button>
            </div>
          </div>
        ) : (
          <>
            <div className="space-y-4 p-5 max-h-[75vh] overflow-y-auto">
              <div>
                <label className="mb-1 flex items-center gap-1.5 text-xs font-medium text-amber-200">
                  <Bookmark className="h-3.5 w-3.5 text-amber-400" /> Run Template (required)
                </label>
                <select
                  value={selectedTemplateId}
                  onChange={(e) => handleTemplateChange(e.target.value)}
                  className="w-full rounded-lg border border-amber-700/60 bg-slate-950 px-3 py-2 text-xs text-white focus:border-amber-500 focus:outline-none"
                >
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>

              {selectedTemplate && (
                <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-slate-200">Template Configuration</span>
                    <div className="flex gap-1.5">
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                        {selectedTemplate.adapter}
                      </span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-violet-300">
                        {selectedTemplate.isolation_mode || "default"}
                      </span>
                      {selectedTemplate.auto_approve && (
                        <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                          auto-approve
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    Action:{" "}
                    <strong className="text-slate-200">
                      {templateAsset?.name || selectedTemplate.runner_cli || selectedTemplate.adapter}
                    </strong>{" "}
                    · Default Repo:{" "}
                    <strong className="text-slate-200">
                      {templateRepo?.name || selectedTemplate.target_path || "—"}
                    </strong>
                  </div>
                  {paramEntries.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {paramEntries.map(([k, v]) => (
                        <span
                          key={k}
                          className="rounded border border-slate-800 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-sky-300"
                        >
                          {k}={String(v)}
                        </span>
                      ))}
                    </div>
                  )}
                  <p className="text-[11px] text-slate-500">
                    Future scheduled runs automatically pull updates whenever you edit this template.
                  </p>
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

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">
                  Target Repository Override (optional)
                </label>
                <select
                  value={targetRepoOverride}
                  onChange={(e) => setTargetRepoOverride(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                >
                  <option value="">
                    Use template default ({templateRepo?.name || selectedTemplate?.target_path || "none"})
                  </option>
                  {repos.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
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
                {submitting ? "Saving..." : "Create Schedule"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
