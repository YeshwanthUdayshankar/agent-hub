import { useEffect, useMemo, useRef, useState } from "react";
import { X, Play, Terminal, GitBranch, Shield, ShieldCheck, Lock, Eye, AlertTriangle, Bookmark, ChevronDown, ChevronRight, Sparkles, Search, CheckCircle2 } from "lucide-react";
import { api } from "../api";
import type {
  AssetInfo,
  BrainInfo,
  CliProbeResponse,
  EngineInputSpec,
  EnvProfileSummary,
  ExecMode,
  IsolationMode,
  RepoInfo,
  RunnerAdapterInfo,
  RunRecord,
  SecurityCapabilities,
  SecurityProfile,
  TemplateRecord,
} from "../types";

interface Props {
  initialAsset?: AssetInfo | null;
  initialRepoId?: string | null;
  initialRunMode?: "direct" | "agent";
  repos: RepoInfo[];
  assets: AssetInfo[];
  templates: TemplateRecord[];
  runners: RunnerAdapterInfo[];
  envProfiles: EnvProfileSummary[];
  onClose: () => void;
  onLaunched: (run: RunRecord) => void;
  onTemplateSaved?: (tpl: TemplateRecord) => void;
}

export function RunModal({
  initialAsset,
  initialRepoId,
  initialRunMode,
  repos,
  assets,
  templates,
  runners,
  envProfiles,
  onClose,
  onLaunched,
  onTemplateSaved,
}: Props) {
  const runnableAssets = useMemo(
    () =>
      assets.filter(
        (a) =>
          a.kind === "cli-engine" ||
          a.kind === "skill" ||
          a.kind === "subagent" ||
          a.kind === "instruction"
      ),
    [assets]
  );

  const [selectedAssetId, setSelectedAssetId] = useState<string>(initialAsset?.id || "");
  const selectedAsset = useMemo(
    () => runnableAssets.find((a) => a.id === selectedAssetId) || null,
    [runnableAssets, selectedAssetId]
  );

  const isCustomCli = selectedAssetId === "__custom_cli__";
  const isCliEngine = selectedAsset?.kind === "cli-engine";
  const isCliCapable = isCliEngine || isCustomCli;
  const engineMeta = isCliEngine ? (selectedAsset.metadata as Record<string, unknown>) : null;
  const engineInputs = (engineMeta?.inputs || {}) as Record<string, EngineInputSpec>;
  const engineExec = (engineMeta?.execution || {}) as {
    mode?: ExecMode;
    default_isolation?: IsolationMode;
  };

  const [runMode, setRunMode] = useState<"direct" | "agent">(
    initialRunMode === "agent" ? "agent" : "direct"
  );
  const isCliAsAgent = isCliCapable && runMode === "agent";
  const [cliCommand, setCliCommand] = useState("");
  const [cliBaseArgsText, setCliBaseArgsText] = useState("");
  const [companionClisText, setCompanionClisText] = useState("");
  const [allowEdits, setAllowEdits] = useState(true);
  const [maxSteps, setMaxSteps] = useState(10);
  const [brainId, setBrainId] = useState("auto");
  const [brains, setBrains] = useState<BrainInfo[]>([]);
  const [recommendedBrainId, setRecommendedBrainId] = useState<string | null>(null);
  const [probingCli, setProbingCli] = useState(false);
  const [cliProbe, setCliProbe] = useState<CliProbeResponse | null>(null);

  const availableRunners = runners.filter((r) => r.available);
  const [runnerCli, setRunnerCli] = useState<string>(availableRunners[0]?.id || runners[0]?.id || "agy");
  const [targetRepoId, setTargetRepoId] = useState<string>(
    initialRepoId || initialAsset?.repo_id || repos[0]?.id || ""
  );
  const [prompt, setPrompt] = useState("");
  const [inputs, setInputs] = useState<Record<string, unknown>>(() => {
    const init: Record<string, unknown> = {};
    for (const [k, spec] of Object.entries(engineInputs)) {
      if (spec.default !== undefined && spec.default !== null) init[k] = spec.default;
    }
    return init;
  });
  const [ephemeralIds, setEphemeralIds] = useState<string[]>([]);
  const [isolation, setIsolation] = useState<IsolationMode>(
    isCliEngine && initialRunMode !== "agent" ? engineExec.default_isolation || "direct" : "worktree"
  );
  const [execMode, setExecMode] = useState<ExecMode>(
    isCliEngine && initialRunMode !== "agent" ? engineExec.mode || "stream" : "stream"
  );
  const [envProfile, setEnvProfile] = useState<string>("");
  const [loadTargetDotenv, setLoadTargetDotenv] = useState(false);
  const [autoApprove, setAutoApprove] = useState(false);
  const [modelOverride, setModelOverride] = useState("");
  const [keepSessionOpen, setKeepSessionOpen] = useState(true);
  const [securityProfile, setSecurityProfile] = useState<SecurityProfile>(
    isCliEngine && initialRunMode !== "agent" ? "monitored" : "safe_sandbox"
  );
  const [secCaps, setSecCaps] = useState<SecurityCapabilities | null>(null);
  const [showSandboxDetails, setShowSandboxDetails] = useState(false);
  const [mandateReadOnly, setMandateReadOnly] = useState(false);
  const [mandateAllowedGlobs, setMandateAllowedGlobs] = useState("");
  const [mandateDeniedGlobs, setMandateDeniedGlobs] = useState("");
  const [mandateMaxDuration, setMandateMaxDuration] = useState("");
  const sandboxDetailsRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (showSandboxDetails) {
      window.requestAnimationFrame(() => {
        sandboxDetailsRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    }
  }, [showSandboxDetails]);
  const [allowlistText, setAllowlistText] = useState("");
  const [sandboxBackend, setSandboxBackend] = useState<import("../types").SandboxBackendPreference>("auto");
  const [cliAuthPassthrough, setCliAuthPassthrough] = useState(true);
  const [selectedTemplateId, setSelectedTemplateId] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const caps = await api.securityCapabilities();
        setSecCaps(caps);
        setAllowlistText(caps.default_allowlist.join(", "));
      } catch {
        // ignore
      }
    })();
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        const res = await api.brains(envProfile || undefined);
        setBrains(res.brains);
        setRecommendedBrainId(res.recommended_brain_id);
      } catch {
        // ignore
      }
    })();
  }, [envProfile]);

  const handleProbeCustomCli = async () => {
    if (!cliCommand.trim()) return;
    setProbingCli(true);
    setError(null);
    try {
      const baseArgs = cliBaseArgsText.trim().split(/\s+/).filter(Boolean);
      const res = await api.probeCliTool({ binary: cliCommand.trim(), base_args: baseArgs });
      setCliProbe(res);
      if (!res.available) setError(res.error || `CLI '${cliCommand.trim()}' not found`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setProbingCli(false);
    }
  };
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [templateName, setTemplateName] = useState("");
  const [templateSavedNotice, setTemplateSavedNotice] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const applyTemplate = (tplId: string) => {
    setSelectedTemplateId(tplId);
    const tpl = templates.find((t) => t.id === tplId);
    if (!tpl) return;
    setSelectedAssetId(tpl.asset_id || "");
    if (tpl.target_repo_id) setTargetRepoId(tpl.target_repo_id);
    if (tpl.runner_cli) setRunnerCli(tpl.runner_cli);
    if (tpl.brain_id) setBrainId(tpl.brain_id);
    setPrompt(tpl.prompt || "");
    setInputs({ ...(tpl.inputs || {}) });
    setEphemeralIds(tpl.ephemeral_asset_ids || []);
    if (tpl.isolation_mode) setIsolation(tpl.isolation_mode);
    setExecMode(tpl.exec_mode || "stream");
    setEnvProfile(tpl.env_profile || "");
    setLoadTargetDotenv(Boolean(tpl.load_target_dotenv));
    setAutoApprove(Boolean(tpl.auto_approve));
    if (tpl.security_profile) setSecurityProfile(tpl.security_profile);
    if (tpl.sandbox_backend) setSandboxBackend(tpl.sandbox_backend);
    if (tpl.mandate) {
      setMandateReadOnly(tpl.mandate.allow_edits === false);
      setMandateAllowedGlobs((tpl.mandate.allowed_write_globs || []).join(", "));
      setMandateDeniedGlobs((tpl.mandate.denied_write_globs || []).join(", "));
      setMandateMaxDuration(
        tpl.mandate.max_duration_seconds ? String(tpl.mandate.max_duration_seconds) : ""
      );
    }
  };

  const handleSaveAsTemplate = async () => {
    if (!templateName.trim()) {
      setError("Enter a name to save this configuration as an Agent Bundle.");
      return;
    }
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
          title: `${templateName.trim()} Mandate`,
          allow_edits: !mandateReadOnly,
          allowed_write_globs: mandateReadOnly ? [] : parsedAllowGlobs,
          denied_write_globs: parsedDenyGlobs,
          max_duration_seconds:
            maxDurNum !== null && !Number.isNaN(maxDurNum) && maxDurNum > 0 ? Math.round(maxDurNum) : null,
          security_profile: securityProfile,
        }
      : null;

    const effAdapter: "cli-engine" | "coding-cli" | "cli-agent" = isCliAsAgent
      ? "cli-agent"
      : isCliEngine
      ? "cli-engine"
      : "coding-cli";

    try {
      const saved = await api.createTemplate({
        name: templateName.trim(),
        asset_id: selectedAssetId && selectedAssetId !== "__custom_cli__" ? selectedAssetId : null,
        adapter: effAdapter,
        runner_cli: isCliEngine || isCliAsAgent ? null : runnerCli,
        brain_id: isCliAsAgent ? (brainId === "auto" ? null : brainId) : `cli:${runnerCli}`,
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
      });
      setSavingTemplate(false);
      setTemplateName("");
      setTemplateSavedNotice(`Saved Agent Bundle “${saved.name}” — now available in Agent Bundles & Schedules.`);
      onTemplateSaved?.(saved);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleAssetChange = (id: string) => {
    setSelectedAssetId(id);
    setCliProbe(null);
    if (id === "__custom_cli__") {
      setRunMode("agent");
      setExecMode("stream");
      setIsolation("worktree");
      setSecurityProfile("safe_sandbox");
      return;
    }
    const next = runnableAssets.find((a) => a.id === id);
    if (next?.kind === "cli-engine") {
      const m = next.metadata as Record<string, unknown>;
      const ex = (m.execution || {}) as { mode?: ExecMode; default_isolation?: IsolationMode };
      setRunMode("direct");
      setExecMode(ex.mode || "stream");
      setIsolation(ex.default_isolation || "direct");
      setSecurityProfile("monitored");
      const nextInputs: Record<string, unknown> = {};
      const specs = (m.inputs || {}) as Record<string, EngineInputSpec>;
      for (const [k, s] of Object.entries(specs)) {
        if (s.default !== undefined && s.default !== null) nextInputs[k] = s.default;
      }
      setInputs(nextInputs);
    } else {
      setRunMode("direct");
      setExecMode("stream");
      setIsolation("worktree");
      setSecurityProfile("safe_sandbox");
    }
  };

  const handleRunModeChange = (mode: "direct" | "agent") => {
    setRunMode(mode);
    if (mode === "agent") {
      setExecMode("stream");
      setIsolation("worktree");
      setSecurityProfile("safe_sandbox");
    } else if (isCliEngine) {
      setExecMode(engineExec.mode || "stream");
      setIsolation(engineExec.default_isolation || "direct");
      setSecurityProfile("monitored");
    }
  };

  const toggleEphemeral = (id: string) => {
    setEphemeralIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleLaunch = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const parsedAllowlist = allowlistText
        .split(/[\n,]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const parsedBaseArgs = cliBaseArgsText
        .trim()
        .split(/\s+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const parsedCompanions = companionClisText
        .split(/[\n,]/)
        .map((s) => s.trim())
        .filter(Boolean);

      if (isCustomCli && !cliCommand.trim()) {
        setError("Enter a local CLI binary name or executable path (e.g. ruff, pytest, eslint).");
        setSubmitting(false);
        return;
      }

      const effAdapter: "cli-engine" | "coding-cli" | "cli-agent" = isCliAsAgent
        ? "cli-agent"
        : isCliCapable
        ? "cli-engine"
        : "coding-cli";

      const parsedAllowGlobs = mandateAllowedGlobs
        .split(/[\n,]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const parsedDenyGlobs = mandateDeniedGlobs
        .split(/[\n,]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const parsedMaxDur = mandateMaxDuration.trim() ? Number(mandateMaxDuration.trim()) : null;
      const hasMandate =
        mandateReadOnly ||
        parsedAllowGlobs.length > 0 ||
        parsedDenyGlobs.length > 0 ||
        (parsedMaxDur !== null && !Number.isNaN(parsedMaxDur) && parsedMaxDur > 0);
      const mandatePayload = hasMandate
        ? {
            title: `Scoped Mandate (${selectedAssetId || "task"})`,
            reason: prompt.trim().slice(0, 140) || "User-configured Immutable Mandate",
            allow_edits: !mandateReadOnly,
            allowed_write_globs: parsedAllowGlobs,
            denied_write_globs: parsedDenyGlobs,
            max_duration_seconds: parsedMaxDur && parsedMaxDur > 0 ? Math.round(parsedMaxDur) : null,
            security_profile: securityProfile,
          }
        : null;

      const run = await api.startRun({
        asset_id: isCustomCli ? null : selectedAssetId || null,
        adapter: effAdapter,
        run_mode: isCliAsAgent ? "agent" : "direct",
        runner_cli: effAdapter === "coding-cli" ? runnerCli : null,
        brain_id: isCliAsAgent ? brainId : null,
        model: (effAdapter === "coding-cli" || isCliAsAgent) && modelOverride.trim() ? modelOverride.trim() : null,
        cli_command: isCustomCli ? cliCommand.trim() : null,
        cli_base_args: isCustomCli ? parsedBaseArgs : [],
        companion_clis: isCliAsAgent ? parsedCompanions : [],
        allow_edits: mandateReadOnly ? false : isCliAsAgent ? allowEdits : true,
        max_steps: isCliAsAgent ? maxSteps : 10,
        target_repo_id: targetRepoId || null,
        prompt,
        inputs: isCliEngine && !isCliAsAgent ? inputs : {},
        ephemeral_asset_ids: isCliEngine && !isCliAsAgent ? [] : ephemeralIds,
        isolation_mode: isolation,
        exec_mode: isCliAsAgent ? "stream" : execMode,
        env_profile: envProfile || null,
        load_target_dotenv: loadTargetDotenv,
        auto_approve: effAdapter === "coding-cli" || isCliAsAgent ? autoApprove : false,
        keep_session_open:
          (effAdapter === "coding-cli" || isCliAsAgent) && execMode === "stream" ? keepSessionOpen : false,
        security_profile: securityProfile,
        network_allowlist: securityProfile === "safe_sandbox" ? parsedAllowlist : [],
        sandbox_backend: sandboxBackend,
        cli_auth_passthrough: cliAuthPassthrough,
        mandate: mandatePayload,
      });
      onLaunched(run);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  const ephemeralCandidates = assets.filter(
    (a) => (a.kind === "skill" || a.kind === "subagent") && a.id !== selectedAssetId
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <div className="w-full max-w-2xl rounded-xl border border-slate-800 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2">
            <Play className="h-4 w-4 text-emerald-400" />
            <div>
              <h2 className="text-base font-semibold text-white">Run Agent / Skill / Engine</h2>
              <p className="text-xs text-slate-400">
                Execute any discovered engine, skill, or subagent against any local repository
              </p>
            </div>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5 max-h-[75vh] overflow-y-auto">
          {templates.length > 0 && (
            <div className="flex items-center gap-2 rounded-lg border border-amber-800/40 bg-amber-950/15 px-3 py-2">
              <Bookmark className="h-3.5 w-3.5 shrink-0 text-amber-400" />
              <span className="shrink-0 text-xs font-medium text-amber-200">Load Template:</span>
              <select
                value={selectedTemplateId}
                onChange={(e) => applyTemplate(e.target.value)}
                className="flex-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white"
              >
                <option value="">Custom run (no template)</option>
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Asset to Run (optional for freeform task)
              </label>
              <select
                value={selectedAssetId}
                onChange={(e) => handleAssetChange(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                <option value="">Freeform Coding Agent Task</option>
                <option value="__custom_cli__">Custom Local CLI (Any Binary)</option>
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
                    {r.name} {r.git_branch ? `(${r.git_branch})` : "(no-git)"}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* CLI Direct vs CLI-as-Agent mode switcher */}
          {isCliCapable && (
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-200">CLI Execution Mode</span>
                <span className="text-[11px] text-slate-400">
                  {isCliAsAgent
                    ? "Goal-driven agent loop using any available cloud or local model"
                    : "Deterministic single-shot CLI run (zero LLM cost)"}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => handleRunModeChange("direct")}
                  className={`flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition ${
                    runMode === "direct"
                      ? "border-sky-500 bg-sky-500/15 text-sky-200"
                      : "border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                  }`}
                >
                  <Terminal className="h-3.5 w-3.5" />
                  Run as CLI (Direct)
                </button>
                <button
                  type="button"
                  onClick={() => handleRunModeChange("agent")}
                  className={`flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition ${
                    runMode === "agent"
                      ? "border-violet-500 bg-violet-500/15 text-violet-200"
                      : "border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                  }`}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  Run as Agent (Goal-Driven)
                </button>
              </div>
            </div>
          )}

          {/* Custom Local CLI binary & args */}
          {isCustomCli && (
            <div className="space-y-2.5 rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
              <div className="text-xs font-semibold text-emerald-300">Custom Local CLI Binary</div>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={cliCommand}
                  onChange={(e) => setCliCommand(e.target.value)}
                  placeholder="Binary name or path (e.g. ruff, pytest, eslint, trivy, /usr/bin/python3)"
                  className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
                />
                <button
                  type="button"
                  onClick={handleProbeCustomCli}
                  disabled={probingCli || !cliCommand.trim()}
                  className="inline-flex items-center gap-1 rounded-lg border border-sky-700/60 bg-sky-950/50 px-2.5 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-900/60 disabled:opacity-50"
                >
                  <Search className="h-3.5 w-3.5" />
                  {probingCli ? "Probing..." : "Probe --help"}
                </button>
              </div>
              <input
                type="text"
                value={cliBaseArgsText}
                onChange={(e) => setCliBaseArgsText(e.target.value)}
                placeholder="Optional base arguments (e.g. check --output-format concise)"
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
              />
              {cliProbe?.available && (
                <div className="rounded border border-emerald-800/50 bg-emerald-950/25 px-2.5 py-1.5 text-[11px] text-emerald-200">
                  <div className="flex items-center gap-1.5">
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                    <span className="font-mono">{cliProbe.resolved_path}</span>
                    {cliProbe.version && <span className="text-slate-400">· {cliProbe.version}</span>}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Adapter-specific section */}
          {isCliAsAgent ? (
            <div className="space-y-3 rounded-lg border border-violet-800/50 bg-violet-950/15 p-3.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-violet-200">
                  CLI Agent Configuration · {isCustomCli ? cliCommand || "Custom CLI" : selectedAsset?.name}
                </span>
                <span className="text-[11px] text-violet-300/75">
                  Auto-probes --help · Safe Sandbox enforced
                </span>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">
                  Model / Brain (Any Available Cloud, Local API, or Coding CLI)
                </label>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => setBrainId("auto")}
                    className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                      brainId === "auto"
                        ? "border-violet-400 bg-violet-500/20 text-violet-100"
                        : "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-600"
                    }`}
                  >
                    Auto{recommendedBrainId ? ` (${recommendedBrainId})` : ""}
                  </button>
                  {brains.map((b) => (
                    <button
                      key={b.id}
                      type="button"
                      disabled={!b.available}
                      title={b.reason}
                      onClick={() => setBrainId(b.id)}
                      className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                        brainId === b.id && b.available
                          ? "border-violet-400 bg-violet-500/20 text-violet-100"
                          : b.available
                          ? "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-600"
                          : "border-slate-800 bg-slate-950/40 text-slate-600 cursor-not-allowed"
                      }`}
                    >
                      {b.name.replace(" (Coding CLI)", " CLI").replace(" (Local OpenAI-Compatible)", "")}
                      {b.available ? "" : " (unavailable)"}
                    </button>
                  ))}
                </div>
                <p className="mt-1 text-[11px] text-slate-400">
                  Direct API brains use keys from your shell or selected Env Profile; Coding CLI brains reuse your installed CLI runtime.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    Model Override (optional)
                  </label>
                  <input
                    value={modelOverride}
                    onChange={(e) => setModelOverride(e.target.value)}
                    placeholder="Default model (e.g. gpt-4.1, claude-sonnet-4-5, gemini-2.5-pro)"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    Max Agent Steps
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={maxSteps}
                    onChange={(e) => setMaxSteps(Math.max(1, Math.min(50, Number(e.target.value) || 10)))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">
                  Goal / Task Prompt
                </label>
                <textarea
                  rows={3}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder="Describe the goal (e.g. Run the linter, fix safe errors in the worktree, re-run until clean, and save a summary report)..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-violet-500 focus:outline-none"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    Companion CLI Allowlist (optional)
                  </label>
                  <input
                    value={companionClisText}
                    onChange={(e) => setCompanionClisText(e.target.value)}
                    placeholder="Strict single-CLI by default (e.g. pytest, git)"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
                  />
                </div>
                <label className="mt-5 flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={allowEdits}
                    onChange={(e) => setAllowEdits(e.target.checked)}
                  />
                  <span>Allow edits in isolated worktree (uncheck for read-only analysis)</span>
                </label>
              </div>
            </div>
          ) : isCliEngine ? (
            <div className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
              <div className="text-xs font-semibold text-sky-300">
                CLI Engine Parameters · {selectedAsset.name}
              </div>
              {Object.entries(engineInputs).map(([key, spec]) => (
                <div key={key}>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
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
                      <option value="">Use Target Repository selected above</option>
                      {repos.map((r) => (
                        <option key={r.id} value={r.path}>
                          {r.name} ({r.path})
                        </option>
                      ))}
                    </select>
                  ) : spec.type === "boolean" ? (
                    <label className="flex items-center gap-2 text-xs text-slate-300">
                      <input
                        type="checkbox"
                        checked={Boolean(inputs[key] ?? spec.default ?? false)}
                        onChange={(e) => setInputs((p) => ({ ...p, [key]: e.target.checked }))}
                      />
                      <span>{spec.description || "Enabled"}</span>
                    </label>
                  ) : (
                    <input
                      type={spec.type === "integer" ? "number" : "text"}
                      value={String(inputs[key] ?? "")}
                      onChange={(e) => setInputs((p) => ({ ...p, [key]: e.target.value }))}
                      placeholder={spec.description || String(spec.default ?? "")}
                      className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
                    />
                  )}
                </div>
              ))}
              {Object.keys(engineInputs).length === 0 && (
                <p className="text-xs text-slate-500">No extra parameters required for this engine.</p>
              )}
            </div>
          ) : isCustomCli ? null : (
            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">
                  Coding Agent CLI Runtime
                </label>
                <div className="flex flex-wrap gap-2">
                  {runners.map((r) => (
                    <button
                      key={r.id}
                      type="button"
                      disabled={!r.available}
                      onClick={() => setRunnerCli(r.id)}
                      className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                        runnerCli === r.id && r.available
                          ? "border-sky-500 bg-sky-500/15 text-sky-200"
                          : r.available
                          ? "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-600"
                          : "border-slate-800 bg-slate-950/40 text-slate-600 cursor-not-allowed"
                      }`}
                    >
                      {r.id} {r.available ? "" : "(not installed)"}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">
                  Model Override (optional)
                </label>
                <input
                  value={modelOverride}
                  onChange={(e) => setModelOverride(e.target.value)}
                  placeholder="Leave blank for CLI default (e.g. sonnet, gemini-2.5-pro)"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-slate-300">Task Prompt</label>
                <textarea
                  rows={3}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder="Describe what the agent should do in the target repository..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
                />
              </div>

              {ephemeralCandidates.length > 0 && (
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    Ephemeral Skills / Subagents (zero-mutation worktree overlay)
                  </label>
                  <div className="max-h-28 space-y-1 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
                    {ephemeralCandidates.map((a) => (
                      <label
                        key={a.id}
                        className="flex items-center justify-between rounded px-2 py-1 text-xs hover:bg-slate-900 cursor-pointer"
                      >
                        <span className="flex items-center gap-2 text-slate-200">
                          <input
                            type="checkbox"
                            checked={ephemeralIds.includes(a.id)}
                            onChange={() => toggleEphemeral(a.id)}
                          />
                          {a.name}
                          <span className="text-[10px] text-slate-500">({a.kind})</span>
                        </span>
                        <span className="text-[10px] text-slate-500">{a.repo_name || a.scope}</span>
                      </label>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Execution & Isolation Controls */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 flex items-center gap-1.5 text-xs font-medium text-slate-300">
                <GitBranch className="h-3.5 w-3.5 text-violet-400" /> Isolation Mode
              </label>
              <div className="grid grid-cols-2 gap-1.5">
                {(["worktree", "direct"] as IsolationMode[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setIsolation(m)}
                    className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium ${
                      isolation === m
                        ? "border-violet-500 bg-violet-500/15 text-violet-200"
                        : "border-slate-800 bg-slate-950 text-slate-400"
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
              <div className="grid grid-cols-2 gap-1.5">
                {(["stream", "pty"] as ExecMode[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setExecMode(m)}
                    className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium ${
                      execMode === m
                        ? "border-emerald-500 bg-emerald-500/15 text-emerald-200"
                        : "border-slate-800 bg-slate-950 text-slate-400"
                    }`}
                  >
                    {m === "stream" ? "Stream Logs" : "Interactive PTY"}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Security & Sandbox Profile Selector */}
          <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" /> Security &amp; OS Sandbox Profile
              </label>
              {secCaps && (
                <span className="font-mono text-[10px] text-slate-400">
                  {secCaps.bwrap_works
                    ? "bwrap ready"
                    : secCaps.seatbelt_works
                    ? "macOS Seatbelt ready"
                    : secCaps.recommended_backend && secCaps.recommended_backend !== "host-monitored"
                    ? `${secCaps.recommended_backend} sandbox ready`
                    : "host-monitored"}{" "}
                  · {secCaps.strace_works ? "strace OS audit" : "proxy+diff audit"}
                </span>
              )}
            </div>
            <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
              {(
                [
                  {
                    id: "safe_sandbox" as SecurityProfile,
                    label: "Safe Sandbox",
                    sub: "RO OS · Allowlist Net",
                    icon: ShieldCheck,
                    activeCls: "border-emerald-500 bg-emerald-500/15 text-emerald-200",
                  },
                  {
                    id: "airgapped" as SecurityProfile,
                    label: "Air-Gapped",
                    sub: "Zero Network",
                    icon: Lock,
                    activeCls: "border-sky-500 bg-sky-500/15 text-sky-200",
                  },
                  {
                    id: "monitored" as SecurityProfile,
                    label: "Monitored",
                    sub: "Host + OS Audit",
                    icon: Eye,
                    activeCls: "border-violet-500 bg-violet-500/15 text-violet-200",
                  },
                  {
                    id: "unrestricted" as SecurityProfile,
                    label: "Unrestricted",
                    sub: "No Sandbox",
                    icon: AlertTriangle,
                    activeCls: "border-amber-500 bg-amber-500/15 text-amber-200",
                  },
                ] as const
              ).map((p) => {
                const Icon = p.icon;
                const active = securityProfile === p.id;
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => setSecurityProfile(p.id)}
                    className={`rounded-lg border p-2 text-left transition ${
                      active ? p.activeCls : "border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold">
                      <Icon className="h-3.5 w-3.5 shrink-0" />
                      {p.label}
                    </div>
                    <div className="mt-0.5 text-[10px] opacity-80">{p.sub}</div>
                  </button>
                );
              })}
            </div>

            {securityProfile !== "unrestricted" && (
              <div>
                <button
                  type="button"
                  onClick={() => setShowSandboxDetails((v) => !v)}
                  className="flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-200"
                >
                  {showSandboxDetails ? (
                    <ChevronDown className="h-3 w-3" />
                  ) : (
                    <ChevronRight className="h-3 w-3" />
                  )}
                  Sandbox Policy &amp; Network Allowlist Details
                </button>
                {showSandboxDetails && (
                  <div
                    ref={sandboxDetailsRef}
                    className="mt-2 space-y-2 rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-[11px]"
                  >
                    {(securityProfile === "safe_sandbox" || securityProfile === "airgapped") && (
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <label className="font-medium text-slate-300">
                          Sandbox Isolation Backend (Tier 1–4):
                        </label>
                        <select
                          value={sandboxBackend}
                          onChange={(e) =>
                            setSandboxBackend(
                              e.target.value as import("../types").SandboxBackendPreference
                            )
                          }
                          className="rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[10px] text-white"
                        >
                          <option value="auto">Auto ({secCaps?.recommended_backend || "bwrap"})</option>
                          <option value="bwrap" disabled={!secCaps?.bwrap_works}>
                            Linux Bubblewrap (bwrap) {secCaps?.bwrap_works ? "✓" : "(unavailable)"}
                          </option>
                          <option value="seatbelt" disabled={!secCaps?.seatbelt_works}>
                            macOS Seatbelt {secCaps?.seatbelt_works ? "✓" : "(unavailable)"}
                          </option>
                          <option value="docker" disabled={!secCaps?.docker_available}>
                            Docker Container {secCaps?.docker_available ? "" : "(unavailable)"}
                          </option>
                          <option value="microvm">
                            Tier-4 MicroVM ({secCaps?.microvm_ready ? secCaps.microvm_backend : "fail-closed if unconfigured"})
                          </option>
                        </select>
                      </div>
                    )}
                    {sandboxBackend === "microvm" && secCaps && !secCaps.microvm_ready && (
                      <div className="rounded border border-amber-700/50 bg-amber-950/30 px-2 py-1.5 text-[10px] text-amber-200">
                        {secCaps.microvm_setup_hint}
                      </div>
                    )}
                    {securityProfile === "safe_sandbox" && (
                      <div>
                        <label className="mb-1 block font-medium text-slate-300">
                          Allowed Outbound Domains (all other domains blocked via --unshare-net proxy)
                        </label>
                        <textarea
                          rows={2}
                          value={allowlistText}
                          onChange={(e) => setAllowlistText(e.target.value)}
                          className="w-full rounded border border-slate-700 bg-slate-950 p-1.5 font-mono text-[10px] text-slate-200"
                        />
                      </div>
                    )}
                    {!isCliEngine && (securityProfile === "safe_sandbox" || securityProfile === "airgapped") && (
                      <label className="flex items-start gap-2 text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          className="mt-0.5"
                          checked={cliAuthPassthrough}
                          onChange={(e) => setCliAuthPassthrough(e.target.checked)}
                        />
                        <span>
                          <strong>Scoped CLI auth passthrough</strong> — mounts only the selected coding CLI&apos;s own auth directory (never <code className="font-mono">~/.ssh</code>, <code className="font-mono">~/.aws</code>, host D-Bus keyring, or other repos). For OS-keyring-backed CLIs, supply an API key via an Env Profile or use <em>Monitored</em> mode.
                        </span>
                      </label>
                    )}
                    <div className="border-t border-slate-800 pt-2 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-violet-200">
                          Immutable Execution Mandate (Kernel &amp; Glob Scope)
                        </span>
                        <label className="flex items-center gap-1.5 text-[10px] text-slate-300 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={mandateReadOnly}
                            onChange={(e) => setMandateReadOnly(e.target.checked)}
                          />
                          <span>Read-Only Workspace (kernel --ro-bind / EROFS)</span>
                        </label>
                      </div>
                      {!mandateReadOnly && (
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                          <div>
                            <label className="mb-0.5 block text-[10px] text-slate-400">Allowed Write Globs</label>
                            <input
                              value={mandateAllowedGlobs}
                              onChange={(e) => setMandateAllowedGlobs(e.target.value)}
                              placeholder="src/**, tests/**"
                              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[10px] text-slate-200"
                            />
                          </div>
                          <div>
                            <label className="mb-0.5 block text-[10px] text-slate-400">Denied Write Globs</label>
                            <input
                              value={mandateDeniedGlobs}
                              onChange={(e) => setMandateDeniedGlobs(e.target.value)}
                              placeholder=".github/**, *.env"
                              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[10px] text-slate-200"
                            />
                          </div>
                          <div>
                            <label className="mb-0.5 block text-[10px] text-slate-400">Max Duration (sec)</label>
                            <input
                              type="number"
                              min="5"
                              value={mandateMaxDuration}
                              onChange={(e) => setMandateMaxDuration(e.target.value)}
                              placeholder="default"
                              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[10px] text-slate-200"
                            />
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Env & Secrets */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2.5">
            <div className="flex items-center gap-2 text-xs text-slate-300">
              <Shield className="h-3.5 w-3.5 text-amber-400" />
              <span>Env Profile:</span>
              <select
                value={envProfile}
                onChange={(e) => setEnvProfile(e.target.value)}
                className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
              >
                <option value="">Shell env only</option>
                {envProfiles.map((p) => (
                  <option key={p.name} value={p.name}>
                    {p.name} ({p.keys.length} vars)
                  </option>
                ))}
              </select>
            </div>
            <label className="flex items-center gap-1.5 text-xs text-slate-400 cursor-pointer">
              <input
                type="checkbox"
                checked={loadTargetDotenv}
                onChange={(e) => setLoadTargetDotenv(e.target.checked)}
              />
              <span>Load target repo .env (redacted in logs)</span>
            </label>
          </div>

          {(!isCliCapable || isCliAsAgent) && (
            <div className="space-y-2">
              {execMode === "stream" && (
                <label className="flex items-start gap-2 rounded-lg border border-sky-800/50 bg-sky-950/20 px-3 py-2.5 text-xs text-sky-200 cursor-pointer">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={keepSessionOpen}
                    onChange={(e) => setKeepSessionOpen(e.target.checked)}
                  />
                  <div>
                    <div className="font-medium">
                      Multi-turn interactive session (keep context open for follow-up input)
                    </div>
                    <div className="text-[11px] text-sky-300/75">
                      Pauses in <code className="font-mono">awaiting_input</code> after each turn so you can answer the agent&apos;s questions or give follow-up instructions while preserving its native conversation context &amp; worktree.
                    </div>
                  </div>
                </label>
              )}
              <label className="flex items-start gap-2 rounded-lg border border-amber-800/50 bg-amber-950/20 px-3 py-2.5 text-xs text-amber-200 cursor-pointer">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={autoApprove}
                  onChange={(e) => setAutoApprove(e.target.checked)}
                />
                <div>
                  <div className="font-medium">
                    Auto-approve tool permissions (headless mode)
                  </div>
                  <div className="text-[11px] text-amber-300/75">
                    Passes <code className="font-mono">--dangerously-skip-permissions</code> (agy/claude) or{" "}
                    <code className="font-mono">--yolo</code> (gemini) so headless runs can execute shell commands and file edits without blocking on prompts. Recommended with <strong>Git Worktree</strong> isolation.
                  </div>
                </div>
              </label>
            </div>
          )}

          {templateSavedNotice && (
            <div className="rounded-lg border border-emerald-800/60 bg-emerald-950/50 px-3 py-2 text-xs text-emerald-200">
              {templateSavedNotice}
            </div>
          )}

          {savingTemplate && (
            <div className="flex items-center gap-2 rounded-lg border border-amber-700/60 bg-slate-950 p-2.5">
              <input
                value={templateName}
                onChange={(e) => setTemplateName(e.target.value)}
                placeholder="Template name (e.g. Nightly VulnBox Scan)"
                className="flex-1 rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-amber-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={handleSaveAsTemplate}
                className="rounded-md bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-500"
              >
                Save
              </button>
              <button
                type="button"
                onClick={() => setSavingTemplate(false)}
                className="rounded-md border border-slate-700 px-2.5 py-1.5 text-xs text-slate-300"
              >
                Cancel
              </button>
            </div>
          )}

          {error && (
            <div className="rounded-lg border border-red-900/60 bg-red-950/60 px-3 py-2 text-xs text-red-300">
              {error}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 px-5 py-3">
          <button
            type="button"
            onClick={() => {
              setSavingTemplate(true);
              setTemplateSavedNotice(null);
            }}
            className="flex items-center gap-1.5 rounded-lg border border-amber-700/60 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/20"
          >
            <Bookmark className="h-3.5 w-3.5" /> Save as Template
          </button>
          <div className="flex gap-2">
            <button
              onClick={onClose}
              className="rounded-lg border border-slate-700 px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              onClick={handleLaunch}
              disabled={submitting}
              className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {submitting ? "Launching..." : "Launch Run"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
