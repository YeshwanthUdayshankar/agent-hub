import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  CheckCircle2,
  Cpu,
  Gauge,
  GitBranch,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Target,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type {
  ControlPlaneGoalCategory,
  ControlPlaneOverviewResponse,
  ControlPlaneQuotaPolicyRecord,
  ControlPlaneQuotaState,
} from "../types";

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

  // Spawn Specialist Agent form
  const [showAgentForm, setShowAgentForm] = useState(false);
  const [agentName, setAgentName] = useState("");
  const [agentDesc, setAgentDesc] = useState("");
  const [agentBrainPref, setAgentBrainPref] = useState<"deterministic" | "local-first" | "auto">("local-first");
  const [agentCaps, setAgentCaps] = useState("");

  // Propose App Upgrade form
  const [showUpgradeForm, setShowUpgradeForm] = useState(false);
  const [upgradeTitle, setUpgradeTitle] = useState("");
  const [upgradeObjective, setUpgradeObjective] = useState("");
  const [launchCampaign, setLaunchCampaign] = useState(false);

  // Inline quota editor
  const [editingQuotaId, setEditingQuotaId] = useState<string | null>(null);
  const [editDailyTokens, setEditDailyTokens] = useState("");
  const [editDailyCost, setEditDailyCost] = useState("");
  const [editSoftPct, setEditSoftPct] = useState("25");
  const [editHardPct, setEditHardPct] = useState("15");

  const load = useCallback(async () => {
    try {
      const ov = await api.controlPlaneOverview();
      setData(ov);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 15000);
    return () => window.clearInterval(timer);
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

  const handleSpawnAgent = async () => {
    if (!agentName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.spawnControlPlaneAgent({
        name: agentName.trim(),
        role: "custom",
        description: agentDesc.trim(),
        brain_preference: agentBrainPref,
        capabilities: agentCaps
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setAgentName("");
      setAgentDesc("");
      setAgentCaps("");
      setShowAgentForm(false);
      setNotice("Spawned new specialist agent in the Control Plane.");
      await load();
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
      });
      setUpgradeTitle("");
      setUpgradeObjective("");
      setShowUpgradeForm(false);
      setNotice(
        `App Upgrade Proposal queued (${act.status})${act.worktree_branch ? ` on branch ${act.worktree_branch}` : ""}.`
      );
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
              onClick={() => setShowAgentForm((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg border border-violet-500/30 bg-violet-500/15 px-2.5 py-1 text-xs font-medium text-violet-200 hover:bg-violet-500/25"
            >
              <Plus className="h-3.5 w-3.5" />
              Spawn Agent
            </button>
          </div>

          {showAgentForm && (
            <div className="space-y-2.5 rounded-lg border border-slate-700 bg-slate-950/80 p-3 text-xs">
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
              <div className="grid grid-cols-2 gap-2">
                <select
                  value={agentBrainPref}
                  onChange={(e) =>
                    setAgentBrainPref(e.target.value as "deterministic" | "local-first" | "auto")
                  }
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                >
                  <option value="deterministic">Deterministic ($0 tokens)</option>
                  <option value="local-first">Local-First LLM (Ollama)</option>
                  <option value="auto">Auto (Quota Governed)</option>
                </select>
                <input
                  value={agentCaps}
                  onChange={(e) => setAgentCaps(e.target.value)}
                  placeholder="Capabilities (comma-separated)"
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
                />
              </div>
              <div className="flex justify-end gap-2">
                <button
                  onClick={() => setShowAgentForm(false)}
                  className="rounded px-2.5 py-1 text-xs text-slate-400 hover:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  onClick={() => void handleSpawnAgent()}
                  disabled={busy || !agentName.trim()}
                  className="rounded bg-violet-600 px-3 py-1 text-xs font-medium text-white hover:bg-violet-500 disabled:opacity-50"
                >
                  Register Agent
                </button>
              </div>
            </div>
          )}

          <div className="space-y-2.5">
            {(data?.agents || []).map((a) => (
              <div
                key={a.id}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-1.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold text-white">{a.name}</span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                        {a.role}
                      </span>
                      <span className="rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-sky-300">
                        {a.brain_preference}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] text-slate-400">{a.description}</p>
                  </div>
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
                </div>
                {a.last_summary && (
                  <div className="text-[11px] text-slate-500">
                    Runs: {a.run_count} · <span className="text-slate-300">{a.last_summary}</span>
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      </div>

      {/* 3. App Upgrade Proposals & Live Conductor Decision Log */}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Wrench className="h-4 w-4 text-amber-400" />
                Self-Upgrade Proposals (Isolated Branch + Verify)
              </h3>
              <p className="text-xs text-slate-400">
                Upgrades always execute in an isolated worktree branch with{" "}
                <code>./scripts/verify_all.sh</code> and wait for your approval.
              </p>
            </div>
            <button
              onClick={() => setShowUpgradeForm((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/15 px-2.5 py-1 text-xs font-medium text-amber-200 hover:bg-amber-500/25"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Propose Upgrade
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
              <label className="flex items-center gap-2 text-[11px] text-slate-300">
                <input
                  type="checkbox"
                  checked={launchCampaign}
                  onChange={(e) => setLaunchCampaign(e.target.checked)}
                />
                Launch isolated-worktree Goal Campaign immediately (requires approval before execution)
              </label>
              <div className="flex justify-end gap-2">
                <button
                  onClick={() => setShowUpgradeForm(false)}
                  className="rounded px-2.5 py-1 text-xs text-slate-400 hover:text-slate-200"
                >
                  Cancel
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

          {(data?.pending_upgrades || []).length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-xs text-slate-500">
              No pending app upgrade proposals. The Main Orchestrator will draft one automatically
              when recurring failures are detected, or click <strong>Propose Upgrade</strong>.
            </div>
          ) : (
            <div className="space-y-2.5">
              {(data?.pending_upgrades || []).map((up) => (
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
              ))}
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
