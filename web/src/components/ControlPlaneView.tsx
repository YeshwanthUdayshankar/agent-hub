import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  CheckCircle2,
  Cpu,
  Gauge,
  GitBranch,
  Pause,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Shield,
  ShieldAlert,
  Sparkles,
  Target,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type {
  ControlPlaneAgentRecord,
  ControlPlaneAutonomyLevel,
  ControlPlaneBlueprintInfo,
  ControlPlaneCatalogResponse,
  ControlPlaneExecutionMode,
  ControlPlaneGoalCategory,
  ControlPlaneOverviewResponse,
  ControlPlanePermissionTier,
  ControlPlaneQuotaPolicyRecord,
  ControlPlaneQuotaState,
  ControlPlaneTriggerMode,
  ControlPlaneUpgradeLayer,
  UpgradeReasoningScorecard,
} from "../types";

const LAYER_LABELS: Record<ControlPlaneUpgradeLayer, { label: string; cls: string }> = {
  core_app_upgrade: {
    label: "Core App Upgrade",
    cls: "border-amber-500/30 bg-amber-500/15 text-amber-200",
  },
  skill_or_mcp: {
    label: "Skill / MCP Tool",
    cls: "border-sky-500/30 bg-sky-500/15 text-sky-200",
  },
  specialist_agent: {
    label: "Specialist Agent",
    cls: "border-violet-500/30 bg-violet-500/15 text-violet-200",
  },
  existing_capability: {
    label: "Already Covered",
    cls: "border-slate-600 bg-slate-800 text-slate-300",
  },
};

function ReasoningScorecardPanel({ card }: { card: UpgradeReasoningScorecard }) {
  const layerMeta = LAYER_LABELS[card.recommended_layer] || LAYER_LABELS.core_app_upgrade;
  const scoreCls = card.policy_veto || card.verdict === "rejected"
    ? "border-rose-500/40 bg-rose-500/15 text-rose-200"
    : card.verdict === "deferred"
    ? "border-slate-600 bg-slate-800/90 text-slate-200"
    : "border-emerald-500/40 bg-emerald-500/15 text-emerald-200";

  return (
    <div className="space-y-2 rounded-md border border-slate-800 bg-slate-950/75 p-2.5 text-[11px]">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`rounded-full border px-2 py-0.5 font-semibold ${scoreCls}`}>
            Score {card.total_score}/100 · {card.verdict.toUpperCase()}
          </span>
          <span className={`rounded-full border px-2 py-0.5 text-[10px] ${layerMeta.cls}`}>
            {layerMeta.label}
          </span>
          <span className="rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-slate-400">
            {card.critic_mode === "hybrid_llm" ? "Hybrid LLM Critic" : "4-Criterion Gate ($0)"}
          </span>
        </div>
        <span className="text-[10px] text-slate-500">Bar: ≥{card.acceptance_threshold}</span>
      </div>

      {card.policy_veto && card.veto_reason && (
        <div className="rounded border border-rose-500/40 bg-rose-950/50 px-2 py-1 text-[11px] font-medium text-rose-200">
          Hard Policy Veto: {card.veto_reason}
        </div>
      )}

      {card.criteria.length > 0 && (
        <div className="grid grid-cols-2 gap-2">
          {card.criteria.map((c) => {
            const pct = Math.round((c.score / Math.max(1, c.max_score)) * 100);
            return (
              <div key={c.id} className="space-y-0.5" title={c.rationale}>
                <div className="flex justify-between text-[10px] text-slate-400">
                  <span className="truncate">{c.label}</span>
                  <span className="font-mono text-slate-200">
                    {c.score}/{c.max_score}
                  </span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                  <div
                    className={`h-full ${
                      pct >= 75 ? "bg-emerald-400" : pct >= 55 ? "bg-amber-400" : "bg-rose-500"
                    }`}
                    style={{ width: `${Math.max(4, pct)}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}

      {card.goal_evidence.length > 0 && (
        <div className="text-[10px] text-slate-400">
          <span className="font-semibold text-slate-300">Goal Evidence:</span>{" "}
          {card.goal_evidence.slice(0, 3).join(" · ")}
        </div>
      )}
      {card.existing_alternatives.length > 0 && (
        <div className="text-[10px] text-slate-400">
          <span className="font-semibold text-slate-300">Existing Capabilities Checked:</span>{" "}
          {card.existing_alternatives.join(", ")}
        </div>
      )}
      {card.critic_summary && (
        <div className="text-[10px] text-slate-300">{card.critic_summary}</div>
      )}
    </div>
  );
}

const EXEC_MODE_META: Record<ControlPlaneExecutionMode, { label: string; cls: string }> = {
  deterministic: {
    label: "Deterministic ($0)",
    cls: "border-emerald-500/30 bg-emerald-500/15 text-emerald-300",
  },
  hybrid: {
    label: "Hybrid ($0 → LLM)",
    cls: "border-sky-500/30 bg-sky-500/15 text-sky-300",
  },
  llm: {
    label: "LLM-Driven",
    cls: "border-violet-500/30 bg-violet-500/15 text-violet-300",
  },
};

const PERMISSION_TIER_META: Record<
  ControlPlanePermissionTier,
  { label: string; cls: string; summary: string }
> = {
  L0_observer: {
    label: "L0 Observer",
    cls: "border-slate-600/60 bg-slate-800/80 text-slate-200",
    summary: "Read-only $0 probes only",
  },
  L1_advisor: {
    label: "L1 Advisor",
    cls: "border-sky-500/40 bg-sky-500/15 text-sky-200",
    summary: "Propose-only + capped LLM",
  },
  L2_sandboxed_executor: {
    label: "L2 Sandboxed",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-200",
    summary: "Worktree Goals + Mandate",
  },
  L3_delegator: {
    label: "L3 Delegator",
    cls: "border-fuchsia-500/40 bg-fuchsia-500/15 text-fuchsia-200",
    summary: "Bounded Spawner (child <= parent)",
  },
};

const AUTONOMY_LABEL: Record<ControlPlaneAutonomyLevel, string> = {
  observe: "Observe & Log",
  propose_upgrade: "Propose Upgrade (Human Gate)",
  run_goal: "Auto-Run Worktree Goal",
};

function formatTrigger(mode: ControlPlaneTriggerMode, mins: number): string {
  if (mode === "every_tick") return "Every heartbeat";
  if (mode === "on_failure") return "On failure anomaly";
  if (mode === "manual") return "Manual only";
  if (mins >= 60 && mins % 60 === 0) return `Every ${mins / 60}h`;
  return `Every ${mins}m`;
}

interface Props {
  onOpenGoal: (goalId: string) => void;
  onChanged?: () => void;
}

const QUOTA_BADGE: Record<ControlPlaneQuotaState, { cls: string; label: string; bar: string }> = {
  unlimited: {
    cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    label: "Unlimited (Local)",
    bar: "bg-emerald-400",
  },
  healthy: {
    cls: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    label: "Healthy",
    bar: "bg-sky-400",
  },
  soft_reroute: {
    cls: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    label: "Soft Reroute",
    bar: "bg-amber-400",
  },
  hard_reserved: {
    cls: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    label: "Hard Reserve Floor",
    bar: "bg-rose-500",
  },
  cooldown: {
    cls: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    label: "Cooldown",
    bar: "bg-rose-500",
  },
};

export function ControlPlaneView({ onOpenGoal, onChanged }: Props) {
  const [data, setData] = useState<ControlPlaneOverviewResponse | null>(null);
  const [catalog, setCatalog] = useState<ControlPlaneCatalogResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Add Core Goal form
  const [showGoalForm, setShowGoalForm] = useState(false);
  const [goalTitle, setGoalTitle] = useState("");
  const [goalDesc, setGoalDesc] = useState("");
  const [goalCategory, setGoalCategory] = useState<ControlPlaneGoalCategory>("custom");
  const [goalPriority, setGoalPriority] = useState(40);
  const [goalAgentId, setGoalAgentId] = useState("");

  // Spawn / Edit Specialist Agent form
  const [showAgentForm, setShowAgentForm] = useState(false);
  const [editingAgentId, setEditingAgentId] = useState<string | null>(null);
  const [agentName, setAgentName] = useState("");
  const [agentDesc, setAgentDesc] = useState("");
  const [agentExecMode, setAgentExecMode] = useState<ControlPlaneExecutionMode>("hybrid");
  const [agentBrainPref, setAgentBrainPref] = useState<"deterministic" | "local-first" | "auto">("local-first");
  const [agentTriggerMode, setAgentTriggerMode] = useState<ControlPlaneTriggerMode>("interval");
  const [agentIntervalMins, setAgentIntervalMins] = useState(60);
  const [agentAutonomy, setAgentAutonomy] = useState<ControlPlaneAutonomyLevel>("propose_upgrade");
  const [selectedProbes, setSelectedProbes] = useState<string[]>([]);
  const [agentExtraCaps, setAgentExtraCaps] = useState("");
  const [selectedBoundAssets, setSelectedBoundAssets] = useState<string[]>([]);
  const [selectedTargetRepos, setSelectedTargetRepos] = useState<string[]>([]);
  const [agentPermTier, setAgentPermTier] = useState<ControlPlanePermissionTier>("L1_advisor");
  const [agentMaxRunsPerDay, setAgentMaxRunsPerDay] = useState(48);
  const [agentMaxTokensPerDay, setAgentMaxTokensPerDay] = useState(250000);
  const [agentAllowedDomains, setAgentAllowedDomains] = useState("");
  const [agentDeniedWriteGlobs, setAgentDeniedWriteGlobs] = useState("");

  // Propose App Upgrade form + Reasoning Gate preview
  const [showUpgradeForm, setShowUpgradeForm] = useState(false);
  const [upgradeTitle, setUpgradeTitle] = useState("");
  const [upgradeObjective, setUpgradeObjective] = useState("");
  const [launchCampaign, setLaunchCampaign] = useState(false);
  const [useLlmCritic, setUseLlmCritic] = useState(false);
  const [previewCard, setPreviewCard] = useState<UpgradeReasoningScorecard | null>(null);
  const [upgradeTab, setUpgradeTab] = useState<"pending" | "evaluated">("pending");

  // Inline quota editor
  const [editingQuotaId, setEditingQuotaId] = useState<string | null>(null);
  const [editDailyTokens, setEditDailyTokens] = useState("");
  const [editDailyCost, setEditDailyCost] = useState("");
  const [editSoftPct, setEditSoftPct] = useState("25");
  const [editHardPct, setEditHardPct] = useState("15");

  const load = useCallback(async () => {
    try {
      const [ov, cat] = await Promise.all([
        api.controlPlaneOverview(),
        api.controlPlaneCatalog().catch(() => null),
      ]);
      setData(ov);
      if (cat) setCatalog(cat);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const onWsUpdate = () => void load();
    window.addEventListener("agent-hub:control-plane-updated", onWsUpdate);
    const timer = window.setInterval(() => void load(), 30000);
    return () => {
      window.removeEventListener("agent-hub:control-plane-updated", onWsUpdate);
      window.clearInterval(timer);
    };
  }, [load]);

  const handleTick = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.triggerControlPlaneTick(true);
      setNotice(
        `Heartbeat #${res.state.tick_count} completed: ${res.decisions[0] || "All checks clean"}`
      );
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleTogglePause = async () => {
    if (!data) return;
    setBusy(true);
    setError(null);
    try {
      if (data.state.paused) {
        await api.resumeControlPlane();
        setNotice("Main Control Plane Orchestrator resumed.");
      } else {
        await api.pauseControlPlane();
        setNotice("Main Control Plane Orchestrator paused.");
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const startQuotaEdit = (q: ControlPlaneQuotaPolicyRecord) => {
    setEditingQuotaId(q.brain_id);
    setEditDailyTokens(q.daily_token_limit ? String(q.daily_token_limit) : "");
    setEditDailyCost(q.daily_cost_limit_usd ? String(q.daily_cost_limit_usd) : "");
    setEditSoftPct(String(q.soft_reserve_pct));
    setEditHardPct(String(q.hard_reserve_pct));
  };

  const saveQuotaEdit = async (brainId: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.updateControlPlaneQuota(brainId, {
        daily_token_limit: editDailyTokens.trim() ? Number(editDailyTokens) : null,
        daily_cost_limit_usd: editDailyCost.trim() ? Number(editDailyCost) : null,
        soft_reserve_pct: Number(editSoftPct) || 25,
        hard_reserve_pct: Number(editHardPct) || 15,
      });
      setEditingQuotaId(null);
      setNotice(`Updated quota guardrails for ${brainId}.`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleAddGoal = async () => {
    if (!goalTitle.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.createControlPlaneGoal({
        title: goalTitle.trim(),
        description: goalDesc.trim(),
        category: goalCategory,
        priority: goalPriority,
        assigned_agent_id: goalAgentId || null,
      });
      setGoalTitle("");
      setGoalDesc("");
      setShowGoalForm(false);
      setNotice("Added new Core Goal to the Main Orchestrator.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const resetAgentForm = () => {
    setEditingAgentId(null);
    setAgentName("");
    setAgentDesc("");
    setAgentExecMode("hybrid");
    setAgentBrainPref("local-first");
    setAgentTriggerMode("interval");
    setAgentIntervalMins(60);
    setAgentAutonomy("propose_upgrade");
    setSelectedProbes([]);
    setAgentExtraCaps("");
    setSelectedBoundAssets([]);
    setSelectedTargetRepos([]);
    setAgentPermTier("L1_advisor");
    setAgentMaxRunsPerDay(48);
    setAgentMaxTokensPerDay(250000);
    setAgentAllowedDomains("");
    setAgentDeniedWriteGlobs("");
  };

  const applyTierDefaults = (tier: ControlPlanePermissionTier) => {
    setAgentPermTier(tier);
    const spec = (catalog?.permission_tiers || []).find((t) => t.tier === tier);
    if (spec) {
      setAgentMaxRunsPerDay(spec.max_runs_per_day);
      setAgentMaxTokensPerDay(spec.max_tokens_per_day);
    } else if (tier === "L0_observer") {
      setAgentMaxRunsPerDay(48);
      setAgentMaxTokensPerDay(0);
    } else if (tier === "L1_advisor") {
      setAgentMaxRunsPerDay(48);
      setAgentMaxTokensPerDay(250000);
    } else if (tier === "L2_sandboxed_executor") {
      setAgentMaxRunsPerDay(12);
      setAgentMaxTokensPerDay(1000000);
    } else {
      setAgentMaxRunsPerDay(48);
      setAgentMaxTokensPerDay(1500000);
    }
  };

  const applyBlueprint = (bp: ControlPlaneBlueprintInfo) => {
    setEditingAgentId(null);
    setAgentName(bp.name);
    setAgentDesc(bp.description);
    setAgentExecMode(bp.execution_mode);
    setAgentBrainPref(bp.brain_preference);
    setAgentTriggerMode(bp.trigger_mode);
    setAgentIntervalMins(bp.interval_minutes);
    setAgentAutonomy(bp.autonomy_level);
    setSelectedProbes([...bp.capabilities]);
    setAgentExtraCaps("");
    applyTierDefaults(
      bp.permission_tier || (bp.autonomy_level === "observe" ? "L0_observer" : "L1_advisor")
    );
  };

  const startEditAgent = (a: ControlPlaneAgentRecord) => {
    const knownProbeIds = new Set((catalog?.probes || []).map((p) => p.id));
    setEditingAgentId(a.id);
    setAgentName(a.name);
    setAgentDesc(a.description);
    setAgentExecMode(a.execution_mode || "deterministic");
    setAgentBrainPref(a.brain_preference);
    setAgentTriggerMode(a.trigger_mode || "every_tick");
    setAgentIntervalMins(a.interval_minutes || 60);
    setAgentAutonomy(a.autonomy_level || "propose_upgrade");
    setSelectedProbes(a.capabilities.filter((c) => knownProbeIds.has(c)));
    setAgentExtraCaps(a.capabilities.filter((c) => !knownProbeIds.has(c)).join(", "));
    setSelectedBoundAssets([...(a.bound_asset_ids || [])]);
    setSelectedTargetRepos([...(a.target_repo_ids || [])]);
    const pp = a.permission_policy;
    setAgentPermTier(pp?.tier || (a.autonomy_level === "observe" ? "L0_observer" : "L1_advisor"));
    setAgentMaxRunsPerDay(pp?.max_runs_per_day ?? 48);
    setAgentMaxTokensPerDay(pp?.max_tokens_per_day ?? 0);
    setAgentAllowedDomains((pp?.allowed_domains || []).join(", "));
    setAgentDeniedWriteGlobs((pp?.denied_write_globs || []).join(", "));
    setShowAgentForm(true);
  };

  const toggleInList = (list: string[], val: string, setter: (next: string[]) => void) => {
    setter(list.includes(val) ? list.filter((x) => x !== val) : [...list, val]);
  };

  const handleSaveAgent = async () => {
    if (!agentName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const mergedCaps = Array.from(
        new Set([
          ...selectedProbes,
          ...agentExtraCaps
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        ])
      );
      const effectiveBrain = agentExecMode === "deterministic" ? "deterministic" : agentBrainPref;
      const tierSpec = (catalog?.permission_tiers || []).find((t) => t.tier === agentPermTier);
      const parsedDomains = agentAllowedDomains
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const parsedDeniedGlobs = agentDeniedWriteGlobs
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const permissionPolicyPayload = {
        tier: agentPermTier,
        allowed_actions: tierSpec?.allowed_actions || [],
        allowed_probes: selectedProbes,
        allowed_asset_ids: selectedBoundAssets,
        allowed_repo_ids: selectedTargetRepos,
        allow_edits: tierSpec ? tierSpec.allow_edits : agentPermTier === "L2_sandboxed_executor",
        allowed_write_globs: [],
        denied_write_globs: parsedDeniedGlobs,
        security_profile:
          tierSpec?.security_profile || (agentPermTier === "L0_observer" ? "airgapped" : "safe_sandbox"),
        allowed_domains: parsedDomains,
        allow_llm_calls: tierSpec ? tierSpec.allow_llm_calls : agentPermTier !== "L0_observer",
        allow_goal_launch: tierSpec
          ? tierSpec.allow_goal_launch
          : agentPermTier === "L2_sandboxed_executor" || agentPermTier === "L3_delegator",
        allow_spawn_agents: tierSpec ? tierSpec.allow_spawn_agents : agentPermTier === "L3_delegator",
        max_runs_per_day: Math.max(0, Number(agentMaxRunsPerDay) || 0),
        max_tokens_per_day: Math.max(0, Number(agentMaxTokensPerDay) || 0),
        max_cost_usd_per_day: tierSpec?.max_cost_usd_per_day ?? (agentPermTier === "L0_observer" ? 0 : 1),
        max_duration_seconds: tierSpec?.max_duration_seconds ?? 300,
      };
      if (editingAgentId) {
        await api.updateControlPlaneAgent(editingAgentId, {
          name: agentName.trim(),
          description: agentDesc.trim(),
          execution_mode: agentExecMode,
          brain_preference: effectiveBrain,
          trigger_mode: agentTriggerMode,
          interval_minutes: agentIntervalMins,
          autonomy_level: agentAutonomy,
          capabilities: mergedCaps,
          bound_asset_ids: selectedBoundAssets,
          target_repo_ids: selectedTargetRepos,
          permission_tier: agentPermTier,
          permission_policy: permissionPolicyPayload,
        });
        setNotice(`Updated specialist agent "${agentName.trim()}" (${PERMISSION_TIER_META[agentPermTier].label}).`);
      } else {
        await api.spawnControlPlaneAgent({
          name: agentName.trim(),
          role: "custom",
          description: agentDesc.trim(),
          execution_mode: agentExecMode,
          brain_preference: effectiveBrain,
          trigger_mode: agentTriggerMode,
          interval_minutes: agentIntervalMins,
          autonomy_level: agentAutonomy,
          capabilities: mergedCaps,
          bound_asset_ids: selectedBoundAssets,
          target_repo_ids: selectedTargetRepos,
          permission_tier: agentPermTier,
          permission_policy: permissionPolicyPayload,
        });
        setNotice(`Spawned specialist agent "${agentName.trim()}" (${PERMISSION_TIER_META[agentPermTier].label}).`);
      }
      resetAgentForm();
      setShowAgentForm(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRunAgentNow = async (a: ControlPlaneAgentRecord) => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.runControlPlaneAgent(a.id);
      setNotice(`${res.agent_name}: ${res.summary}`);
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteAgent = async (a: ControlPlaneAgentRecord) => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteControlPlaneAgent(a.id);
      setNotice(`Removed specialist agent "${a.name}".`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handlePreviewUpgrade = async () => {
    if (!upgradeTitle.trim() || !upgradeObjective.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const card = await api.evaluateControlPlaneUpgrade({
        title: upgradeTitle.trim(),
        objective: upgradeObjective.trim(),
        use_llm_critic: useLlmCritic,
      });
      setPreviewCard(card);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDiscoverUpgrades = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.discoverControlPlaneUpgrades(useLlmCritic);
      if (res.created.length === 0) {
        setNotice(
          `Scanned ${res.candidates_scanned} goal gap candidate(s): no new proposals needed (${res.skipped_duplicates} already evaluated).`
        );
      } else {
        const summaryStr = res.created
          .map((c) => `${c.title} (${c.status})`)
          .join("; ");
        setNotice(`Evaluated ${res.created.length} goal-driven upgrade proposal(s): ${summaryStr}`);
      }
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleProposeUpgrade = async () => {
    if (!upgradeTitle.trim() || !upgradeObjective.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const act = await api.proposeControlPlaneUpgrade({
        title: upgradeTitle.trim(),
        objective: upgradeObjective.trim(),
        launch_campaign: launchCampaign,
        use_llm_critic: useLlmCritic,
      });
      const rCard = (act.metadata?.reasoning || null) as UpgradeReasoningScorecard | null;
      setUpgradeTitle("");
      setUpgradeObjective("");
      setPreviewCard(null);
      setShowUpgradeForm(false);
      if (act.status === "rejected" || act.status === "deferred") {
        setUpgradeTab("evaluated");
        setNotice(
          `Reasoning Gate ${act.status.toUpperCase()} proposal (${rCard?.total_score ?? "?"}/100): ${
            rCard?.critic_summary || act.title
          }`
        );
      } else {
        setUpgradeTab("pending");
        setNotice(
          `App Upgrade Proposal queued (${act.status}, score ${rCard?.total_score ?? "?"}/100)${
            act.worktree_branch ? ` on branch ${act.worktree_branch}` : ""
          }.`
        );
      }
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleResolveUpgrade = async (actionId: string, decision: "approved" | "rejected") => {
    setBusy(true);
    setError(null);
    try {
      const resolved = await api.resolveControlPlaneAction(actionId, { decision });
      setNotice(
        resolved.campaign_id && decision === "approved"
          ? `Upgrade proposal approved — launched isolated-worktree campaign ${resolved.campaign_id}.`
          : `Upgrade proposal ${decision}.`
      );
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  if (loading && !data) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-xs text-slate-400">
        Loading Always-On Control Plane...
      </div>
    );
  }

  const st = data?.state;
  const summary = data?.summary;

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="rounded-xl border border-slate-800 bg-gradient-to-br from-slate-900 via-slate-900/90 to-sky-950/30 p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2.5">
              <Cpu className="h-5 w-5 text-sky-400" />
              <h2 className="text-lg font-bold tracking-tight text-white">
                Always-On Control Plane
              </h2>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                  st?.paused
                    ? "border-amber-500/30 bg-amber-500/15 text-amber-300"
                    : st?.status === "degraded"
                    ? "border-rose-500/30 bg-rose-500/15 text-rose-300"
                    : "border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    st?.paused ? "bg-amber-400" : st?.status === "degraded" ? "bg-rose-400" : "bg-emerald-400 animate-pulse"
                  }`}
                />
                {st?.paused ? "Paused" : st?.status === "degraded" ? "Quota Guard Active" : "Running Always-On"}
              </span>
            </div>
            <p className="max-w-3xl text-xs text-slate-400">
              Main Orchestrator runs continuously in hybrid mode ($0 deterministic probes every{" "}
              {st?.tick_interval_seconds || 60}s), coordinating the{" "}
              <span className="text-slate-200">LLM Quota Governor</span> (soft-reroute at{" "}
              {st?.soft_reserve_pct ?? 25}%, hard-reserve floor at {st?.hard_reserve_pct ?? 15}%)
              and the <span className="text-slate-200">App Upgrade Agent</span> (isolated worktree +{" "}
              <code className="text-sky-300">./scripts/verify_all.sh</code> + Attention Inbox gate).
            </p>
            {st?.last_decision_summary && (
              <div className="pt-1 text-[11px] text-slate-300">
                <span className="text-slate-500">Latest heartbeat (#{st.tick_count}):</span>{" "}
                {st.last_decision_summary}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => void handleTick()}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
              Run Heartbeat Now
            </button>
            <button
              onClick={() => void handleTogglePause()}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              {st?.paused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
              {st?.paused ? "Resume Conductor" : "Pause Conductor"}
            </button>
          </div>
        </div>

        {/* KPI Strip */}
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-slate-800/90 bg-slate-950/60 p-3">
            <div className="text-[11px] text-slate-400">Healthy LLM Brains</div>
            <div className="mt-1 text-lg font-bold text-emerald-300">
              {summary?.healthy_brains ?? 0}{" "}
              <span className="text-xs font-normal text-slate-500">/ {summary?.total_brains ?? 0}</span>
            </div>
          </div>
          <div className="rounded-lg border border-slate-800/90 bg-slate-950/60 p-3">
            <div className="text-[11px] text-slate-400">Lowest Remaining Quota</div>
            <div
              className={`mt-1 text-lg font-bold ${
                (summary?.lowest_remaining_pct ?? 100) <= (st?.hard_reserve_pct ?? 15)
                  ? "text-rose-400"
                  : (summary?.lowest_remaining_pct ?? 100) <= (st?.soft_reserve_pct ?? 25)
                  ? "text-amber-300"
                  : "text-sky-300"
              }`}
            >
              {Math.round(summary?.lowest_remaining_pct ?? 100)}%
            </div>
          </div>
          <div className="rounded-lg border border-slate-800/90 bg-slate-950/60 p-3">
            <div className="text-[11px] text-slate-400">Active Core Goals</div>
            <div className="mt-1 text-lg font-bold text-white">{summary?.active_goals ?? 0}</div>
          </div>
          <div className="rounded-lg border border-slate-800/90 bg-slate-950/60 p-3">
            <div className="text-[11px] text-slate-400">Specialist Agents / Upgrades</div>
            <div className="mt-1 text-lg font-bold text-violet-300">
              {summary?.active_agents ?? 0}{" "}
              <span className="text-xs font-normal text-slate-500">
                · {summary?.pending_upgrades ?? 0} pending
              </span>
            </div>
          </div>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/40 px-4 py-2.5 text-xs text-rose-200">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-lg border border-emerald-500/30 bg-emerald-950/30 px-4 py-2.5 text-xs text-emerald-200">
          {notice}
        </div>
      )}

      {/* 1. LLM Quota Governor */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-5">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Gauge className="h-4 w-4 text-sky-400" />
              LLM Quota &amp; Exhaustion Governor
            </h3>
            <p className="text-xs text-slate-400">
              Prevents complete exhaustion across all configured LLMs. Soft-reroutes background traffic at{" "}
              {st?.soft_reserve_pct ?? 25}% remaining and hard-blocks at {st?.hard_reserve_pct ?? 15}%.
            </p>
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          {(data?.quotas || []).map((q) => {
            const meta = QUOTA_BADGE[q.state] || QUOTA_BADGE.healthy;
            const isEditing = editingQuotaId === q.brain_id;
            return (
              <div
                key={q.brain_id}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5 space-y-2.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-xs font-semibold text-white">{q.display_name || q.brain_id}</div>
                    <div className="font-mono text-[11px] text-slate-400">{q.brain_id}</div>
                  </div>
                  <span className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${meta.cls}`}>
                    {meta.label} · {Math.round(q.effective_remaining_pct)}%
                  </span>
                </div>

                {/* Headroom Bar */}
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                  <div
                    className={`h-full transition-all ${meta.bar}`}
                    style={{ width: `${Math.max(2, Math.min(100, q.effective_remaining_pct))}%` }}
                  />
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                  <span>{q.live_window_label || "Tracked via local usage"}</span>
                  <span>
                    24h: {q.tokens_used_24h.toLocaleString()} tok · ${q.cost_used_24h_usd.toFixed(2)}
                  </span>
                </div>

                <div className="flex items-center justify-between gap-2 pt-1 text-[11px]">
                  <span className="text-slate-500">
                    Soft: {q.soft_reserve_pct}% · Hard floor: {q.hard_reserve_pct}%
                    {q.live_reset_at ? ` · Resets ${q.live_reset_at.slice(0, 16)}` : ""}
                  </span>
                  {!isEditing ? (
                    <button
                      onClick={() => startQuotaEdit(q)}
                      className="rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-300 hover:bg-slate-800"
                    >
                      Edit Limits
                    </button>
                  ) : (
                    <button
                      onClick={() => setEditingQuotaId(null)}
                      className="text-[11px] text-slate-400 hover:text-slate-200"
                    >
                      Cancel
                    </button>
                  )}
                </div>

                {isEditing && (
                  <div className="mt-2 grid grid-cols-2 gap-2 rounded-lg border border-slate-800 bg-slate-900/90 p-2.5 text-xs">
                    <label className="space-y-1">
                      <span className="text-[10px] text-slate-400">Daily Token Limit</span>
                      <input
                        type="number"
                        value={editDailyTokens}
                        onChange={(e) => setEditDailyTokens(e.target.value)}
                        placeholder="Unlimited"
                        className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="text-[10px] text-slate-400">Daily Cost Cap ($)</span>
                      <input
                        type="number"
                        step="0.5"
                        value={editDailyCost}
                        onChange={(e) => setEditDailyCost(e.target.value)}
                        placeholder="None"
                        className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="text-[10px] text-slate-400">Soft Reroute (%)</span>
                      <input
                        type="number"
                        value={editSoftPct}
                        onChange={(e) => setEditSoftPct(e.target.value)}
                        className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="text-[10px] text-slate-400">Hard Reserve Floor (%)</span>
                      <input
                        type="number"
                        value={editHardPct}
                        onChange={(e) => setEditHardPct(e.target.value)}
                        className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-white"
                      />
                    </label>
                    <div className="col-span-2 flex justify-end pt-1">
                      <button
                        onClick={() => void saveQuotaEdit(q.brain_id)}
                        disabled={busy}
                        className="rounded bg-sky-600 px-3 py-1 text-xs font-medium text-white hover:bg-sky-500"
                      >
                        Save Guardrails
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {/* 2. Expandable Core Goals & Specialist Agents */}
      <div className="grid gap-6 lg:grid-cols-2">
        {/* Core Goals */}
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Target className="h-4 w-4 text-emerald-400" />
                Expandable Core Goals
              </h3>
              <p className="text-xs text-slate-400">
                Standing mission backlog evaluated continuously by the Main Orchestrator.
              </p>
            </div>
            <button
              onClick={() => setShowGoalForm((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/15 px-2.5 py-1 text-xs font-medium text-emerald-200 hover:bg-emerald-500/25"
            >
              <Plus className="h-3.5 w-3.5" />
              Add Core Goal
            </button>
          </div>

          {showGoalForm && (
            <div className="space-y-2.5 rounded-lg border border-slate-700 bg-slate-950/80 p-3 text-xs">
              <input
                value={goalTitle}
                onChange={(e) => setGoalTitle(e.target.value)}
                placeholder="Core Goal title (e.g., Audit dependency CVEs nightly)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
              />
              <textarea
                value={goalDesc}
                onChange={(e) => setGoalDesc(e.target.value)}
                rows={2}
                placeholder="Describe desired continuous behavior or trigger conditions..."
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
              />
              <div className="grid grid-cols-3 gap-2">
                <select
                  value={goalCategory}
                  onChange={(e) => setGoalCategory(e.target.value as ControlPlaneGoalCategory)}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                >
                  <option value="custom">Custom</option>
                  <option value="quota_governance">Quota Governance</option>
                  <option value="reliability">Reliability</option>
                  <option value="app_upgrade">App Upgrade</option>
                  <option value="security">Security</option>
                </select>
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={goalPriority}
                  onChange={(e) => setGoalPriority(Number(e.target.value))}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                  title="Priority (1=highest)"
                />
                <select
                  value={goalAgentId}
                  onChange={(e) => setGoalAgentId(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                >
                  <option value="">Auto-assign agent</option>
                  {(data?.agents || []).map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  onClick={() => setShowGoalForm(false)}
                  className="rounded px-2.5 py-1 text-xs text-slate-400 hover:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  onClick={() => void handleAddGoal()}
                  disabled={busy || !goalTitle.trim()}
                  className="rounded bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  Save Core Goal
                </button>
              </div>
            </div>
          )}

          <div className="space-y-2.5">
            {(data?.goals || []).map((g) => (
              <div
                key={g.id}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-1.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                        P{g.priority}
                      </span>
                      <span className="text-xs font-semibold text-white">{g.title}</span>
                      {g.is_core && (
                        <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                          Core
                        </span>
                      )}
                    </div>
                    {g.description && (
                      <p className="mt-1 text-[11px] text-slate-400">{g.description}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      onClick={() =>
                        void api
                          .updateControlPlaneGoal(g.id, {
                            status: g.status === "active" ? "paused" : "active",
                          })
                          .then(load)
                      }
                      className={`rounded px-2 py-0.5 text-[10px] font-medium ${
                        g.status === "active"
                          ? "bg-emerald-500/15 text-emerald-300"
                          : "bg-slate-800 text-slate-400"
                      }`}
                    >
                      {g.status === "active" ? "Active" : "Paused"}
                    </button>
                    {!g.is_core && (
                      <button
                        onClick={() => void api.deleteControlPlaneGoal(g.id).then(load)}
                        className="rounded p-1 text-slate-500 hover:bg-slate-800 hover:text-rose-300"
                        title="Delete custom goal"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
                {g.last_outcome && (
                  <div className="text-[11px] text-slate-500">
                    Last check: <span className="text-slate-300">{g.last_outcome}</span>
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>

        {/* Specialist Agents */}
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Bot className="h-4 w-4 text-violet-400" />
                Orchestrator &amp; Specialist Agents
              </h3>
              <p className="text-xs text-slate-400">
                Sub-agents delegated by the Main Orchestrator (spawn new specialists anytime).
              </p>
            </div>
            <button
              onClick={() => {
                if (showAgentForm) {
                  resetAgentForm();
                  setShowAgentForm(false);
                } else {
                  resetAgentForm();
                  setShowAgentForm(true);
                }
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-violet-500/30 bg-violet-500/15 px-2.5 py-1 text-xs font-medium text-violet-200 hover:bg-violet-500/25"
            >
              <Plus className="h-3.5 w-3.5" />
              Spawn Agent
            </button>
          </div>

          {showAgentForm && (
            <div className="space-y-3 rounded-lg border border-slate-700 bg-slate-950/85 p-3.5 text-xs">
              {!editingAgentId && (catalog?.blueprints || []).length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    1-Click Specialist Blueprints
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {(catalog?.blueprints || []).map((bp) => (
                      <button
                        key={bp.id}
                        type="button"
                        onClick={() => applyBlueprint(bp)}
                        className="rounded-md border border-violet-500/30 bg-violet-500/10 px-2 py-1 text-[11px] text-violet-200 hover:bg-violet-500/20"
                        title={bp.description}
                      >
                        {bp.name}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <input
                value={agentName}
                onChange={(e) => setAgentName(e.target.value)}
                placeholder="Specialist Agent name (e.g., Docs Drift Auditor)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
              />
              <textarea
                value={agentDesc}
                onChange={(e) => setAgentDesc(e.target.value)}
                rows={2}
                placeholder="What this specialist owns and when the Main Orchestrator should invoke it..."
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
              />

              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <label className="space-y-1">
                  <span className="text-[10px] text-slate-400">Execution Mode</span>
                  <select
                    value={agentExecMode}
                    onChange={(e) => {
                      const m = e.target.value as ControlPlaneExecutionMode;
                      setAgentExecMode(m);
                      if (m === "deterministic") setAgentBrainPref("deterministic");
                      else if (agentBrainPref === "deterministic") setAgentBrainPref("local-first");
                    }}
                    className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                  >
                    <option value="deterministic">Deterministic ($0 tokens)</option>
                    <option value="hybrid">Hybrid ($0 probe → LLM on anomaly)</option>
                    <option value="llm">LLM-Driven (Quota-Governed)</option>
                  </select>
                </label>

                <label className="space-y-1">
                  <span className="text-[10px] text-slate-400">Trigger Cadence</span>
                  <select
                    value={agentTriggerMode}
                    onChange={(e) => setAgentTriggerMode(e.target.value as ControlPlaneTriggerMode)}
                    className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                  >
                    <option value="every_tick">Every Heartbeat</option>
                    <option value="interval">Interval (Minutes)</option>
                    <option value="on_failure">On Failure Anomaly</option>
                    <option value="manual">Manual Only</option>
                  </select>
                </label>

                <label className="space-y-1">
                  <span className="text-[10px] text-slate-400">Autonomy Guardrail</span>
                  <select
                    value={agentAutonomy}
                    onChange={(e) => setAgentAutonomy(e.target.value as ControlPlaneAutonomyLevel)}
                    className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                  >
                    <option value="propose_upgrade">Propose Upgrade (Human Gate)</option>
                    <option value="observe">Observe &amp; Log Only</option>
                    <option value="run_goal">Auto-Run Worktree Goal</option>
                  </select>
                </label>
              </div>

              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {agentTriggerMode === "interval" && (
                  <label className="space-y-1">
                    <span className="text-[10px] text-slate-400">Interval (minutes)</span>
                    <input
                      type="number"
                      min={1}
                      max={10080}
                      value={agentIntervalMins}
                      onChange={(e) => setAgentIntervalMins(Number(e.target.value) || 60)}
                      className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                    />
                  </label>
                )}
                {agentExecMode !== "deterministic" && (
                  <label className="space-y-1">
                    <span className="text-[10px] text-slate-400">LLM Brain Preference</span>
                    <select
                      value={agentBrainPref}
                      onChange={(e) =>
                        setAgentBrainPref(e.target.value as "deterministic" | "local-first" | "auto")
                      }
                      className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                    >
                      <option value="local-first">Local-First LLM (Ollama)</option>
                      <option value="auto">Auto (Quota Governed)</option>
                    </select>
                  </label>
                )}
              </div>

              {/* Built-in Deterministic Probes Picker */}
              {(catalog?.probes || []).length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Built-in Deterministic Probes ($0 tokens)
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {(catalog?.probes || []).map((p) => {
                      const active = selectedProbes.includes(p.id);
                      return (
                        <button
                          key={p.id}
                          type="button"
                          onClick={() => toggleInList(selectedProbes, p.id, setSelectedProbes)}
                          className={`rounded-md border px-2 py-1 text-[11px] transition ${
                            active
                              ? "border-emerald-500/50 bg-emerald-500/20 text-emerald-200"
                              : "border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200"
                          }`}
                          title={p.description}
                        >
                          {p.label}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Bind Library Skills / Subagents / CLI Engines */}
              {(catalog?.library_assets || []).length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Bind Library Skills / Subagents / CLI Engines (optional)
                  </div>
                  <div className="flex max-h-24 flex-wrap gap-1.5 overflow-y-auto">
                    {(catalog?.library_assets || []).slice(0, 24).map((la) => {
                      const active = selectedBoundAssets.includes(la.id);
                      return (
                        <button
                          key={la.id}
                          type="button"
                          onClick={() => toggleInList(selectedBoundAssets, la.id, setSelectedBoundAssets)}
                          className={`rounded-md border px-2 py-0.5 text-[10px] transition ${
                            active
                              ? "border-sky-500/50 bg-sky-500/20 text-sky-200"
                              : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                          }`}
                          title={la.description}
                        >
                          {la.name} <span className="text-slate-500">({la.kind})</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Target Repo Scope */}
              {(catalog?.repos || []).length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Target Repo Scope (empty = all tracked repos)
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {(catalog?.repos || []).map((r) => {
                      const active = selectedTargetRepos.includes(r.id);
                      return (
                        <button
                          key={r.id}
                          type="button"
                          onClick={() => toggleInList(selectedTargetRepos, r.id, setSelectedTargetRepos)}
                          className={`rounded-md border px-2 py-0.5 text-[10px] transition ${
                            active
                              ? "border-amber-500/50 bg-amber-500/20 text-amber-200"
                              : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                          }`}
                        >
                          {r.name}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Deterministic Permission Boundary (L0–L3 + Immutable L4 HITL Floor) */}
              <div className="space-y-2 rounded-lg border border-indigo-500/30 bg-indigo-950/20 p-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-indigo-200">
                    <Shield className="h-3 w-3 text-indigo-400" />
                    Deterministic Permission Boundary
                  </span>
                  {catalog?.permission_ceiling && (
                    <span className="font-mono text-[10px] text-slate-400">
                      policy.yaml ceiling: {catalog.permission_ceiling.max_agent_tier}
                    </span>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                  {(["L0_observer", "L1_advisor", "L2_sandboxed_executor", "L3_delegator"] as ControlPlanePermissionTier[]).map(
                    (tierKey) => {
                      const tm = PERMISSION_TIER_META[tierKey];
                      const active = agentPermTier === tierKey;
                      return (
                        <button
                          key={tierKey}
                          type="button"
                          onClick={() => applyTierDefaults(tierKey)}
                          className={`rounded-md border px-2 py-1.5 text-left transition ${
                            active
                              ? `${tm.cls} ring-1 ring-white/30`
                              : "border-slate-800 bg-slate-900/80 text-slate-400 hover:text-slate-200"
                          }`}
                          title={tm.summary}
                        >
                          <div className="text-[11px] font-semibold">{tm.label}</div>
                          <div className="text-[9px] opacity-80">{tm.summary}</div>
                        </button>
                      );
                    }
                  )}
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label className="space-y-0.5 text-[10px] text-slate-400">
                    <span>Max runs / 24h</span>
                    <input
                      type="number"
                      min={0}
                      max={1000}
                      value={agentMaxRunsPerDay}
                      onChange={(e) => setAgentMaxRunsPerDay(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                    />
                  </label>
                  <label className="space-y-0.5 text-[10px] text-slate-400">
                    <span>Max tokens / 24h (0 = $0 deterministic)</span>
                    <input
                      type="number"
                      min={0}
                      step={50000}
                      value={agentMaxTokensPerDay}
                      onChange={(e) => setAgentMaxTokensPerDay(Number(e.target.value))}
                      className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                    />
                  </label>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  <input
                    value={agentAllowedDomains}
                    onChange={(e) => setAgentAllowedDomains(e.target.value)}
                    placeholder="Allowed egress domains (empty = air-gapped)"
                    className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white"
                  />
                  <input
                    value={agentDeniedWriteGlobs}
                    onChange={(e) => setAgentDeniedWriteGlobs(e.target.value)}
                    placeholder="Extra denied write globs (e.g. infra/**)"
                    className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white"
                  />
                </div>
                <div className="text-[10px] text-slate-400">
                  L4 Human-Only Floor (always hard-blocked): <span className="font-mono text-rose-300/90">push_main, create_release_tag, sign_license, disable_sandbox, edit_own_permissions, approve_own_upgrade</span>
                </div>
              </div>

              <input
                value={agentExtraCaps}
                onChange={(e) => setAgentExtraCaps(e.target.value)}
                placeholder="Additional custom capabilities (comma-separated, optional)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-white"
              />

              <div className="flex justify-end gap-2">
                <button
                  onClick={() => {
                    resetAgentForm();
                    setShowAgentForm(false);
                  }}
                  className="rounded px-2.5 py-1 text-xs text-slate-400 hover:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  onClick={() => void handleSaveAgent()}
                  disabled={busy || !agentName.trim()}
                  className="rounded bg-violet-600 px-3 py-1 text-xs font-medium text-white hover:bg-violet-500 disabled:opacity-50"
                >
                  {editingAgentId ? "Save Agent" : "Register Agent"}
                </button>
              </div>
            </div>
          )}

          <div className="space-y-2.5">
            {(data?.agents || []).map((a) => {
              const execMeta = EXEC_MODE_META[a.execution_mode || "deterministic"] || EXEC_MODE_META.deterministic;
              const permPol = a.permission_policy;
              const tierKey: ControlPlanePermissionTier = permPol?.tier || "L1_advisor";
              const tierMeta = PERMISSION_TIER_META[tierKey] || PERMISSION_TIER_META.L1_advisor;
              const assetLookup = new Map((catalog?.library_assets || []).map((x) => [x.id, x.name]));
              return (
                <div
                  key={a.id}
                  className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs font-semibold text-white">{a.name}</span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${tierMeta.cls}`}
                          title={`Permission Policy ${permPol?.policy_hash ? `sha256:${permPol.policy_hash.slice(0, 12)}` : ""} · ${tierMeta.summary}`}
                        >
                          <Shield className="h-2.5 w-2.5" />
                          {tierMeta.label}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${execMeta.cls}`}
                        >
                          {execMeta.label}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                          {a.role}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-400">{a.description}</p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        onClick={() => void handleRunAgentNow(a)}
                        disabled={busy || !a.enabled}
                        className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/15 px-2 py-0.5 text-[10px] font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-40"
                        title="Execute this agent immediately"
                      >
                        <Play className="h-2.5 w-2.5" />
                        Run Now
                      </button>
                      <button
                        onClick={() => startEditAgent(a)}
                        disabled={busy}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
                        title="Edit agent capabilities & schedule"
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                      <button
                        onClick={() =>
                          void api.updateControlPlaneAgent(a.id, { enabled: !a.enabled }).then(load)
                        }
                        className={`rounded px-2 py-0.5 text-[10px] font-medium ${
                          a.enabled
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-slate-800 text-slate-500"
                        }`}
                      >
                        {a.enabled ? "Enabled" : "Disabled"}
                      </button>
                      {!a.is_builtin && (
                        <button
                          onClick={() => void handleDeleteAgent(a)}
                          disabled={busy}
                          className="rounded p-1 text-slate-500 hover:bg-slate-800 hover:text-rose-300"
                          title="Delete custom specialist agent"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Capabilities & Bound Library Assets Chips */}
                  {(a.capabilities.length > 0 || (a.bound_asset_ids || []).length > 0) && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[10px] text-slate-500">Capabilities:</span>
                      {a.capabilities.map((cap) => (
                        <span
                          key={cap}
                          className="rounded border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
                        >
                          {cap}
                        </span>
                      ))}
                      {(a.bound_asset_ids || []).map((aid) => (
                        <span
                          key={aid}
                          className="rounded border border-violet-500/30 bg-violet-500/10 px-1.5 py-0.5 text-[10px] text-violet-200"
                        >
                          Skill/Tool: {assetLookup.get(aid) || aid}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* Deterministic Permission Boundary Summary Strip */}
                  {permPol && (
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                      <span className="text-slate-500">Boundary:</span>
                      <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-slate-300">
                        {permPol.allow_edits ? "Worktree Edits" : "Read-Only"}
                      </span>
                      <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 font-mono text-slate-300">
                        {permPol.security_profile}
                      </span>
                      <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-slate-300">
                        {permPol.max_runs_per_day}/day runs
                      </span>
                      <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-slate-300">
                        {permPol.max_tokens_per_day === 0
                          ? "$0 / 0 tok"
                          : `${Math.round(permPol.max_tokens_per_day / 1000)}k tok/day`}
                      </span>
                      {permPol.policy_hash && (
                        <span
                          className="rounded border border-indigo-500/20 bg-indigo-950/30 px-1.5 py-0.5 font-mono text-indigo-300"
                          title={`Canonical SHA-256 Permission Policy Fingerprint: ${permPol.policy_hash}`}
                        >
                          pol:{permPol.policy_hash.slice(0, 8)}
                        </span>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
                    <span>
                      {formatTrigger(a.trigger_mode || "every_tick", a.interval_minutes || 60)} ·{" "}
                      {AUTONOMY_LABEL[a.autonomy_level || "propose_upgrade"]}
                      {(a.target_repo_ids || []).length > 0
                        ? ` · ${a.target_repo_ids.length} repo(s)`
                        : " · All repos"}
                    </span>
                    {a.last_summary && (
                      <span className="truncate text-slate-300" title={a.last_summary}>
                        Runs: {a.run_count} · {a.last_summary}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      </div>

      {/* 3. App Upgrade Proposals & Live Conductor Decision Log */}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Wrench className="h-4 w-4 text-amber-400" />
                Goal-Driven Upgrade Reasoning Gate
              </h3>
              <p className="text-xs text-slate-400">
                Every upgrade is evaluated on a 4-criterion rubric (Goal Demand, Gap &amp; Layer Fit,
                Safety/HITL, ROI/Quota — bar ≥75/100) so low-value or redundant proposals are filtered out.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                onClick={() => void handleDiscoverUpgrades()}
                disabled={busy}
                className="inline-flex items-center gap-1 rounded-lg border border-sky-500/30 bg-sky-500/15 px-2.5 py-1 text-xs font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-50"
              >
                <Target className="h-3.5 w-3.5" />
                Scan User Goals
              </button>
              <button
                onClick={() => {
                  setPreviewCard(null);
                  setShowUpgradeForm((v) => !v);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/15 px-2.5 py-1 text-xs font-medium text-amber-200 hover:bg-amber-500/25"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Propose Upgrade
              </button>
            </div>
          </div>

          <div className="flex items-center gap-2 border-b border-slate-800 pb-2 text-xs">
            <button
              onClick={() => setUpgradeTab("pending")}
              className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                upgradeTab === "pending"
                  ? "bg-amber-500/20 text-amber-200"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Pending Review ({(data?.pending_upgrades || []).length})
            </button>
            <button
              onClick={() => setUpgradeTab("evaluated")}
              className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                upgradeTab === "evaluated"
                  ? "bg-slate-800 text-slate-100"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Evaluated / Filtered ({(data?.evaluated_upgrades || []).length})
            </button>
          </div>

          {showUpgradeForm && (
            <div className="space-y-2.5 rounded-lg border border-slate-700 bg-slate-950/80 p-3 text-xs">
              <input
                value={upgradeTitle}
                onChange={(e) => setUpgradeTitle(e.target.value)}
                placeholder="Upgrade title (e.g., Add OpenRouter balance polling to LLM Governor)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
              />
              <textarea
                value={upgradeObjective}
                onChange={(e) => setUpgradeObjective(e.target.value)}
                rows={3}
                placeholder="Describe the app upgrade, acceptance criteria, and tests..."
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
              />
              <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-300">
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={launchCampaign}
                    onChange={(e) => setLaunchCampaign(e.target.checked)}
                  />
                  Launch isolated-worktree Goal Campaign if recommended
                </label>
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={useLlmCritic}
                    onChange={(e) => setUseLlmCritic(e.target.checked)}
                  />
                  Run Local LLM Critic (Ollama)
                </label>
              </div>
              {previewCard && <ReasoningScorecardPanel card={previewCard} />}
              <div className="flex justify-end gap-2">
                <button
                  onClick={() => {
                    setPreviewCard(null);
                    setShowUpgradeForm(false);
                  }}
                  className="rounded px-2.5 py-1 text-xs text-slate-400 hover:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  onClick={() => void handlePreviewUpgrade()}
                  disabled={busy || !upgradeTitle.trim() || !upgradeObjective.trim()}
                  className="rounded border border-sky-500/30 bg-sky-500/15 px-3 py-1 text-xs font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-50"
                >
                  Evaluate Gate
                </button>
                <button
                  onClick={() => void handleProposeUpgrade()}
                  disabled={busy || !upgradeTitle.trim() || !upgradeObjective.trim()}
                  className="rounded bg-amber-600 px-3 py-1 text-xs font-medium text-white hover:bg-amber-500 disabled:opacity-50"
                >
                  Submit Upgrade Proposal
                </button>
              </div>
            </div>
          )}

          {upgradeTab === "pending" ? (
            (data?.pending_upgrades || []).length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-xs text-slate-500">
                No upgrade proposals awaiting approval. Click <strong>Scan User Goals</strong> to
                discover capability gaps from your Goals, or <strong>Propose Upgrade</strong>.
              </div>
            ) : (
              <div className="space-y-2.5">
                {(data?.pending_upgrades || []).map((up) => {
                  const rCard = (up.metadata?.reasoning || null) as UpgradeReasoningScorecard | null;
                  return (
                    <div
                      key={up.id}
                      className="rounded-lg border border-amber-500/30 bg-amber-950/15 p-3 space-y-2"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="text-xs font-semibold text-white">{up.title}</div>
                          {up.worktree_branch && (
                            <div className="mt-0.5 flex items-center gap-1 font-mono text-[10px] text-amber-300">
                              <GitBranch className="h-3 w-3" />
                              {up.worktree_branch} · verification: {up.verification_status || "pending"}
                            </div>
                          )}
                        </div>
                        <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-[10px] font-medium text-amber-200">
                          {up.status}
                        </span>
                      </div>
                      {rCard && <ReasoningScorecardPanel card={rCard} />}
                      <p className="whitespace-pre-line text-[11px] text-slate-300">{up.detail}</p>
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        {up.campaign_id && (
                          <button
                            onClick={() => onOpenGoal(up.campaign_id!)}
                            className="rounded border border-sky-500/30 bg-sky-500/15 px-2.5 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/25"
                          >
                            Open Upgrade Campaign
                          </button>
                        )}
                        <button
                          onClick={() => void handleResolveUpgrade(up.id, "approved")}
                          disabled={busy}
                          className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
                        >
                          <CheckCircle2 className="h-3 w-3" />
                          Approve
                        </button>
                        <button
                          onClick={() => void handleResolveUpgrade(up.id, "rejected")}
                          disabled={busy}
                          className="inline-flex items-center gap-1 rounded border border-rose-500/30 bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25"
                        >
                          <XCircle className="h-3 w-3" />
                          Reject
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )
          ) : (data?.evaluated_upgrades || []).length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-xs text-slate-500">
              No deferred, rejected, or approved upgrade evaluations yet.
            </div>
          ) : (
            <div className="max-h-96 space-y-2.5 overflow-y-auto pr-1">
              {(data?.evaluated_upgrades || []).map((up) => {
                const rCard = (up.metadata?.reasoning || null) as UpgradeReasoningScorecard | null;
                const badgeCls =
                  up.status === "approved"
                    ? "bg-emerald-500/20 text-emerald-200"
                    : up.status === "deferred"
                    ? "bg-slate-700 text-slate-200"
                    : "bg-rose-500/20 text-rose-200";
                return (
                  <div
                    key={up.id}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="text-xs font-semibold text-white">{up.title}</div>
                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${badgeCls}`}>
                        {up.status}
                      </span>
                    </div>
                    {rCard && <ReasoningScorecardPanel card={rCard} />}
                    {up.campaign_id && (
                      <button
                        onClick={() => onOpenGoal(up.campaign_id!)}
                        className="rounded border border-sky-500/30 bg-sky-500/15 px-2 py-0.5 text-[10px] font-medium text-sky-200 hover:bg-sky-500/25"
                      >
                        Open Campaign {up.campaign_id}
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* Live Decision Feed */}
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-3">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
            <Activity className="h-4 w-4 text-sky-400" />
            Conductor Decision &amp; Action Feed
          </h3>
          <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
            {(data?.actions || []).length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-xs text-slate-500">
                No decisions recorded yet. Click <strong>Run Heartbeat Now</strong> to probe quotas and goals.
              </div>
            ) : (
              (data?.actions || []).map((a) => (
                <div
                  key={a.id}
                  className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 font-medium text-slate-100">
                      {a.severity === "high" ? (
                        <ShieldAlert className="h-3.5 w-3.5 text-rose-400" />
                      ) : (
                        <Activity className="h-3.5 w-3.5 text-sky-400" />
                      )}
                      {a.title}
                    </div>
                    <span className="font-mono text-[10px] text-slate-500">{a.action_kind}</span>
                  </div>
                  {a.detail && <p className="mt-1 whitespace-pre-line text-[11px] text-slate-400">{a.detail}</p>}
                  {a.campaign_id && (
                    <div className="mt-1.5">
                      <button
                        onClick={() => onOpenGoal(a.campaign_id!)}
                        className="rounded border border-sky-500/30 bg-sky-500/15 px-2 py-0.5 text-[10px] font-medium text-sky-200 hover:bg-sky-500/25"
                      >
                        Open Campaign {a.campaign_id}
                      </button>
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
