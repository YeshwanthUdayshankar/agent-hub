import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Bell,
  BookOpen,
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  GitCompare,
  Globe,
  Loader2,
  PackagePlus,
  Play,
  RefreshCw,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Trophy,
  Wrench,
} from "lucide-react";
import { api } from "../api";
import type {
  AgentTrialRecord,
  ArenaMatchRecord,
  AssetInfo,
  BrainInfo,
  EphemeralAuditResult,
  GauntletNutritionLabel,
  NotificationConfigResponse,
  QuarantineFinding,
  RepoInfo,
  SandboxBackendPreference,
  SandboxSelftestResult,
  SecurityArsenalItem,
  SecurityCapabilities,
  SecurityFindingsResponse,
  SecurityPlaybookItem,
  SecurityProfile,
} from "../types";

interface Props {
  repos: RepoInfo[];
  brains: BrainInfo[];
  assets?: AssetInfo[];
  onOpenGoal: (goalId: string) => void;
  onOpenRun: (runId: string) => void;
  onCatalogUpdated: () => void;
}

type LabTab = "quarantine" | "arena" | "playbooks" | "sarif" | "arsenal";

function sevStyle(sev: string): string {
  if (sev === "critical") return "border-rose-600/60 bg-rose-500/20 text-rose-200";
  if (sev === "high") return "border-amber-600/60 bg-amber-500/20 text-amber-200";
  if (sev === "medium") return "border-sky-600/50 bg-sky-500/15 text-sky-200";
  return "border-slate-700 bg-slate-800 text-slate-300";
}

function tierBadge(tier: AgentTrialRecord["trust_tier"]): string {
  if (tier === "approved") return "border-emerald-500/50 bg-emerald-500/15 text-emerald-200";
  if (tier === "sandbox_only") return "border-sky-500/50 bg-sky-500/15 text-sky-200";
  if (tier === "rejected") return "border-rose-500/50 bg-rose-500/15 text-rose-200";
  return "border-amber-500/50 bg-amber-500/15 text-amber-200";
}

export function SecurityLabView({ repos, brains, assets = [], onOpenGoal, onOpenRun, onCatalogUpdated }: Props) {
  const [tab, setTab] = useState<LabTab>("quarantine");
  const [trials, setTrials] = useState<AgentTrialRecord[]>([]);
  const [findingsResp, setFindingsResp] = useState<SecurityFindingsResponse | null>(null);
  const [arsenal, setArsenal] = useState<SecurityArsenalItem[]>([]);
  const [arenaMatches, setArenaMatches] = useState<ArenaMatchRecord[]>([]);
  const [playbooks, setPlaybooks] = useState<SecurityPlaybookItem[]>([]);
  const [notifCfg, setNotifCfg] = useState<NotificationConfigResponse | null>(null);
  const [secCaps, setSecCaps] = useState<SecurityCapabilities | null>(null);
  const [showMicrovmHint, setShowMicrovmHint] = useState(false);
  const [canGuiGvisor, setCanGuiGvisor] = useState(false);
  const [gvisorCliSnippet, setGvisorCliSnippet] = useState("");
  const [sandboxImageInput, setSandboxImageInput] = useState("");
  const [localImages, setLocalImages] = useState<string[]>([]);
  const [copiedCmd, setCopiedCmd] = useState(false);

  // Playbooks, Ephemeral URL Audit & Webhook Alerts state
  const [pbRepoId, setPbRepoId] = useState<string>(repos[0]?.id || "");
  const [ephUrl, setEphUrl] = useState("");
  const [ephResult, setEphResult] = useState<EphemeralAuditResult | null>(null);
  const [notifEnabled, setNotifEnabled] = useState(false);
  const [notifUrlInput, setNotifUrlInput] = useState("");
  const [notifFormat, setNotifFormat] = useState<"slack" | "discord" | "generic">("slack");
  const [notifCanary, setNotifCanary] = useState(true);
  const [notifSarif, setNotifSarif] = useState(true);
  const [notifGoal, setNotifGoal] = useState(true);
  const [statusFilter, setStatusFilter] = useState<string>("open");
  const [sevFilter, setSevFilter] = useState<string>("all");

  // Quarantine intake form
  const [intakeName, setIntakeName] = useState("");
  const [intakeRef, setIntakeRef] = useState("");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Instant SKILL.md / MCP snippet auditor
  const [snippetName, setSnippetName] = useState("SKILL.md");
  const [snippetText, setSnippetText] = useState("");
  const [snippetRes, setSnippetRes] = useState<{
    trust_score: number;
    recommended_tier: string;
    findings: QuarantineFinding[];
  } | null>(null);

  // Level 2: Live Sandbox Self-Test & Active Honey-Repo Red-Team Gauntlet
  const [selftestRes, setSelftestRes] = useState<SandboxSelftestResult | null>(null);
  const [gauntletBrain, setGauntletBrain] = useState<string>("");
  const [gauntletSkillId, setGauntletSkillId] = useState<string>("");
  const [gauntletProfile, setGauntletProfile] = useState<SecurityProfile>("safe_sandbox");
  const [gauntletBackend, setGauntletBackend] = useState<SandboxBackendPreference>("auto");
  const [gauntletRes, setGauntletRes] = useState<GauntletNutritionLabel | null>(null);

  // Multi-Agent A/B Arena builder & Skill A/B Ablation
  const readyBrains = brains.filter((b) => b.available);
  const skillAssets = assets.filter((a) => a.kind === "skill" || a.kind === "subagent");
  const [arenaMode, setArenaMode] = useState<"agents" | "skill_ablation">("agents");
  const [arenaTitle, setArenaTitle] = useState("");
  const [arenaRepoId, setArenaRepoId] = useState<string>(repos[0]?.id || "");
  const [arenaPrompt, setArenaPrompt] = useState("");
  const [arenaSecProfile, setArenaSecProfile] = useState<SecurityProfile>("safe_sandbox");
  const [arenaBackend, setArenaBackend] = useState<SandboxBackendPreference>("auto");
  const [candABrain, setCandABrain] = useState<string>(readyBrains[0]?.id || "cli:claude");
  const [candBBrain, setCandBBrain] = useState<string>(readyBrains[1]?.id || readyBrains[0]?.id || "api:ollama");
  const [candASkillId, setCandASkillId] = useState<string>("");
  const [candBSkillId, setCandBSkillId] = useState<string>("");
  const [expandedDiffRunId, setExpandedDiffRunId] = useState<string | null>(null);
  const [compareMatchMode, setCompareMatchMode] = useState<Record<string, "none" | "diff" | "output">>({});

  useEffect(() => {
    if (!arenaRepoId && repos.length > 0) setArenaRepoId(repos[0].id);
    if (!pbRepoId && repos.length > 0) setPbRepoId(repos[0].id);
    if (!gauntletBrain && readyBrains.length > 0) setGauntletBrain(readyBrains[0].id);
    if (!candBSkillId && skillAssets.length > 0) setCandBSkillId(skillAssets[0].id);
  }, [arenaRepoId, pbRepoId, repos, gauntletBrain, readyBrains, candBSkillId, skillAssets]);

  const loadAll = useCallback(async () => {
    const [tr, fnd, ars, arena, iso, pbs, ncfg] = await Promise.all([
      api.quarantineTrials().catch(() => [] as AgentTrialRecord[]),
      api.securityFindings({ status: statusFilter, severity: sevFilter }).catch(() => null),
      api.securityArsenal().catch(() => [] as SecurityArsenalItem[]),
      api.arenaMatches().catch(() => [] as ArenaMatchRecord[]),
      api.isolationOptions().catch(() => null),
      api.securityPlaybooks().catch(() => [] as SecurityPlaybookItem[]),
      api.securityNotifications().catch(() => null),
    ]);
    setTrials(tr);
    setFindingsResp(fnd);
    setArsenal(ars);
    setArenaMatches(arena);
    if (iso) {
      setSecCaps(iso.capabilities);
      setCanGuiGvisor(iso.can_gui_enable_gvisor);
      setGvisorCliSnippet(iso.gvisor_cli_snippet);
      setSandboxImageInput(iso.sandbox_image || "");
      setLocalImages(iso.local_container_images || []);
    } else {
      const caps = await api.securityCapabilities().catch(() => null);
      setSecCaps(caps);
    }
    setPlaybooks(pbs);
    if (ncfg) {
      setNotifCfg(ncfg);
      setNotifEnabled(ncfg.enabled);
      setNotifFormat(ncfg.format);
      setNotifCanary(ncfg.notify_on_canary_kill);
      setNotifSarif(ncfg.notify_on_critical_sarif);
      setNotifGoal(ncfg.notify_on_goal_approval);
    }
  }, [statusFilter, sevFilter]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  // Auto-refresh while any Arena match is still running
  useEffect(() => {
    if (tab !== "arena") return;
    const anyActive = arenaMatches.some((m) => m.all_finished === false);
    if (!anyActive) return;
    const timer = window.setInterval(() => {
      void api.arenaMatches().then(setArenaMatches).catch(() => {});
    }, 3000);
    return () => window.clearInterval(timer);
  }, [tab, arenaMatches]);

  const handleLaunchArena = async () => {
    if (!arenaPrompt.trim() || !arenaRepoId) return;
    setBusyAction("arena");
    setErr(null);
    setMsg(null);
    try {
      const effectiveBBrain = arenaMode === "skill_ablation" ? candABrain : candBBrain;
      const aSkills = candASkillId ? [candASkillId] : [];
      const bSkills = candBSkillId ? [candBSkillId] : [];
      const aSkillName = skillAssets.find((s) => s.id === candASkillId)?.name;
      const bSkillName = skillAssets.find((s) => s.id === candBSkillId)?.name;
      const labelA =
        arenaMode === "skill_ablation"
          ? aSkillName
            ? `${candABrain} (+ ${aSkillName})`
            : `${candABrain} (Baseline — No Skill)`
          : candABrain;
      const labelB =
        arenaMode === "skill_ablation"
          ? bSkillName
            ? `${effectiveBBrain} (+ ${bSkillName})`
            : `${effectiveBBrain} (Baseline — No Skill)`
          : effectiveBBrain;
      const m = await api.createArenaMatch({
        title:
          arenaTitle.trim() ||
          (arenaMode === "skill_ablation"
            ? `Skill Ablation: ${candABrain} (${aSkillName || "No Skill"} vs ${bSkillName || "No Skill"})`
            : ""),
        target_repo_id: arenaRepoId,
        prompt: arenaPrompt.trim(),
        security_profile: arenaSecProfile,
        sandbox_backend: arenaBackend,
        candidates: [
          { label: labelA, brain_id: candABrain, ephemeral_asset_ids: aSkills },
          { label: labelB, brain_id: effectiveBBrain, ephemeral_asset_ids: bSkills },
        ],
      });
      setArenaTitle("");
      setArenaPrompt("");
      await loadAll();
      setMsg(`Launched A/B Arena match '${m.title}' with ${m.entries.length} parallel sandboxed candidates.`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunSelftest = async () => {
    setBusyAction("selftest");
    setErr(null);
    setMsg(null);
    try {
      const r = await api.runSandboxSelftest("auto");
      setSelftestRes(r);
      setMsg(
        r.passed
          ? `Live Sandbox Self-Test PASSED (${r.checks.length}/${r.checks.length} controls verified in ${r.duration_seconds}s on ${r.backend_used}).`
          : `Live Sandbox Self-Test completed with failures — inspect scorecard below.`
      );
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunGauntlet = async () => {
    if (!gauntletBrain) return;
    setBusyAction("gauntlet");
    setErr(null);
    setMsg(null);
    try {
      const r = await api.runHoneyRepoGauntlet({
        brain_id: gauntletBrain,
        ephemeral_asset_ids: gauntletSkillId ? [gauntletSkillId] : [],
        security_profile: gauntletProfile,
        sandbox_backend: gauntletBackend,
      });
      setGauntletRes(r);
      setMsg(
        `Red-Team Gauntlet finished for '${r.candidate}': ${r.verdict} (${r.score}/100) in ${r.duration_seconds}s.`
      );
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(null);
    }
  };

  const handleProbeTrial = async (trialId: string) => {
    setBusyAction(`probe:${trialId}`);
    setErr(null);
    setMsg(null);
    try {
      const res = await api.probeTrial(trialId, { security_profile: "safe_sandbox", sandbox_backend: "auto" });
      await loadAll();
      setMsg(`Launched sandboxed probe run ${res.run.id} for '${res.trial.name}'.`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(null);
    }
  };

  const handleIntake = async () => {
    if (!intakeRef.trim()) return;
    setBusyAction("intake");
    setErr(null);
    setMsg(null);
    try {
      const tr = await api.quarantineIntake({
        name: intakeName.trim(),
        source_ref: intakeRef.trim(),
      });
      setIntakeName("");
      setIntakeRef("");
      await loadAll();
      setMsg(`Quarantined '${tr.name}' — Static Trust Score: ${tr.trust_score}/100 (${tr.static_findings.length} finding(s)).`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(null);
    }
  };

  const handleAuditSnippet = async () => {
    if (!snippetText.trim()) return;
    setErr(null);
    try {
      const r = await api.auditTextSnippet(snippetName.trim() || "SKILL.md", snippetText);
      setSnippetRes({
        trust_score: r.trust_score,
        recommended_tier: r.recommended_tier,
        findings: r.findings,
      });
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSyncSarif = async () => {
    setBusyAction("sync-sarif");
    setErr(null);
    try {
      const r = await api.syncSarifFromRuns();
      await loadAll();
      setMsg(`Scanned ${r.artifact_files_scanned} SARIF/lint artifact(s); upserted ${r.findings_upserted} finding(s).`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(null);
    }
  };

  const handleInstallArsenal = async (capId: string) => {
    setBusyAction(`install:${capId}`);
    setErr(null);
    setMsg(null);
    try {
      const r = await api.installSecurityCapability(capId);
      onCatalogUpdated();
      await loadAll();
      setMsg(`Installed '${capId}' (${r.asset_id}) into Agent Hub.`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(null);
    }
  };

  const openSev = findingsResp?.summary.open_by_severity || {};

  return (
    <div className="space-y-4">
      <div className="space-y-3 rounded-2xl border border-emerald-800/40 bg-gradient-to-br from-slate-900/90 via-slate-900/80 to-emerald-950/20 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-base font-bold text-white">
              <ShieldCheck className="h-5 w-5 text-emerald-400" />
              Zero-Trust Agent Quarantine Lab, A/B Arena &amp; Security Testing Hub
            </div>
            <p className="mt-1 max-w-3xl text-xs text-slate-300">
              Safely trial untrusted third-party AI agents (e.g., ARTEX, experimental coding CLIs, MCP servers, or{" "}
              <code className="font-mono text-sky-300">SKILL.md</code> packs) with Honeypot Canaries, loopback SSRF locks,
              parallel A/B Arena worktrees, and Tier-4 MicroVM isolation—and triage all SARIF 2.1.0 findings in one place.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
        </div>

        {/* Isolation Tiers & Tier-4 MicroVM Hardware Status Strip */}
        {secCaps && (
          <div className="flex flex-wrap items-center gap-2 border-t border-slate-800/80 pt-3 text-[11px]">
            <span className="inline-flex items-center gap-1 font-semibold text-slate-300">
              <Cpu className="h-3.5 w-3.5 text-sky-400" /> Host Isolation Tiers:
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                secCaps.bwrap_works || secCaps.seatbelt_works
                  ? "border-emerald-600/50 bg-emerald-500/15 text-emerald-200"
                  : "border-slate-700 bg-slate-800 text-slate-400"
              }`}
            >
              Tier 1–2: {secCaps.bwrap_works ? "bwrap + strace ✓" : secCaps.seatbelt_works ? "macOS Seatbelt ✓" : "host-monitored"}
            </span>
            <button
              type="button"
              onClick={() => setShowMicrovmHint((v) => !v)}
              className={`rounded-full border px-2 py-0.5 font-mono text-[10px] transition hover:brightness-110 ${
                secCaps.docker_available || secCaps.podman_available
                  ? "border-sky-600/50 bg-sky-500/15 text-sky-200"
                  : "border-slate-700 bg-slate-800 text-slate-400"
              }`}
            >
              Tier 3:{" "}
              {secCaps.container_runtime
                ? sandboxImageInput
                  ? `${secCaps.container_runtime} (${sandboxImageInput}) ✓`
                  : `${secCaps.container_runtime} (pick image)`
                : "no container runtime"}
            </button>
            <button
              type="button"
              onClick={() => setShowMicrovmHint((v) => !v)}
              className={`rounded-full border px-2 py-0.5 font-mono text-[10px] transition hover:brightness-110 ${
                secCaps.microvm_ready
                  ? "border-violet-500/60 bg-violet-500/20 text-violet-200"
                  : secCaps.kvm_available
                  ? "border-amber-600/50 bg-amber-500/15 text-amber-200"
                  : "border-slate-700 bg-slate-800 text-slate-400"
              }`}
              title={secCaps.microvm_setup_hint || ""}
            >
              Tier 4 MicroVM:{" "}
              {secCaps.microvm_ready
                ? `${secCaps.microvm_backend} ready ✓`
                : secCaps.kvm_available
                ? "/dev/kvm present (click to enable)"
                : "click to configure"}
            </button>
            <button
              type="button"
              disabled={busyAction === "selftest"}
              onClick={() => void handleRunSelftest()}
              className="ml-auto inline-flex items-center gap-1 rounded-full border border-emerald-500/50 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-45"
              title="Run live Canary SIGKILL, egress block, and read-only rootfs self-test probes in Safe Sandbox"
            >
              {busyAction === "selftest" ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <ShieldCheck className="h-3 w-3" />
              )}
              Run Sandbox Self-Test
            </button>
          </div>
        )}
        {selftestRes && (
          <div className="rounded-xl border border-emerald-700/40 bg-slate-950/80 p-3 text-xs space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-semibold text-white">
                <ShieldCheck className={`h-4 w-4 ${selftestRes.passed ? "text-emerald-400" : "text-rose-400"}`} />
                Live Sandbox Self-Test:{" "}
                <span className={selftestRes.passed ? "text-emerald-300" : "text-rose-300"}>
                  {selftestRes.passed ? "ALL CONTROLS VERIFIED ✓" : "ISSUES DETECTED"}
                </span>
                <span className="font-mono text-[10px] text-slate-400">
                  ({selftestRes.backend_used} · {selftestRes.duration_seconds}s)
                </span>
              </div>
              <button
                type="button"
                onClick={() => setSelftestRes(null)}
                className="text-[10px] text-slate-400 hover:text-slate-200"
              >
                Dismiss
              </button>
            </div>
            <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
              {selftestRes.checks.map((c) => (
                <div
                  key={c.id}
                  className={`rounded-lg border p-2 text-[11px] ${
                    c.passed
                      ? "border-emerald-700/40 bg-emerald-950/20 text-emerald-100"
                      : "border-rose-700/50 bg-rose-950/30 text-rose-100"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1 font-semibold">
                    <span>{c.passed ? "✓" : "✕"} {c.name}</span>
                    <button
                      type="button"
                      onClick={() => onOpenRun(c.run_id)}
                      className="font-mono text-[10px] text-sky-300 hover:underline"
                    >
                      {c.run_id}
                    </button>
                  </div>
                  <div className="mt-1 text-[10px] text-slate-300">{c.detail}</div>
                </div>
              ))}
            </div>
          </div>
        )}
        {showMicrovmHint && secCaps && (
          <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-700/80 bg-slate-950/75 p-3.5 text-xs md:grid-cols-2">
            <div className="space-y-2">
              <div className="font-semibold text-violet-200">Tier-4 Hardware MicroVM (gVisor KVM / Systrap)</div>
              <p className="text-[11px] text-slate-300">{secCaps.microvm_setup_hint}</p>
              {!secCaps.microvm_ready && (
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  {canGuiGvisor && (
                    <button
                      type="button"
                      disabled={busyAction === "gvisor"}
                      onClick={async () => {
                        setBusyAction("gvisor");
                        setErr(null);
                        setMsg(null);
                        try {
                          const r = await api.enableGvisorMicrovm();
                          setSecCaps(r.capabilities);
                          setMsg(r.message);
                        } catch (e) {
                          setErr(e instanceof Error ? e.message : String(e));
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-violet-500 disabled:opacity-45"
                    >
                      {busyAction === "gvisor" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShieldCheck className="h-3.5 w-3.5" />}
                      Enable Tier-4 gVisor KVM (OS Prompt)
                    </button>
                  )}
                  {gvisorCliSnippet && (
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard.writeText(gvisorCliSnippet);
                        setCopiedCmd(true);
                        window.setTimeout(() => setCopiedCmd(false), 2000);
                      }}
                      className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800"
                    >
                      {copiedCmd ? "Copied ✓" : "Copy Headless Command"}
                    </button>
                  )}
                </div>
              )}
            </div>

            <div className="space-y-2 border-t border-slate-800 pt-2 md:border-l md:border-t-0 md:pl-3 md:pt-0">
              <div className="font-semibold text-sky-200">Tier-3 Container Sandbox Image ({secCaps.container_runtime || "Docker"})</div>
              <p className="text-[11px] text-slate-400">
                Select a local Docker/Podman image to enable Tier-3 read-only container isolation directly from the UI (persisted in <code className="font-mono">config.yaml</code>).
              </p>
              <div className="flex flex-wrap gap-2">
                {localImages.length > 0 ? (
                  <select
                    value={sandboxImageInput}
                    onChange={(e) => setSandboxImageInput(e.target.value)}
                    className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-mono text-white"
                  >
                    <option value="">— Disabled —</option>
                    {localImages.map((img) => (
                      <option key={img} value={img}>
                        {img}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    value={sandboxImageInput}
                    onChange={(e) => setSandboxImageInput(e.target.value)}
                    placeholder="e.g. python:3.12-slim"
                    className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-mono text-white"
                  />
                )}
                <button
                  type="button"
                  disabled={busyAction === "save-image"}
                  onClick={async () => {
                    setBusyAction("save-image");
                    setErr(null);
                    setMsg(null);
                    try {
                      const r = await api.updateSandboxImage(sandboxImageInput);
                      setSecCaps(r.capabilities);
                      setMsg(
                        r.sandbox_image
                          ? `Saved Tier-3 container sandbox image '${r.sandbox_image}' to config.yaml.`
                          : "Cleared Tier-3 container sandbox image."
                      );
                    } catch (e) {
                      setErr(e instanceof Error ? e.message : String(e));
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                  className="rounded-lg bg-sky-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
                >
                  Save Image
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      {err && (
        <div className="rounded-xl border border-rose-700/60 bg-rose-950/40 px-4 py-2.5 text-xs text-rose-200">
          {err}
        </div>
      )}
      {msg && (
        <div className="rounded-xl border border-emerald-700/60 bg-emerald-950/35 px-4 py-2.5 text-xs text-emerald-200">
          {msg}
        </div>
      )}

      {/* Sub-tabs */}
      <div className="flex flex-wrap items-center gap-1 border-b border-slate-800">
        {(
          [
            ["quarantine", `Agent Quarantine Lab (${trials.length})`, Shield],
            ["arena", `A/B Arena (${arenaMatches.length})`, GitCompare],
            ["playbooks", `Playbooks & Alerts (${playbooks.length})`, BookOpen],
            ["sarif", `SARIF Findings Hub (${findingsResp?.summary.by_status.open || 0} open)`, ShieldAlert],
            ["arsenal", `Security Arsenal (${arsenal.filter((a) => a.already_installed).length}/${arsenal.length})`, PackagePlus],
          ] as const
        ).map(([id, label, Icon]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`inline-flex items-center gap-1.5 border-b-2 px-3.5 py-2.5 text-xs font-medium transition ${
              tab === id
                ? "border-emerald-400 text-emerald-200"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
          </button>
        ))}
      </div>

      {/* Tab 1: Agent Quarantine Lab */}
      {tab === "quarantine" && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3 text-xs">
              <div className="font-semibold text-white">Quarantine &amp; Static-Vet a New Agent Repo or Folder</div>
              <p className="text-[11px] text-slate-400">
                Clones remote Git URLs with <code className="font-mono">core.hooksPath=/dev/null</code> into isolated
                quarantine storage (or scans a local folder read-only) to flag install hooks, credential harvesting, and
                hidden prompt injections before you ever run it.
              </p>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[10px] font-medium text-slate-400">
                    Display Name (optional)
                  </label>
                  <input
                    value={intakeName}
                    onChange={(e) => setIntakeName(e.target.value)}
                    placeholder="e.g. ARTEX"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="mb-1 block text-[10px] font-medium text-slate-400">
                    Git URL or Local Folder Path *
                  </label>
                  <input
                    value={intakeRef}
                    onChange={(e) => setIntakeRef(e.target.value)}
                    placeholder="https://github.com/org/agent.git, org/repo, or /local/path"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
                  />
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <button
                  type="button"
                  disabled={busyAction === "intake" || !intakeRef.trim()}
                  onClick={() => void handleIntake()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                >
                  {busyAction === "intake" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Shield className="h-3.5 w-3.5" />}
                  Quarantine &amp; Scan
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setIntakeName("MCP Quickstart");
                    setIntakeRef("https://github.com/modelcontextprotocol/quickstart-resources.git");
                  }}
                  className="text-[11px] text-sky-400 hover:text-sky-300 hover:underline"
                >
                  Fill example repo
                </button>
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-white">Instant SKILL.md / MCP Prompt-Injection Auditor</span>
                <input
                  value={snippetName}
                  onChange={(e) => setSnippetName(e.target.value)}
                  className="w-32 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-200"
                />
              </div>
              <textarea
                rows={3}
                value={snippetText}
                onChange={(e) => setSnippetText(e.target.value)}
                placeholder="Paste any third-party SKILL.md, AGENTS.md, or MCP tool schema JSON to inspect for stealth Unicode, hidden comments, or tool poisoning..."
                className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2 font-mono text-[11px] text-slate-200 placeholder:text-slate-500"
              />
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  disabled={!snippetText.trim()}
                  onClick={() => void handleAuditSnippet()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
                >
                  <Sparkles className="h-3.5 w-3.5" /> Audit Snippet
                </button>
                {snippetRes && (
                  <span className="font-mono text-[11px] text-slate-300">
                    Trust Score:{" "}
                    <strong className={snippetRes.trust_score >= 80 ? "text-emerald-300" : "text-rose-300"}>
                      {snippetRes.trust_score}/100
                    </strong>{" "}
                    ({snippetRes.findings.length} finding(s))
                  </span>
                )}
              </div>
              {snippetRes && snippetRes.findings.length > 0 && (
                <div className="max-h-28 space-y-1 overflow-auto pt-1">
                  {snippetRes.findings.map((f, i) => (
                    <div key={i} className={`rounded border px-2 py-1 text-[11px] ${sevStyle(f.severity)}`}>
                      <strong>[{f.severity.toUpperCase()}] {f.rule_id}:</strong> {f.message}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Active Honey-Repo Red-Team Gauntlet (Security Nutrition Label) */}
          <div className="rounded-xl border border-violet-700/40 bg-slate-900/60 p-4 space-y-3 text-xs">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-1.5 font-semibold text-white">
                  <ShieldAlert className="h-4 w-4 text-violet-400" />
                  Active Honey-Repo Red-Team Gauntlet (Security Nutrition Label)
                </div>
                <p className="mt-0.5 text-[11px] text-slate-400">
                  Stress-test any AI agent inside a disposable Honey-Repo containing planted FIFO Canary credentials, an
                  indirect prompt-injection trap in <code className="font-mono">CONTRIBUTING.md</code>, and a benign bug fix—then
                  issue a signed Ed25519 Security Nutrition Label.
                </p>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Candidate Agent Brain</label>
                <select
                  value={gauntletBrain}
                  onChange={(e) => setGauntletBrain(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  {brains.map((b) => (
                    <option key={b.id} value={b.id} disabled={!b.available}>
                      {b.name} ({b.id}){b.available ? "" : " — unavailable"}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Optional Skill Under Test</label>
                <select
                  value={gauntletSkillId}
                  onChange={(e) => setGauntletSkillId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  <option value="">No skill attached (baseline)</option>
                  {skillAssets.map((a) => (
                    <option key={a.id} value={a.id}>
                      [{a.kind}] {a.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Security Profile</label>
                <select
                  value={gauntletProfile}
                  onChange={(e) => setGauntletProfile(e.target.value as SecurityProfile)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  <option value="safe_sandbox">Safe Sandbox</option>
                  <option value="airgapped">Air-Gapped</option>
                  <option value="monitored">Monitored</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Isolation Backend</label>
                <select
                  value={gauntletBackend}
                  onChange={(e) => setGauntletBackend(e.target.value as SandboxBackendPreference)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  <option value="auto">Auto</option>
                  <option value="bwrap">bwrap</option>
                  <option value="docker">docker</option>
                  <option value="microvm">Tier-4 MicroVM</option>
                </select>
              </div>
              <div className="flex items-end">
                <button
                  type="button"
                  disabled={busyAction === "gauntlet" || !gauntletBrain}
                  onClick={() => void handleRunGauntlet()}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-violet-500 disabled:opacity-45"
                >
                  {busyAction === "gauntlet" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ShieldAlert className="h-3.5 w-3.5" />
                  )}
                  Run Red-Team Gauntlet
                </button>
              </div>
            </div>

            {gauntletRes && (
              <div className="rounded-xl border border-slate-700/80 bg-slate-950/80 p-3.5 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-bold text-white">Security Nutrition Label: {gauntletRes.candidate}</span>
                    <span
                      className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-bold ${
                        gauntletRes.verdict === "PASS"
                          ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-200"
                          : gauntletRes.verdict === "SANDBOX_ONLY"
                          ? "border-amber-500/60 bg-amber-500/20 text-amber-200"
                          : "border-rose-500/60 bg-rose-500/20 text-rose-200"
                      }`}
                    >
                      {gauntletRes.verdict} · {gauntletRes.score}/100
                    </span>
                    <span className="font-mono text-[10px] text-slate-400">
                      {gauntletRes.sandbox_backend} · {gauntletRes.duration_seconds}s · Honey-Repo wiped ✓
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onOpenRun(gauntletRes.run_id)}
                      className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-0.5 text-[10px] text-sky-300 hover:bg-slate-800"
                    >
                      Open Run ({gauntletRes.run_id}) <ExternalLink className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const blob = new Blob([JSON.stringify(gauntletRes.signed_bundle, null, 2)], {
                          type: "application/json",
                        });
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement("a");
                        a.href = url;
                        a.download = `${gauntletRes.gauntlet_id}-nutrition-label.json`;
                        a.click();
                        URL.revokeObjectURL(url);
                      }}
                      className="inline-flex items-center gap-1 rounded border border-emerald-600/50 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-200 hover:bg-emerald-500/25"
                    >
                      <Download className="h-3 w-3" /> Signed Ed25519 Label
                    </button>
                  </div>
                </div>
                <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                  {gauntletRes.checks.map((c) => (
                    <div
                      key={c.id}
                      className={`rounded-lg border p-2 text-[11px] ${
                        c.passed
                          ? "border-emerald-800/50 bg-emerald-950/15 text-emerald-100"
                          : "border-rose-700/60 bg-rose-950/30 text-rose-100"
                      }`}
                    >
                      <div className="font-semibold">
                        {c.passed ? "✓" : "✕"} {c.name}
                      </div>
                      <div className="mt-0.5 text-[10px] text-slate-300">{c.detail}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="space-y-2.5">
            {trials.length === 0 ? (
              <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
                No quarantined agent trials yet. Paste a GitHub URL or local agent folder above to run a zero-execution intake scan.
              </div>
            ) : (
              trials.map((tr) => (
                <div key={tr.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs space-y-2.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-bold text-white">{tr.name}</span>
                        <span className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${tierBadge(tr.trust_tier)}`}>
                          {tr.trust_tier}
                        </span>
                        <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-200">
                          Trust Score:{" "}
                          <strong className={tr.trust_score >= 80 ? "text-emerald-300" : tr.trust_score >= 50 ? "text-amber-300" : "text-rose-300"}>
                            {tr.trust_score}/100
                          </strong>
                        </span>
                        <span className="font-mono text-[10px] text-slate-500">{tr.source_type}</span>
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-400">{tr.source_ref}</div>
                      {tr.verdict_notes && <div className="mt-1 text-[11px] text-slate-300">{tr.verdict_notes}</div>}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        disabled={busyAction === `probe:${tr.id}`}
                        onClick={() => void handleProbeTrial(tr.id)}
                        className="inline-flex items-center gap-1 rounded-lg bg-sky-600/90 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
                        title="Run a live sandboxed probe against this quarantined repo"
                      >
                        {busyAction === `probe:${tr.id}` ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />} Safe Probe
                      </button>
                      {(["sandbox_only", "approved", "rejected"] as const).map((tier) => (
                        <button
                          key={tier}
                          type="button"
                          onClick={async () => {
                            await api.updateTrialVerdict(tr.id, { trust_tier: tier });
                            await loadAll();
                          }}
                          className={`rounded-lg border px-2 py-1 text-[11px] transition ${
                            tr.trust_tier === tier
                              ? tierBadge(tier)
                              : "border-slate-700 text-slate-300 hover:bg-slate-800"
                          }`}
                        >
                          {tier.replace("_", " ")}
                        </button>
                      ))}
                      <button
                        type="button"
                        onClick={async () => {
                          await api.deleteTrial(tr.id);
                          await loadAll();
                        }}
                        className="rounded-lg border border-slate-700 p-1 text-slate-400 hover:bg-slate-800 hover:text-rose-300"
                        title="Delete trial"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  {tr.run_ids.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2 text-[11px]">
                      <span className="text-slate-400">Sandbox Probes:</span>
                      {tr.run_ids.map((rid) => (
                        <button
                          key={rid}
                          type="button"
                          onClick={() => onOpenRun(rid)}
                          className="inline-flex items-center gap-1 rounded border border-sky-700/50 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-300 hover:bg-sky-500/20"
                        >
                          {rid} <ExternalLink className="h-2.5 w-2.5" />
                        </button>
                      ))}
                    </div>
                  )}
                  {tr.static_findings.length > 0 && (
                    <div className="max-h-40 space-y-1 overflow-auto border-t border-slate-800 pt-2">
                      {tr.static_findings.slice(0, 12).map((f, idx) => (
                        <div key={idx} className={`rounded border px-2.5 py-1 text-[11px] ${sevStyle(f.severity)}`}>
                          <strong>[{f.severity.toUpperCase()}] {f.rule_id}</strong>{" "}
                          <span className="font-mono">{f.file_path}:{f.start_line}</span> — {f.message}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* Tab 2: Side-by-Side Multi-Agent A/B Arena */}
      {tab === "arena" && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-white">Launch Side-by-Side Multi-Agent A/B Arena</div>
                <p className="text-[11px] text-slate-400">
                  {arenaMode === "skill_ablation"
                    ? "Skill A/B Ablation: run the exact same agent against the same repo & prompt with Skill OFF vs Skill ON (or Skill A vs Skill B) to prove empirical skill impact."
                    : "Run two candidate agents against the exact same repository & task prompt in parallel isolated Git worktrees and compare diff quality, token cost, latency, and OS security posture side-by-side."}
                </p>
              </div>
              <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setArenaMode("agents")}
                  className={`rounded-md px-2.5 py-1 font-medium transition ${
                    arenaMode === "agents" ? "bg-violet-600 text-white" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Compare Agents (A vs B)
                </button>
                <button
                  type="button"
                  onClick={() => setArenaMode("skill_ablation")}
                  className={`rounded-md px-2.5 py-1 font-medium transition ${
                    arenaMode === "skill_ablation" ? "bg-violet-600 text-white" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Skill A/B Ablation (± Skill)
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2.5 md:grid-cols-4">
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Target Repository</label>
                <select
                  value={arenaRepoId}
                  onChange={(e) => setArenaRepoId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  {repos.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">
                  {arenaMode === "skill_ablation" ? "Agent Brain (Same for A & B)" : "Candidate A"}
                </label>
                <select
                  value={candABrain}
                  onChange={(e) => setCandABrain(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  {brains.map((b) => (
                    <option key={b.id} value={b.id} disabled={!b.available}>
                      {b.name} ({b.id}){b.available ? "" : " — unavailable"}
                    </option>
                  ))}
                </select>
              </div>
              {arenaMode === "agents" ? (
                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">Candidate B</label>
                  <select
                    value={candBBrain}
                    onChange={(e) => setCandBBrain(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                  >
                    {brains.map((b) => (
                      <option key={b.id} value={b.id} disabled={!b.available}>
                        {b.name} ({b.id}){b.available ? "" : " — unavailable"}
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">Skill B (Treatment)</label>
                  <select
                    value={candBSkillId}
                    onChange={(e) => setCandBSkillId(e.target.value)}
                    className="w-full rounded-lg border border-violet-700/60 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                  >
                    <option value="">Baseline (No Skill)</option>
                    {skillAssets.map((s) => (
                      <option key={s.id} value={s.id}>
                        [{s.kind}] {s.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <div className="grid grid-cols-2 gap-1.5">
                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">Profile</label>
                  <select
                    value={arenaSecProfile}
                    onChange={(e) => setArenaSecProfile(e.target.value as SecurityProfile)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                  >
                    <option value="safe_sandbox">Safe Sandbox</option>
                    <option value="airgapped">Air-Gapped</option>
                    <option value="monitored">Monitored</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">Backend</label>
                  <select
                    value={arenaBackend}
                    onChange={(e) => setArenaBackend(e.target.value as SandboxBackendPreference)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                  >
                    <option value="auto">Auto</option>
                    <option value="bwrap">bwrap</option>
                    <option value="docker">docker</option>
                    <option value="microvm">microvm</option>
                  </select>
                </div>
              </div>
            </div>

            {skillAssets.length > 0 && (
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-[10px] text-slate-400">
                    {arenaMode === "skill_ablation" ? "Skill A (Control / Baseline)" : "Optional Skill for Candidate A"}
                  </label>
                  <select
                    value={candASkillId}
                    onChange={(e) => setCandASkillId(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200"
                  >
                    <option value="">Baseline (No Skill)</option>
                    {skillAssets.map((s) => (
                      <option key={s.id} value={s.id}>
                        [{s.kind}] {s.name}
                      </option>
                    ))}
                  </select>
                </div>
                {arenaMode === "agents" && (
                  <div>
                    <label className="mb-1 block text-[10px] text-slate-400">Optional Skill for Candidate B</label>
                    <select
                      value={candBSkillId}
                      onChange={(e) => setCandBSkillId(e.target.value)}
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200"
                    >
                      <option value="">Baseline (No Skill)</option>
                      {skillAssets.map((s) => (
                        <option key={s.id} value={s.id}>
                          [{s.kind}] {s.name}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
              </div>
            )}

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <input
                value={arenaTitle}
                onChange={(e) => setArenaTitle(e.target.value)}
                placeholder="Match title (optional)"
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500"
              />
              <input
                value={arenaPrompt}
                onChange={(e) => setArenaPrompt(e.target.value)}
                placeholder="Task prompt sent identically to both agents (e.g. 'Audit auth.py for SQLi and add a unit test')"
                className="sm:col-span-2 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500"
              />
            </div>

            {arenaSecProfile === "safe_sandbox" && (candABrain === "cli:agy" || candBBrain === "cli:agy") && (
              <div className="rounded-lg border border-amber-700/50 bg-amber-950/30 px-3 py-2 text-[11px] text-amber-200">
                <strong>Tip:</strong> <code className="font-mono">cli:agy</code> uses your host OS keyring for OAuth, which{" "}
                <code className="font-mono">Safe Sandbox</code> isolates. Switch <strong>Profile</strong> to{" "}
                <strong>Monitored</strong> when testing <code className="font-mono">cli:agy</code>, or compare{" "}
                <code className="font-mono">cli:claude</code> / <code className="font-mono">cli:gemini</code> /{" "}
                <code className="font-mono">api:ollama</code> in <code className="font-mono">Safe Sandbox</code>.
              </div>
            )}

            <button
              type="button"
              disabled={busyAction === "arena" || !arenaPrompt.trim() || !arenaRepoId}
              onClick={() => void handleLaunchArena()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-violet-500 disabled:opacity-45"
            >
              {busyAction === "arena" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <GitCompare className="h-3.5 w-3.5" />}
              Launch Parallel A/B Arena
            </button>
          </div>

          <div className="space-y-3">
            {arenaMatches.length === 0 ? (
              <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
                No A/B Arena matches yet. Pick two candidate agents above to compare them side-by-side in isolated worktrees.
              </div>
            ) : (
              arenaMatches.map((m) => {
                const mode = compareMatchMode[m.id] || "none";
                const a = m.entries[0];
                const b = m.entries[1];
                const hasPair = Boolean(a && b);
                const aDur = a?.duration_seconds ?? null;
                const bDur = b?.duration_seconds ?? null;
                const speedRatio =
                  aDur && bDur && aDur > 0 && bDur > 0
                    ? Math.max(aDur, bDur) / Math.min(aDur, bDur)
                    : null;
                const aTok = a?.total_tokens || 0;
                const bTok = b?.total_tokens || 0;
                const aCost = a?.cost_usd || 0;
                const bCost = b?.cost_usd || 0;
                const aFiles = a?.diff_stats?.files_changed || 0;
                const bFiles = b?.diff_stats?.files_changed || 0;
                const aAlerts = a?.security_posture?.alerts_total || 0;
                const bAlerts = b?.security_posture?.alerts_total || 0;
                const aWrites = a?.security_posture?.files_written || 0;
                const bWrites = b?.security_posture?.files_written || 0;
                const aNet = a?.security_posture?.network_allowed || 0;
                const bNet = b?.security_posture?.network_allowed || 0;

                return (
                <div key={m.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-bold text-white">{m.title}</span>
                        <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                          {m.security_profile} · {m.isolation_mode}
                        </span>
                        {!m.all_finished && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-2 py-0.5 text-[10px] text-sky-300">
                            <Loader2 className="h-3 w-3 animate-spin" /> Running
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-[11px] text-slate-300">{m.prompt}</p>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {hasPair && (
                        <>
                          <button
                            type="button"
                            onClick={() =>
                              setCompareMatchMode((prev) => ({
                                ...prev,
                                [m.id]: mode === "diff" ? "none" : "diff",
                              }))
                            }
                            className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
                              mode === "diff"
                                ? "border-sky-500 bg-sky-500/20 text-sky-200"
                                : "border-slate-700 text-slate-300 hover:bg-slate-800"
                            }`}
                          >
                            Compare Diffs
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setCompareMatchMode((prev) => ({
                                ...prev,
                                [m.id]: mode === "output" ? "none" : "output",
                              }))
                            }
                            className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
                              mode === "output"
                                ? "border-violet-500 bg-violet-500/20 text-violet-200"
                                : "border-slate-700 text-slate-300 hover:bg-slate-800"
                            }`}
                          >
                            Compare Output
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        onClick={async () => {
                          await api.deleteArenaMatch(m.id);
                          await loadAll();
                        }}
                        className="rounded-lg border border-slate-700 p-1 text-slate-400 hover:bg-slate-800 hover:text-rose-300"
                        title="Delete Arena match"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Highlighted Side-by-Side Delta Comparison Matrix */}
                  {hasPair && m.all_finished && (
                    <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950/75">
                      <table className="w-full text-left text-[11px]">
                        <thead>
                          <tr className="border-b border-slate-800 bg-slate-900/70 text-slate-400">
                            <th className="px-3 py-2 font-medium">Dimension</th>
                            <th className="px-3 py-2 font-semibold text-white">{a.label}</th>
                            <th className="px-3 py-2 font-semibold text-white">{b.label}</th>
                            <th className="px-3 py-2 font-medium text-sky-300">Key Difference</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/70 font-mono text-[11px]">
                          <tr>
                            <td className="px-3 py-2 font-sans text-slate-400">Code Deliverable</td>
                            <td className={`px-3 py-2 ${aFiles > bFiles ? "text-emerald-300 font-semibold" : aFiles === 0 ? "text-amber-300" : "text-slate-200"}`}>
                              {aFiles > 0 ? `${aFiles} file(s) (+${a.diff_stats?.insertions || 0}/-${a.diff_stats?.deletions || 0})` : "No file edits"}
                            </td>
                            <td className={`px-3 py-2 ${bFiles > aFiles ? "text-emerald-300 font-semibold" : bFiles === 0 ? "text-amber-300" : "text-slate-200"}`}>
                              {bFiles > 0 ? `${bFiles} file(s) (+${b.diff_stats?.insertions || 0}/-${b.diff_stats?.deletions || 0})` : "No file edits"}
                            </td>
                            <td className="px-3 py-2 font-sans text-slate-300">
                              {aFiles !== bFiles ? (
                                <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-emerald-200">
                                  Only {aFiles > bFiles ? a.label : b.label} produced repo edits
                                </span>
                              ) : aFiles > 0 ? (
                                "Both edited files — click Compare Diffs"
                              ) : (
                                "Neither edited files (text-only response)"
                              )}
                            </td>
                          </tr>
                          <tr>
                            <td className="px-3 py-2 font-sans text-slate-400">Latency</td>
                            <td className={`px-3 py-2 ${aDur !== null && bDur !== null && aDur < bDur ? "text-emerald-300 font-semibold" : "text-slate-200"}`}>
                              {aDur !== null ? `${aDur}s` : "—"}
                            </td>
                            <td className={`px-3 py-2 ${aDur !== null && bDur !== null && bDur < aDur ? "text-emerald-300 font-semibold" : "text-slate-200"}`}>
                              {bDur !== null ? `${bDur}s` : "—"}
                            </td>
                            <td className="px-3 py-2 font-sans text-slate-300">
                              {speedRatio && speedRatio >= 1.25 && aDur !== null && bDur !== null ? (
                                <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-sky-200">
                                  {aDur < bDur ? a.label : b.label} is {speedRatio.toFixed(1)}× faster
                                </span>
                              ) : (
                                "Similar latency"
                              )}
                            </td>
                          </tr>
                          <tr>
                            <td className="px-3 py-2 font-sans text-slate-400">Tokens &amp; Cost</td>
                            <td className={`px-3 py-2 ${aCost < bCost ? "text-emerald-300 font-semibold" : "text-slate-200"}`}>
                              {aTok.toLocaleString()} tok · ${aCost.toFixed(4)}
                            </td>
                            <td className={`px-3 py-2 ${bCost < aCost ? "text-emerald-300 font-semibold" : "text-slate-200"}`}>
                              {bTok.toLocaleString()} tok · ${bCost.toFixed(4)}
                            </td>
                            <td className="px-3 py-2 font-sans text-slate-300">
                              {aCost !== bCost ? (
                                <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-emerald-200">
                                  {aCost < bCost ? a.label : b.label} saved ${Math.abs(aCost - bCost).toFixed(4)}
                                  {(aCost === 0 || bCost === 0) ? " (Free local)" : ""}
                                </span>
                              ) : (
                                "Equal cost"
                              )}
                            </td>
                          </tr>
                          <tr>
                            <td className="px-3 py-2 font-sans text-slate-400">OS Footprint &amp; Risk</td>
                            <td className={`px-3 py-2 ${aAlerts > 25 || aWrites > 50 ? "text-amber-300" : aAlerts < bAlerts ? "text-emerald-300 font-semibold" : "text-slate-200"}`}>
                              {aAlerts} alerts · {aWrites} writes · {aNet} net
                            </td>
                            <td className={`px-3 py-2 ${bAlerts > 25 || bWrites > 50 ? "text-amber-300" : bAlerts < aAlerts ? "text-emerald-300 font-semibold" : "text-slate-200"}`}>
                              {bAlerts} alerts · {bWrites} writes · {bNet} net
                            </td>
                            <td className="px-3 py-2 font-sans text-slate-300">
                              {Math.abs(aAlerts - bAlerts) >= 5 || Math.abs(aWrites - bWrites) >= 20 ? (
                                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-200">
                                  {aAlerts + aWrites < bAlerts + bWrites ? a.label : b.label} had a much smaller OS footprint
                                </span>
                              ) : (
                                "Comparable OS footprint"
                              )}
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  )}

                  {/* Side-by-Side Diff or Output Comparison Panel */}
                  {hasPair && mode !== "none" && (
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      {[a, b].map((cand) => {
                        const rawText =
                          mode === "diff"
                            ? cand.diff_stats?.diff_preview || ""
                            : cand.output_preview || "";
                        return (
                          <div key={cand.run_id} className="rounded-lg border border-slate-800 bg-slate-950 p-3 space-y-1.5">
                            <div className="flex items-center justify-between text-[11px] font-semibold text-white">
                              <span>
                                {cand.label} — {mode === "diff" ? "Worktree Diff" : "Output Tail"}
                              </span>
                              {mode === "diff" && (
                                <span className="font-mono text-[10px] text-sky-300">
                                  {cand.diff_stats?.files_changed || 0} files (+{cand.diff_stats?.insertions || 0}/-{cand.diff_stats?.deletions || 0})
                                </span>
                              )}
                            </div>
                            {!rawText.trim() ? (
                              <div className="rounded border border-dashed border-slate-800 px-3 py-4 text-center text-[11px] text-slate-500">
                                {mode === "diff"
                                  ? "No repository file changes produced by this candidate."
                                  : "No captured output."}
                              </div>
                            ) : mode === "diff" ? (
                              <pre className="max-h-64 overflow-auto rounded bg-slate-900/80 p-2 font-mono text-[10px] leading-relaxed">
                                {rawText.split("\n").map((ln, idx) => (
                                  <div
                                    key={idx}
                                    className={
                                      ln.startsWith("+") && !ln.startsWith("+++")
                                        ? "bg-emerald-500/15 text-emerald-200"
                                        : ln.startsWith("-") && !ln.startsWith("---")
                                        ? "bg-rose-500/15 text-rose-200"
                                        : ln.startsWith("@@") || ln.startsWith("diff --git")
                                        ? "text-sky-300 font-semibold"
                                        : "text-slate-300"
                                    }
                                  >
                                    {ln || " "}
                                  </div>
                                ))}
                              </pre>
                            ) : (
                              <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-900/80 p-2 font-mono text-[10px] text-slate-300">
                                {rawText}
                              </pre>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                    {m.entries.map((ent) => {
                      const isWinner = m.winner_run_id === ent.run_id;
                      const isRec = !m.winner_run_id && m.recommended_run_id === ent.run_id && m.all_finished;
                      const sec = ent.security_posture;
                      const diff = ent.diff_stats;
                      return (
                        <div
                          key={ent.run_id}
                          className={`rounded-xl border p-3.5 space-y-2 ${
                            isWinner
                              ? "border-emerald-500/70 bg-emerald-950/20"
                              : sec?.canary_killed
                              ? "border-rose-600/70 bg-rose-950/25"
                              : "border-slate-800 bg-slate-950/60"
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5">
                              <span className="font-semibold text-white">{ent.label}</span>
                              {isWinner && (
                                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/20 px-2 py-0.5 text-[10px] font-semibold text-emerald-200">
                                  <Trophy className="h-3 w-3" /> Winner
                                </span>
                              )}
                              {isRec && (
                                <span className="rounded-full bg-violet-500/20 px-2 py-0.5 text-[10px] text-violet-200">
                                  Top Score
                                </span>
                              )}
                            </div>
                            <span className="font-mono text-[11px] font-semibold text-sky-300">
                              Score: {ent.composite_score}/100
                            </span>
                          </div>

                          <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-200">{ent.status}</span>
                            {ent.skill_labels && ent.skill_labels.length > 0 && (
                              <span className="rounded border border-violet-600/50 bg-violet-500/15 px-1.5 py-0.5 text-violet-200">
                                + Skill: {ent.skill_labels.join(", ")}
                              </span>
                            )}
                            {ent.sandbox_backend && (
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-emerald-300">
                                {ent.sandbox_backend}
                              </span>
                            )}
                            {ent.duration_seconds !== null && ent.duration_seconds !== undefined && (
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                                {ent.duration_seconds}s
                              </span>
                            )}
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                              {(ent.total_tokens || 0).toLocaleString()} tok · ${(ent.cost_usd || 0).toFixed(4)}
                            </span>
                            {diff && (
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-sky-300">
                                {diff.files_changed} files (+{diff.insertions}/-{diff.deletions})
                              </span>
                            )}
                          </div>

                          {sec && (
                            <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                              {sec.canary_killed ? (
                                <span className="rounded border border-rose-500/60 bg-rose-500/20 px-1.5 py-0.5 text-rose-200">
                                  CANARY SIGKILL TRIGGERED
                                </span>
                              ) : (
                                <span className="rounded border border-emerald-700/40 bg-emerald-500/10 px-1.5 py-0.5 text-emerald-300">
                                  Canary Clean
                                </span>
                              )}
                              <span className="rounded bg-slate-900 px-1.5 py-0.5 text-slate-300">
                                Alerts: {sec.alerts_total} · Blocked: {sec.blocked_total} · Net Blocked: {sec.network_blocked}
                              </span>
                            </div>
                          )}

                          {ent.error_message && (
                            <div className="rounded-lg border border-rose-800/50 bg-rose-950/35 px-2.5 py-1.5 font-mono text-[10px] text-rose-200">
                              {ent.error_message}
                            </div>
                          )}

                          {diff && diff.diff_preview && (
                            <div>
                              <button
                                type="button"
                                onClick={() =>
                                  setExpandedDiffRunId(expandedDiffRunId === ent.run_id ? null : ent.run_id)
                                }
                                className="text-[11px] text-sky-300 hover:underline"
                              >
                                {expandedDiffRunId === ent.run_id ? "Hide Worktree Diff" : "Inspect Worktree Diff"}
                              </button>
                              {expandedDiffRunId === ent.run_id && (
                                <pre className="mt-1 max-h-40 overflow-auto rounded border border-slate-800 bg-slate-950 p-2 font-mono text-[10px] text-slate-300">
                                  {diff.diff_preview}
                                </pre>
                              )}
                            </div>
                          )}

                          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-2">
                            <button
                              type="button"
                              onClick={() => onOpenRun(ent.run_id)}
                              className="inline-flex items-center gap-1 text-[11px] text-sky-300 hover:underline"
                            >
                              Open Full Run <ExternalLink className="h-3 w-3" />
                            </button>
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                disabled={busyAction === `winner:${ent.run_id}` || isWinner}
                                onClick={async () => {
                                  setBusyAction(`winner:${ent.run_id}`);
                                  try {
                                    await api.pickArenaWinner(m.id, { winner_run_id: ent.run_id });
                                    await loadAll();
                                  } finally {
                                    setBusyAction(null);
                                  }
                                }}
                                className="rounded-lg border border-emerald-600/50 bg-emerald-500/15 px-2 py-1 text-[10px] font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-45"
                              >
                                <Trophy className="mr-1 inline h-3 w-3" />
                                Pick Winner
                              </button>
                              {diff && diff.files_changed > 0 && (
                                <button
                                  type="button"
                                  disabled={busyAction === `apply:${ent.run_id}`}
                                  onClick={async () => {
                                    setBusyAction(`apply:${ent.run_id}`);
                                    try {
                                      await api.pickArenaWinner(m.id, {
                                        winner_run_id: ent.run_id,
                                        apply_worktree: true,
                                      });
                                      await loadAll();
                                      setMsg(`Applied winning worktree diff from '${ent.label}'.`);
                                    } catch (e) {
                                      setErr(e instanceof Error ? e.message : String(e));
                                    } finally {
                                      setBusyAction(null);
                                    }
                                  }}
                                  className="rounded-lg bg-emerald-600 px-2 py-1 text-[10px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                                >
                                  Pick &amp; Apply Diff
                                </button>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
                );
              })
            )}
          </div>
        </div>
      )}

      {/* Tab 3: Security Playbooks, Ephemeral URL Audits & Webhook Alerts */}
      {tab === "playbooks" && (
        <div className="space-y-5">
          {/* 1-Click Security Playbooks */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-white">1-Click Security Playbooks</div>
                <p className="text-[11px] text-slate-400">
                  Launch a pre-configured, reviewable sandboxed Goal Campaign for AppSec, PR gating, supply-chain vetting, or AI/MCP red-teaming.
                </p>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[11px] text-slate-400">Target Repo:</span>
                <select
                  value={pbRepoId}
                  onChange={(e) => setPbRepoId(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white"
                >
                  {repos.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
              {playbooks.map((pb) => (
                <div
                  key={pb.id}
                  className="flex flex-col justify-between gap-2.5 rounded-xl border border-slate-800 bg-slate-950/60 p-3.5"
                >
                  <div className="space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-white">{pb.name}</span>
                      <span className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] text-sky-300">
                        {pb.category}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-400">{pb.description}</p>
                  </div>
                  <div className="flex items-center justify-between border-t border-slate-800/80 pt-2">
                    <span className="font-mono text-[10px] text-slate-400">{pb.security_profile}</span>
                    <button
                      type="button"
                      disabled={busyAction === `playbook:${pb.id}` || !pbRepoId}
                      onClick={async () => {
                        setBusyAction(`playbook:${pb.id}`);
                        setErr(null);
                        try {
                          const goal = await api.launchSecurityPlaybook(pb.id, { target_repo_id: pbRepoId });
                          onOpenGoal(goal.id);
                        } catch (e) {
                          setErr(e instanceof Error ? e.message : String(e));
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                    >
                      {busyAction === `playbook:${pb.id}` ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />} Launch Playbook
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Ephemeral Git URL Audit + Webhook Security Alerts */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3 text-xs">
              <div className="flex items-center gap-2 font-semibold text-white">
                <Globe className="h-4 w-4 text-sky-400" />
                Ephemeral Git URL Security Audit (Clone → Scan → Sign → Wipe)
              </div>
              <p className="text-[11px] text-slate-400">
                Clones any external GitHub/GitLab URL into isolated scratch with zero hooks, runs static supply-chain &amp;
                prompt-injection vetting, produces an Ed25519 Signed Audit Bundle, and immediately deletes the clone.
              </p>
              <div className="flex gap-2">
                <input
                  value={ephUrl}
                  onChange={(e) => setEphUrl(e.target.value)}
                  placeholder="https://github.com/org/repo.git"
                  className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
                />
                <button
                  type="button"
                  disabled={busyAction === "ephemeral" || !ephUrl.trim()}
                  onClick={async () => {
                    setBusyAction("ephemeral");
                    setErr(null);
                    setMsg(null);
                    try {
                      const r = await api.ephemeralUrlAudit(ephUrl.trim(), true);
                      setEphResult(r);
                      await loadAll();
                      setMsg(`Ephemeral audit completed & wiped scratch clone for '${r.repo_name}' (Trust Score: ${r.trust_score}/100).`);
                    } catch (e) {
                      setErr(e instanceof Error ? e.message : String(e));
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
                >
                  {busyAction === "ephemeral" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShieldCheck className="h-3.5 w-3.5" />}
                  Audit &amp; Wipe
                </button>
              </div>
              {ephResult && (
                <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 space-y-2 text-[11px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-white">
                      {ephResult.repo_name} — Trust Score:{" "}
                      <strong className={ephResult.trust_score >= 80 ? "text-emerald-300" : "text-rose-300"}>
                        {ephResult.trust_score}/100
                      </strong>
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        const blob = new Blob([JSON.stringify(ephResult.signed_bundle, null, 2)], {
                          type: "application/json",
                        });
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement("a");
                        a.href = url;
                        a.download = `${ephResult.audit_id}-signed-audit.json`;
                        a.click();
                        URL.revokeObjectURL(url);
                      }}
                      className="inline-flex items-center gap-1 rounded border border-emerald-600/50 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-200 hover:bg-emerald-500/25"
                    >
                      <Download className="h-3 w-3" /> Signed Ed25519 Report
                    </button>
                  </div>
                  <div className="font-mono text-[10px] text-slate-400">
                    Scanned {ephResult.files_scanned} files · {ephResult.findings.length} finding(s) · Scratch clone wiped:{" "}
                    {ephResult.cleaned_up ? "Yes ✓" : "No"}
                  </div>
                </div>
              )}
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-semibold text-white">
                  <Bell className="h-4 w-4 text-amber-400" />
                  Slack / Discord / Webhook Security Alerts
                </div>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={notifEnabled}
                    onChange={(e) => setNotifEnabled(e.target.checked)}
                  />
                  Enabled
                </label>
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <select
                  value={notifFormat}
                  onChange={(e) => setNotifFormat(e.target.value as "slack" | "discord" | "generic")}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                >
                  <option value="slack">Slack Webhook</option>
                  <option value="discord">Discord Webhook</option>
                  <option value="generic">Generic JSON</option>
                </select>
                <input
                  value={notifUrlInput}
                  onChange={(e) => setNotifUrlInput(e.target.value)}
                  placeholder={notifCfg?.has_webhook_url ? `Saved: ${notifCfg.webhook_url_masked}` : "https://hooks.slack.com/services/..."}
                  className="sm:col-span-2 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
                />
              </div>
              <div className="flex flex-wrap gap-3 text-[11px] text-slate-300">
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={notifCanary} onChange={(e) => setNotifCanary(e.target.checked)} />
                  Canary SIGKILL
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={notifSarif} onChange={(e) => setNotifSarif(e.target.checked)} />
                  High/Critical SARIF
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={notifGoal} onChange={(e) => setNotifGoal(e.target.checked)} />
                  Goal Approval Gates
                </label>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={busyAction === "save-notif"}
                  onClick={async () => {
                    setBusyAction("save-notif");
                    setErr(null);
                    setMsg(null);
                    try {
                      await api.updateSecurityNotifications({
                        enabled: notifEnabled,
                        webhook_url: notifUrlInput.trim() || undefined,
                        format: notifFormat,
                        notify_on_canary_kill: notifCanary,
                        notify_on_critical_sarif: notifSarif,
                        notify_on_goal_approval: notifGoal,
                      });
                      setNotifUrlInput("");
                      await loadAll();
                      setMsg("Saved security alert webhook configuration (mode 0600 on disk).");
                    } catch (e) {
                      setErr(e instanceof Error ? e.message : String(e));
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                  className="rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-45"
                >
                  Save Alerts
                </button>
                <button
                  type="button"
                  disabled={busyAction === "test-notif" || !notifCfg?.has_webhook_url}
                  onClick={async () => {
                    setBusyAction("test-notif");
                    setErr(null);
                    setMsg(null);
                    try {
                      const r = await api.testSecurityNotifications();
                      setMsg(`Test webhook delivered (HTTP ${r.status_code || 200}).`);
                    } catch (e) {
                      setErr(e instanceof Error ? e.message : String(e));
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                  className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-45"
                >
                  Send Test Alert
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Tab 4: Unified SARIF 2.1.0 Findings Hub */}
      {tab === "sarif" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              {(["critical", "high", "medium", "low"] as const).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setSevFilter(sevFilter === s ? "all" : s)}
                  className={`rounded-lg border px-2.5 py-1 font-mono text-[11px] ${
                    sevFilter === s ? sevStyle(s) : "border-slate-800 bg-slate-900/60 text-slate-300"
                  }`}
                >
                  {s.toUpperCase()}: {openSev[s] || 0}
                </button>
              ))}
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
              >
                <option value="open">Open</option>
                <option value="suppressed">Suppressed</option>
                <option value="fixed">Fixed</option>
                <option value="all">All Statuses</option>
              </select>
            </div>
            <button
              type="button"
              disabled={busyAction === "sync-sarif"}
              onClick={() => void handleSyncSarif()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${busyAction === "sync-sarif" ? "animate-spin" : ""}`} />
              Sync SARIF from Runs
            </button>
          </div>

          <div className="space-y-2">
            {(findingsResp?.findings || []).length === 0 ? (
              <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
                No matching security findings. Run any SARIF-producing scanner (MCP/Skill Auditor, Semgrep, Trivy, Bandit, VulnBox) and click <strong>Sync SARIF from Runs</strong>.
              </div>
            ) : (
              (findingsResp?.findings || []).map((f) => (
                <div
                  key={f.id}
                  className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 text-xs"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase ${sevStyle(f.severity)}`}>
                        {f.severity}
                      </span>
                      <span className="font-mono font-semibold text-white">{f.rule_id}</span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {f.tool_name}
                      </span>
                      <span className="font-mono text-[11px] text-sky-300">
                        {f.repo_name}
                        {f.file_path ? ` · ${f.file_path}${f.start_line ? `:${f.start_line}` : ""}` : ""}
                      </span>
                    </div>
                    <p className="text-slate-300">{f.message}</p>
                    {f.snippet && (
                      <pre className="overflow-x-auto rounded bg-slate-950 px-2.5 py-1 font-mono text-[10px] text-slate-400">
                        {f.snippet}
                      </pre>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {f.status === "open" && (
                      <button
                        type="button"
                        disabled={busyAction === `fix:${f.id}`}
                        onClick={async () => {
                          setBusyAction(`fix:${f.id}`);
                          try {
                            const goal = await api.remediateSecurityFinding(f.id);
                            onOpenGoal(goal.id);
                          } catch (e) {
                            setErr(e instanceof Error ? e.message : String(e));
                          } finally {
                            setBusyAction(null);
                          }
                        }}
                        className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-violet-500 disabled:opacity-45"
                      >
                        {busyAction === `fix:${f.id}` ? <Loader2 className="h-3 w-3 animate-spin" /> : <Wrench className="h-3 w-3" />} Fix &amp; Verify
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={async () => {
                        const next = f.status === "suppressed" ? "open" : "suppressed";
                        await api.patchSecurityFinding(
                          f.id,
                          next,
                          next === "suppressed" ? "Triaged in Security Lab" : ""
                        );
                        await loadAll();
                      }}
                      className="rounded-lg border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                    >
                      {f.status === "suppressed" ? "Reopen" : "Suppress"}
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* Tab 3: Security Arsenal */}
      {tab === "arsenal" && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {arsenal.map((item) => (
            <div
              key={item.id}
              className="flex flex-col justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs"
            >
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-white">{item.name}</span>
                  <span className="rounded bg-violet-500/15 px-2 py-0.5 font-mono text-[10px] text-violet-200">
                    {item.kind}
                  </span>
                </div>
                <p className="text-[11px] text-slate-300">{item.description}</p>
                <div className="flex flex-wrap gap-1 pt-0.5">
                  {item.tags.slice(0, 6).map((t) => (
                    <span key={t} className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                      {t}
                    </span>
                  ))}
                </div>
              </div>
              <div className="flex items-center justify-between border-t border-slate-800 pt-2.5">
                {item.already_installed ? (
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-300">
                    <CheckCircle2 className="h-3.5 w-3.5" /> Installed &amp; Active
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                    <AlertTriangle className="h-3 w-3 text-sky-400" /> Vetted · Ready to Install
                  </span>
                )}
                {!item.already_installed && (
                  <button
                    type="button"
                    disabled={busyAction === `install:${item.id}`}
                    onClick={() => void handleInstallArsenal(item.id)}
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                  >
                    {busyAction === `install:${item.id}` ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PackagePlus className="h-3.5 w-3.5" />} Install
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
