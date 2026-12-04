import { useMemo, useState } from "react";
import { X, Bookmark, GitBranch, Shield, Sparkles, Terminal } from "lucide-react";
import { api } from "../api";
import type {
  AssetInfo,
  BrainInfo,
  EngineInputSpec,
  EnvProfileSummary,
  ExecMode,
  IsolationMode,
  RepoInfo,
  RunnerAdapterInfo,
  SandboxBackendPreference,
  SecurityProfile,
  TemplateRecord,
} from "../types";

interface Props {
  editingTemplate?: TemplateRecord | null;
  repos: RepoInfo[];
  assets: AssetInfo[];
  runners: RunnerAdapterInfo[];
  brains?: BrainInfo[];
  envProfiles: EnvProfileSummary[];
  onClose: () => void;
  onSaved: (tpl: TemplateRecord) => void;
}

export function TemplateModal({
  editingTemplate,
  repos,
  assets,
  runners,
  brains = [],
  envProfiles,
  onClose,
  onSaved,
}: Props) {
  const runnableAssets = useMemo(
    () => assets.filter((a) => a.kind === "cli-engine" || a.kind === "skill" || a.kind === "subagent"),
    [assets]
  );
  const composableSkills = useMemo(
    () => assets.filter((a) => a.kind === "skill" || a.kind === "subagent"),
    [assets]
  );

  const [name, setName] = useState(editingTemplate?.name || "");
  const [description, setDescription] = useState(editingTemplate?.description || "");
  const [selectedAssetId, setSelectedAssetId] = useState<string>(
    editingTemplate ? editingTemplate.asset_id ?? "" : ""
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
  const availableBrains = brains.filter((b) => b.available);

  const [brainId, setBrainId] = useState<string>(() => {
    if (editingTemplate?.brain_id) return editingTemplate.brain_id;
    if (editingTemplate?.runner_cli) return `cli:${editingTemplate.runner_cli}`;
    if (availableBrains.length > 0) return availableBrains[0].id;
    if (availableRunners.length > 0) return `cli:${availableRunners[0].id}`;
    return `cli:${runners[0]?.id || "agy"}`;
  });

  const [ephemeralIds, setEphemeralIds] = useState<string[]>(
    editingTemplate?.ephemeral_asset_ids || []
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

  // Sandbox & Immutable Execution Mandate
  const [securityProfile, setSecurityProfile] = useState<SecurityProfile>(
    editingTemplate?.security_profile || "safe_sandbox"
  );
  const [sandboxBackend, setSandboxBackend] = useState<SandboxBackendPreference>(
    editingTemplate?.sandbox_backend || "auto"
  );
  const initMandate = editingTemplate?.mandate || null;
  const [mandateReadOnly, setMandateReadOnly] = useState<boolean>(
    initMandate ? initMandate.allow_edits === false : false
  );
  const [mandateAllowedGlobs, setMandateAllowedGlobs] = useState<string>(
    (initMandate?.allowed_write_globs || []).join(", ")
  );
  const [mandateDeniedGlobs, setMandateDeniedGlobs] = useState<string>(
    (initMandate?.denied_write_globs || []).join(", ")
  );
  const [mandateMaxDuration, setMandateMaxDuration] = useState<string>(
    initMandate?.max_duration_seconds ? String(initMandate.max_duration_seconds) : ""
  );

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleSkill = (id: string) => {
    setEphemeralIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const applyStarterPreset = (preset: "ro_auditor" | "scoped_refactor" | "airgapped_ollama") => {
    setSelectedAssetId("");
    setIsolation("worktree");
    setExecMode("stream");
    if (preset === "ro_auditor") {
      setName("Read-Only Security Auditor");
      setDescription("Kernel --ro-bind security review combining your preferred brain with security skills.");
      setSecurityProfile("safe_sandbox");
      setMandateReadOnly(true);
      setMandateAllowedGlobs("");
      setMandateDeniedGlobs(".github/**, **/.env*");
      setMandateMaxDuration("300");
      setPrompt("Audit this repository for security vulnerabilities, secret leaks, and unsafe subprocess/SQL patterns. Do not modify files.");
      const secSkills = composableSkills
        .filter((s) => /sec|vuln|audit|review/i.test(`${s.name} ${s.description}`))
        .slice(0, 2)
        .map((s) => s.id);
      if (secSkills.length > 0) setEphemeralIds(secSkills);
    } else if (preset === "scoped_refactor") {
      setName("Scoped Code Refactorer (src/**)");
      setDescription("Allows isolated worktree edits strictly inside src/** and tests/**; blocks CI/workflow & .env changes.");
      setSecurityProfile("safe_sandbox");
      setMandateReadOnly(false);
      setMandateAllowedGlobs("src/**, tests/**");
      setMandateDeniedGlobs(".github/**, **/.env*");
      setMandateMaxDuration("600");
      setPrompt("Review the target module, apply minimal clean refactors inside src/**, and add unit tests under tests/**.");
    } else {
      setName("Air-Gapped Local Ollama Reviewer");
      setDescription("Zero-egress local-model code review running with kernel read-only workspace mounts.");
      const ollama = brains.find((b) => b.id === "api:ollama" || b.provider === "ollama");
      if (ollama) setBrainId(ollama.id);
      setSecurityProfile("safe_sandbox");
      setMandateReadOnly(true);
      setMandateAllowedGlobs("");
      setMandateDeniedGlobs(".github/**, **/.env*");
      setMandateMaxDuration("300");
      setPrompt("Perform a thorough code quality and bug review of the repository and summarize concrete fixes.");
    }
  };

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
      setError("Bundle name is required.");
      return;
    }
    setSubmitting(true);
    setError(null);

    const parsedAllowGlobs = mandateAllowedGlobs
      .split(/[\n,]/)
      .map((s) => s.trim())
      .filter(Boolean);
    const parsedDenyGlobs = mandateDeniedGlobs
      .split(/[\n,]/)
      .map((s) => s.trim())
      .filter(Boolean);
    const maxDurNum = mandateMaxDuration.trim() ? Number(mandateMaxDuration.trim()) : null;
    const hasMandate =
      mandateReadOnly ||
      parsedAllowGlobs.length > 0 ||
      parsedDenyGlobs.length > 0 ||
      (maxDurNum !== null && !Number.isNaN(maxDurNum) && maxDurNum > 0);
    const mandatePayload = hasMandate
      ? {
          title: `${name.trim()} Mandate`,
          allow_edits: !mandateReadOnly,
          allowed_write_globs: mandateReadOnly ? [] : parsedAllowGlobs,
          denied_write_globs: parsedDenyGlobs,
          max_duration_seconds:
            maxDurNum !== null && !Number.isNaN(maxDurNum) && maxDurNum > 0 ? Math.round(maxDurNum) : null,
          security_profile: securityProfile,
        }
      : null;

    const isApiBrain = !isCliEngine && brainId.startsWith("api:");
    const effAdapter: "cli-engine" | "coding-cli" | "cli-agent" = isCliEngine
      ? "cli-engine"
      : isApiBrain
      ? "cli-agent"
      : "coding-cli";
    const effRunnerCli = !isCliEngine && brainId.startsWith("cli:") ? brainId.slice(4) : null;

    const payload = {
      name: name.trim(),
      description: description.trim(),
      asset_id: selectedAssetId || null,
      adapter: effAdapter,
      runner_cli: effRunnerCli,
      brain_id: isCliEngine ? null : brainId || null,
      target_repo_id: targetRepoId || null,
      prompt,
      inputs: isCliEngine ? inputs : {},
      ephemeral_asset_ids: isCliEngine ? [] : ephemeralIds,
      isolation_mode: isolation,
      exec_mode: execMode,
      env_profile: envProfile || null,
      load_target_dotenv: loadTargetDotenv,
      auto_approve: isCliEngine ? false : autoApprove,
      security_profile: securityProfile,
      sandbox_backend: sandboxBackend,
      mandate: mandatePayload,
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
                {editingTemplate ? `Edit Agent Bundle “${editingTemplate.name}”` : "Create Agent Bundle"}
              </h2>
              <p className="text-xs text-slate-400">
                Compose an Agent Runtime + Skills + Sandbox Profile + Immutable Mandate into a 1-click preset or cron schedule
              </p>
            </div>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5 max-h-[75vh] overflow-y-auto">
          {!editingTemplate && (
            <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-[11px]">
              <span className="text-slate-400 font-medium mr-1">Starter Bundles:</span>
              <button
                type="button"
                onClick={() => applyStarterPreset("ro_auditor")}
                className="rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-emerald-200 hover:bg-emerald-500/20"
              >
                Read-Only Security Auditor
              </button>
              <button
                type="button"
                onClick={() => applyStarterPreset("scoped_refactor")}
                className="rounded border border-violet-500/40 bg-violet-500/10 px-2 py-0.5 text-violet-200 hover:bg-violet-500/20"
              >
                Scoped Refactorer (src/**)
              </button>
              <button
                type="button"
                onClick={() => applyStarterPreset("airgapped_ollama")}
                className="rounded border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-sky-200 hover:bg-sky-500/20"
              >
                Local Ollama Reviewer
              </button>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Bundle Name</label>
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
                placeholder="Agent + skills + sandbox mandate"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Base Action / CLI Engine</label>
              <select
                value={selectedAssetId}
                onChange={(e) => handleAssetChange(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                <option value="">Agent Bundle (Brain + Selected Skills)</option>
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
                      placeholder={spec.description || key}
                      className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                    />
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">
                  Agent Runtime / Brain (Coding CLI or Model API)
                </label>
                <select
                  value={brainId}
                  onChange={(e) => setBrainId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                >
                  {brains.length > 0
                    ? brains.map((b) => (
                        <option key={b.id} value={b.id} disabled={!b.available}>
                          {b.name} ({b.id}) {b.available ? "" : "— unavailable"}
                        </option>
                      ))
                    : runners.map((r) => (
                        <option key={r.id} value={`cli:${r.id}`} disabled={!r.available}>
                          {r.name} ({r.available ? "ready" : "not found"})
                        </option>
                      ))}
                </select>
              </div>

              {composableSkills.length > 0 && (
                <div>
                  <div className="mb-1 flex items-center justify-between">
                    <label className="text-xs font-medium text-slate-300 flex items-center gap-1.5">
                      <Sparkles className="h-3.5 w-3.5 text-amber-400" />
                      Compose Skills &amp; Subagents ({ephemeralIds.length} attached)
                    </label>
                    <span className="text-[10px] text-slate-500">Zero-mutation ephemeral overlay</span>
                  </div>
                  <div className="max-h-32 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950/70 p-2 space-y-1">
                    {composableSkills.map((s) => (
                      <label
                        key={s.id}
                        className="flex items-center justify-between gap-2 rounded px-2 py-1 text-xs hover:bg-slate-900 cursor-pointer"
                      >
                        <span className="flex items-center gap-2 min-w-0">
                          <input
                            type="checkbox"
                            checked={ephemeralIds.includes(s.id)}
                            onChange={() => toggleSkill(s.id)}
                            className="rounded border-slate-600 bg-slate-900"
                          />
                          <span className="font-medium text-slate-200 truncate">{s.name}</span>
                          <span className="text-[10px] text-slate-500">({s.kind})</span>
                        </span>
                        <span className="text-[10px] text-slate-500 shrink-0">{s.repo_name || s.scope}</span>
                      </label>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">Default Prompt</label>
                <textarea
                  rows={3}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder="Instructions for the agent bundle when run..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
          )}

          {/* Security Profile & Immutable Mandate */}
          <div className="space-y-2.5 rounded-lg border border-emerald-800/40 bg-slate-950/60 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold text-emerald-300 flex items-center gap-1.5">
                <Shield className="h-3.5 w-3.5" />
                Sandbox Profile &amp; Immutable Execution Mandate
              </div>
              <label className="flex items-center gap-1.5 text-[11px] text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={mandateReadOnly}
                  onChange={(e) => setMandateReadOnly(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900"
                />
                Read-Only Workspace (kernel --ro-bind / EROFS)
              </label>
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Security Profile</label>
                <select
                  value={securityProfile}
                  onChange={(e) => setSecurityProfile(e.target.value as SecurityProfile)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                >
                  <option value="safe_sandbox">Safe Sandbox (RO OS + Allowlist Net)</option>
                  <option value="airgapped">Air-Gapped (Zero Network)</option>
                  <option value="monitored">Monitored (Host + OS Audit)</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Isolation Backend</label>
                <select
                  value={sandboxBackend}
                  onChange={(e) => setSandboxBackend(e.target.value as SandboxBackendPreference)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                >
                  <option value="auto">Auto (bwrap / Seatbelt)</option>
                  <option value="bwrap">Tier 1–2: Native bwrap</option>
                  <option value="docker">Tier 3: Container (Docker/Podman)</option>
                  <option value="microvm">Tier 4: MicroVM (gVisor KVM)</option>
                </select>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Allowed Write Globs</label>
                <input
                  disabled={mandateReadOnly}
                  value={mandateAllowedGlobs}
                  onChange={(e) => setMandateAllowedGlobs(e.target.value)}
                  placeholder="src/**, tests/**"
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white disabled:opacity-45"
                />
              </div>
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Denied Write Globs</label>
                <input
                  value={mandateDeniedGlobs}
                  onChange={(e) => setMandateDeniedGlobs(e.target.value)}
                  placeholder=".github/**, **/.env*"
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white"
                />
              </div>
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Max Duration (sec)</label>
                <input
                  type="number"
                  min={30}
                  max={3600}
                  value={mandateMaxDuration}
                  onChange={(e) => setMandateMaxDuration(e.target.value)}
                  placeholder="default"
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white"
                />
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 flex items-center gap-1.5 text-xs font-medium text-slate-300">
                <GitBranch className="h-3.5 w-3.5 text-violet-400" /> Isolation Mode
              </label>
              <div className="grid grid-cols-2 gap-2">
                {(["worktree", "direct"] as IsolationMode[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setIsolation(m)}
                    className={`rounded-lg border px-2 py-1.5 text-xs font-medium ${
                      isolation === m
                        ? "border-violet-500 bg-violet-500/15 text-violet-200"
                        : "border-slate-700 bg-slate-950 text-slate-400"
                    }`}
                  >
                    {m === "worktree" ? "Git Worktree" : "Direct Path"}
                  </button>
                ))}
              </div>
            </div>
            <div>
              <label className="mb-1 flex items-center gap-1.5 text-xs font-medium text-slate-300">
                <Terminal className="h-3.5 w-3.5 text-emerald-400" /> Execution Viewer
              </label>
              <div className="grid grid-cols-2 gap-2">
                {(["stream", "pty"] as ExecMode[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setExecMode(m)}
                    className={`rounded-lg border px-2 py-1.5 text-xs font-medium ${
                      execMode === m
                        ? "border-emerald-500 bg-emerald-500/15 text-emerald-200"
                        : "border-slate-700 bg-slate-950 text-slate-400"
                    }`}
                  >
                    {m === "stream" ? "Stream Logs" : "Interactive PTY"}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/50 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-slate-300">Named Env Profile</span>
              <select
                value={envProfile}
                onChange={(e) => setEnvProfile(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-white"
              >
                <option value="">None</option>
                {envProfiles.map((p) => (
                  <option key={p.name} value={p.name}>
                    {p.name} ({p.keys.length} keys)
                  </option>
                ))}
              </select>
            </div>
            <label className="flex items-center gap-2 text-xs text-slate-400">
              <input
                type="checkbox"
                checked={loadTargetDotenv}
                onChange={(e) => setLoadTargetDotenv(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900"
              />
              Also load target repo&rsquo;s <code className="font-mono">.env</code>
            </label>
            {!isCliEngine && (
              <label className="flex items-center gap-2 text-xs text-slate-400">
                <input
                  type="checkbox"
                  checked={autoApprove}
                  onChange={(e) => setAutoApprove(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900"
                />
                Auto-approve agent tool calls (for unattended scheduled runs)
              </label>
            )}
          </div>

          {error && (
            <div className="rounded-lg border border-rose-700/60 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5">
          <button
            onClick={onClose}
            className="rounded-lg border border-slate-700 px-4 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            disabled={submitting}
            onClick={handleSave}
            className="rounded-lg bg-amber-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
          >
            {submitting ? "Saving..." : editingTemplate ? "Update Bundle" : "Save Bundle"}
          </button>
        </div>
      </div>
    </div>
  );
}
