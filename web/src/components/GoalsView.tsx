import { useState } from "react";
import {
  Target,
  Sparkles,
  ShieldCheck,
  Lock,
  Eye,
  Play,
  Trash2,
  CheckCircle2,
  Clock,
  AlertTriangle,
  Pause,
  Layers,
  Loader2,
  Pin,
  Plus,
  BookOpen,
} from "lucide-react";
import { api } from "../api";
import type {
  BrainInfo,
  EnvProfileSummary,
  GoalCampaignRecord,
  GoalPlaybookRecord,
  GoalStatus,
  RepoInfo,
  SecurityProfile,
} from "../types";

interface Props {
  brains: BrainInfo[];
  envProfiles: EnvProfileSummary[];
  goals: GoalCampaignRecord[];
  repos?: RepoInfo[];
  playbooks?: GoalPlaybookRecord[];
  onRefresh: () => void;
  onSelectGoal: (goalId: string) => void;
}

const GOAL_PRESETS = [
  {
    label: "Lint & Auto-Fix",
    prompt:
      "Use available linters and agents to scan for errors and warnings, apply safe fixes in an isolated worktree, re-run checks to confirm zero errors, and write a summary report.",
  },
  {
    label: "Security & Hygiene Audit",
    prompt:
      "Perform a thorough security and code hygiene audit using available security scanners, skills, and linters. Summarize verified findings by severity without modifying code.",
  },
  {
    label: "Research & Verification Report",
    prompt:
      "Use any relevant agents, CLI tools, and skills to inspect the architecture, verify tests and checks, and synthesize a clear verification report.",
  },
];

export function goalStatusStyle(status: GoalStatus): string {
  switch (status) {
    case "planning":
      return "border-sky-500/40 bg-sky-500/15 text-sky-200";
    case "awaiting_approval":
    case "awaiting_replan":
      return "border-amber-500/50 bg-amber-500/15 text-amber-200";
    case "running":
      return "border-violet-500/50 bg-violet-500/15 text-violet-200";
    case "paused":
      return "border-slate-600 bg-slate-800 text-slate-300";
    case "succeeded":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-200";
    case "failed":
      return "border-rose-500/40 bg-rose-500/15 text-rose-200";
    case "cancelled":
      return "border-slate-700 bg-slate-800/70 text-slate-400";
  }
}

export function goalStatusLabel(status: GoalStatus): string {
  switch (status) {
    case "awaiting_approval":
      return "awaiting approval";
    case "awaiting_replan":
      return "awaiting replan approval";
    default:
      return status;
  }
}

export function GoalsView({
  brains,
  envProfiles,
  goals,
  repos = [],
  playbooks = [],
  onRefresh,
  onSelectGoal,
}: Props) {
  const [goalPrompt, setGoalPrompt] = useState("");
  const [title, setTitle] = useState("");
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [parentCampaignId, setParentCampaignId] = useState("");
  const [securityProfile, setSecurityProfile] = useState<SecurityProfile>("safe_sandbox");
  const [envProfile, setEnvProfile] = useState("");
  const [allowEdits, setAllowEdits] = useState(true);
  const [autoApproveAdaptive, setAutoApproveAdaptive] = useState(false);
  const [autoResume, setAutoResume] = useState(true);
  const [tokenBudget, setTokenBudget] = useState("");
  const [maxParallel, setMaxParallel] = useState(2);
  const [maxIntents, setMaxIntents] = useState(12);
  const [selectedBrains, setSelectedBrains] = useState<string[]>([]);
  const [selectedPlaybookId, setSelectedPlaybookId] = useState<string>("__default__");
  const [ghPlaybookUrl, setGhPlaybookUrl] = useState("");
  const [showGhPlaybookBox, setShowGhPlaybookBox] = useState(false);
  const [importingPlaybook, setImportingPlaybook] = useState(false);
  const [playbookMsg, setPlaybookMsg] = useState<string | null>(null);
  const [riskyBlock, setRiskyBlock] = useState<{
    repo: string;
    message: string;
    trustScore: number | null;
    findings: Array<{ rule_id?: string; severity?: string; file_path?: string; start_line?: number; message?: string; snippet?: string }>;
  } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const defaultPlaybook = playbooks.find((p) => p.is_default) || null;
  const activePlaybook: GoalPlaybookRecord | null =
    selectedPlaybookId === "__none__"
      ? null
      : selectedPlaybookId === "__default__"
      ? defaultPlaybook
      : playbooks.find((p) => p.id === selectedPlaybookId) || defaultPlaybook;

  const handleImportGitHubPlaybook = async (allowRiskyOverride = false) => {
    const raw = (allowRiskyOverride && riskyBlock ? riskyBlock.repo : ghPlaybookUrl).trim();
    if (!raw) return;
    setImportingPlaybook(true);
    setError(null);
    setPlaybookMsg(null);
    try {
      const res = await api.createGoalPlaybookFromGitHub({
        repo: raw,
        set_as_default: true,
        allow_risky: allowRiskyOverride,
      });
      setGhPlaybookUrl("");
      setRiskyBlock(null);
      setShowGhPlaybookBox(false);
      setSelectedPlaybookId("__default__");
      setPlaybookMsg(
        `Pinned '${res.playbook.name}' (${res.playbook.stages.length} stage(s), Trust ${res.security.trust_score}/100) as default methodology for all new Goals.`
      );
      onRefresh();
    } catch (e) {
      const errObj = e as Error & {
        status?: number;
        detail?: { message?: string; trust_score?: number; findings?: Array<Record<string, unknown>> } | null;
      };
      if (errObj.status === 422 && errObj.detail && Array.isArray(errObj.detail.findings)) {
        setRiskyBlock({
          repo: raw,
          message: errObj.message,
          trustScore: typeof errObj.detail.trust_score === "number" ? errObj.detail.trust_score : null,
          findings: errObj.detail.findings as Array<{
            rule_id?: string;
            severity?: string;
            file_path?: string;
            start_line?: number;
            message?: string;
            snippet?: string;
          }>,
        });
      } else {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setImportingPlaybook(false);
    }
  };

  const toggleBrain = (id: string) => {
    setSelectedBrains((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const handleCreateGoal = async () => {
    if (!goalPrompt.trim()) {
      setError("Describe the overall goal you want Agent Hub to plan and achieve.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const created = await api.createGoal({
        title: title.trim(),
        goal_prompt: goalPrompt.trim(),
        target_repo_ids: selectedRepoId ? [selectedRepoId] : [],
        parent_campaign_id: parentCampaignId || null,
        brain_pool: selectedBrains,
        env_profile: envProfile || null,
        security_profile: securityProfile,
        allow_edits: allowEdits,
        auto_approve_adaptive: autoApproveAdaptive,
        auto_resume: autoResume,
        max_tokens_budget: tokenBudget.trim() ? Math.max(100, Number(tokenBudget) || 0) : null,
        max_parallel_workers: maxParallel,
        max_intents: maxIntents,
        playbook_id:
          selectedPlaybookId !== "__default__" && selectedPlaybookId !== "__none__"
            ? selectedPlaybookId
            : null,
        use_default_playbook: selectedPlaybookId !== "__none__",
      });
      setGoalPrompt("");
      setTitle("");
      setParentCampaignId("");
      onRefresh();
      onSelectGoal(created.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  const readyBrains = brains.filter((b) => b.available);

  return (
    <div className="space-y-6">
      {/* Goal Composer */}
      <div className="rounded-2xl border border-violet-800/40 bg-gradient-to-br from-slate-900/90 via-slate-900/80 to-violet-950/25 p-5 shadow-lg">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-violet-500/20 text-violet-300">
              <Target className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-white">
                Goal Orchestrator (Plan → Approve → Execute)
              </h2>
              <p className="mt-0.5 text-xs text-slate-400">
                Give a high-level goal. A pure-reasoning Strategist Planner builds a step-by-step plan across your
                discovered Agents, CLI Engines, and Skills, pauses for your permission, then executes isolated
                sandboxed Workers with Dual-Graph memory, cross-worker trace search, and automatic quota failover.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {GOAL_PRESETS.map((p) => (
              <button
                key={p.label}
                type="button"
                onClick={() => {
                  setTitle(p.label);
                  setGoalPrompt(p.prompt);
                  if (p.label.includes("Security")) setAllowEdits(false);
                  else setAllowEdits(true);
                }}
                className="rounded-lg border border-slate-700/80 bg-slate-950/80 px-2.5 py-1 text-[11px] text-slate-300 hover:border-violet-500/60 hover:text-violet-200"
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>

        {error && (
          <div className="mt-3 rounded-lg border border-rose-700/60 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}
        {playbookMsg && (
          <div className="mt-3 rounded-lg border border-emerald-700/60 bg-emerald-950/40 px-3 py-2 text-xs text-emerald-200">
            {playbookMsg}
          </div>
        )}

        {/* Active Goal Playbook / Default Methodology Bar */}
        <div className="mt-3.5 rounded-xl border border-violet-500/30 bg-slate-950/75 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-violet-200">
                <Pin className="h-3.5 w-3.5 text-violet-400" />
                Active Goal Methodology:
              </span>
              {activePlaybook ? (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-200">
                  <BookOpen className="h-3 w-3" />
                  {activePlaybook.name}
                  {activePlaybook.is_default ? " (Default)" : ""}
                </span>
              ) : (
                <span className="text-[11px] text-slate-400">
                  None pinned — free-form planning (pin a GitHub repo like <code>github/spec-kit</code> or any Library skill)
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {playbooks.length > 0 && (
                <select
                  aria-label="Select Goal Methodology Playbook"
                  value={selectedPlaybookId}
                  onChange={(e) => setSelectedPlaybookId(e.target.value)}
                  className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200"
                >
                  <option value="__default__">
                    {defaultPlaybook ? `Default: ${defaultPlaybook.name}` : "Workspace Default (None)"}
                  </option>
                  {playbooks.map((pb) => (
                    <option key={pb.id} value={pb.id}>
                      {pb.name} ({pb.stages.length} stages){pb.is_default ? " ★" : ""}
                    </option>
                  ))}
                  <option value="__none__">Disable methodology for this goal</option>
                </select>
              )}
              {activePlaybook && (
                <button
                  type="button"
                  onClick={async () => {
                    await api.setDefaultGoalPlaybook(activePlaybook.id, !activePlaybook.is_default);
                    onRefresh();
                  }}
                  className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300 hover:border-violet-500/50 hover:text-violet-200"
                >
                  {activePlaybook.is_default ? "Unpin Default" : "Set as Default"}
                </button>
              )}
              <button
                type="button"
                onClick={() => setShowGhPlaybookBox((v) => !v)}
                className="inline-flex items-center gap-1 rounded-lg border border-violet-500/50 bg-violet-500/15 px-2.5 py-1 text-[11px] font-medium text-violet-200 hover:bg-violet-500/25"
              >
                <Plus className="h-3 w-3" /> Import from GitHub URL
              </button>
            </div>
          </div>

          {activePlaybook && activePlaybook.stages.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px] text-slate-300">
              <span className="text-slate-500">Pipeline:</span>
              {activePlaybook.stages.map((st, idx) => (
                <span key={st.id} className="inline-flex items-center gap-1">
                  <span className="rounded border border-slate-700/80 bg-slate-900 px-2 py-0.5 font-mono text-slate-200">
                    {idx + 1}. {st.title}
                  </span>
                  {idx < activePlaybook.stages.length - 1 && <span className="text-slate-600">→</span>}
                </span>
              ))}
            </div>
          )}

          {showGhPlaybookBox && (
            <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-slate-800 pt-2.5">
              <input
                value={ghPlaybookUrl}
                onChange={(e) => setGhPlaybookUrl(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void handleImportGitHubPlaybook();
                  }
                }}
                placeholder="Paste GitHub URL or owner/repo (e.g. https://github.com/github/spec-kit)"
                className="min-w-[260px] flex-1 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:border-violet-500 focus:outline-none"
              />
              <button
                type="button"
                disabled={importingPlaybook || !ghPlaybookUrl.trim()}
                onClick={() => void handleImportGitHubPlaybook()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                {importingPlaybook ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Pin className="h-3.5 w-3.5" />}
                {importingPlaybook ? "Cloning & Extracting Stages..." : "Import & Pin for All Goals"}
              </button>
            </div>
          )}

          {riskyBlock && (
            <div className="mt-2.5 space-y-2 rounded-lg border border-amber-600/60 bg-amber-950/35 p-3 text-xs text-amber-100">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold text-amber-200">
                  Security Gate Blocked '{riskyBlock.repo}'
                  {riskyBlock.trustScore !== null ? ` (Trust ${riskyBlock.trustScore}/100)` : ""}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={importingPlaybook}
                    onClick={() => void handleImportGitHubPlaybook(true)}
                    className="rounded-lg border border-amber-500/70 bg-amber-600/30 px-2.5 py-1 text-[11px] font-semibold text-amber-100 hover:bg-amber-600/50 disabled:opacity-50"
                  >
                    Allow Risky &amp; Import Anyway
                  </button>
                  <button
                    type="button"
                    onClick={() => setRiskyBlock(null)}
                    className="rounded-lg border border-slate-700 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                  >
                    Cancel
                  </button>
                </div>
              </div>
              <p className="text-[11px] text-amber-200/90">{riskyBlock.message}</p>
              <div className="max-h-36 space-y-1 overflow-y-auto rounded bg-slate-950/80 p-2 font-mono text-[10px]">
                {riskyBlock.findings.slice(0, 8).map((f, i) => (
                  <div key={i} className="text-slate-300">
                    <span className="text-rose-300">[{f.severity}]</span> {f.rule_id}{" "}
                    <span className="text-sky-300">
                      {f.file_path}:{f.start_line}
                    </span>{" "}
                    — {f.message}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="mt-4 space-y-3.5">
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
            <div className="lg:col-span-2">
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Overall Goal / Task Description
              </label>
              <textarea
                rows={3}
                value={goalPrompt}
                onChange={(e) => setGoalPrompt(e.target.value)}
                placeholder="Describe the overall goal you want achieved — the Planner can reach any discovered Agent, CLI Engine, Skill, or workspace and will show the full plan for your approval first..."
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-xs text-white placeholder:text-slate-500 focus:border-violet-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Target Repository
              </label>
              <select
                aria-label="Target Repository"
                value={selectedRepoId}
                onChange={(e) => setSelectedRepoId(e.target.value)}
                className="mb-2.5 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              >
                <option value="">Auto-detect from prompt</option>
                {repos
                  .filter((r) => !r.path.includes("/agent-hub/repos/"))
                  .map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
              </select>
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Campaign Title (optional)
              </label>
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Auto-generated by Planner if blank"
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-500"
              />
              <div className="mt-2.5 grid grid-cols-2 gap-2">
                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">Parallel Workers</label>
                  <input
                    type="number"
                    min={1}
                    max={6}
                    value={maxParallel}
                    onChange={(e) => setMaxParallel(Math.max(1, Math.min(6, Number(e.target.value) || 2)))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] text-slate-400">Max Steps</label>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={maxIntents}
                    onChange={(e) => setMaxIntents(Math.max(1, Math.min(50, Number(e.target.value) || 12)))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Security Profile, Brain Failover Pool & Env Profile */}
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2">
              <div className="text-xs font-semibold text-slate-200">Sandbox &amp; Permission Guardrails</div>
              <div className="grid grid-cols-3 gap-1.5">
                {(
                  [
                    ["safe_sandbox", "Safe Sandbox", ShieldCheck],
                    ["airgapped", "Air-Gapped", Lock],
                    ["monitored", "Monitored", Eye],
                  ] as const
                ).map(([val, lbl, Icon]) => (
                  <button
                    key={val}
                    type="button"
                    onClick={() => setSecurityProfile(val)}
                    className={`flex items-center justify-center gap-1.5 rounded-lg border px-2 py-1.5 text-[11px] font-medium transition ${
                      securityProfile === val
                        ? "border-emerald-500 bg-emerald-500/15 text-emerald-200"
                        : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    {lbl}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap gap-4 pt-1 text-xs text-slate-300">
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={allowEdits}
                    onChange={(e) => setAllowEdits(e.target.checked)}
                  />
                  <span>Allow shared worktree edits</span>
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={autoApproveAdaptive}
                    onChange={(e) => setAutoApproveAdaptive(e.target.checked)}
                  />
                  <span>Auto-approve adaptive follow-up steps</span>
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={autoResume}
                    onChange={(e) => setAutoResume(e.target.checked)}
                  />
                  <span>Auto-resume after restart</span>
                </label>
              </div>
              <div className="flex items-center gap-2 pt-0.5 text-[11px] text-slate-400">
                <span>Token Budget (optional):</span>
                <input
                  type="number"
                  min={100}
                  step={5000}
                  value={tokenBudget}
                  onChange={(e) => setTokenBudget(e.target.value)}
                  placeholder="Unlimited"
                  className="w-28 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-white placeholder:text-slate-500"
                />
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-200">
                  Self-Healing Brain Failover Pool
                </span>
                <select
                  value={envProfile}
                  onChange={(e) => setEnvProfile(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-200"
                >
                  <option value="">Env Profile: Default</option>
                  {envProfiles.map((p) => (
                    <option key={p.name} value={p.name}>
                      {p.name} ({p.keys.length} vars)
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {readyBrains.map((b) => {
                  const pinned = selectedBrains.includes(b.id);
                  return (
                    <button
                      key={b.id}
                      type="button"
                      onClick={() => toggleBrain(b.id)}
                      title={b.reason}
                      className={`rounded-md border px-2 py-1 text-[11px] font-medium transition ${
                        pinned || selectedBrains.length === 0
                          ? "border-violet-500/50 bg-violet-500/15 text-violet-200"
                          : "border-slate-800 bg-slate-900 text-slate-500 hover:text-slate-300"
                      }`}
                    >
                      {b.id}
                    </button>
                  );
                })}
                {readyBrains.length === 0 && (
                  <span className="text-[11px] text-amber-300">
                    No LLM brains detected yet (will generate deterministic capability plan)
                  </span>
                )}
              </div>
              <div className="text-[10px] text-slate-500">
                {selectedBrains.length === 0
                  ? "Auto-pool: fails over automatically across all ready brains on HTTP 429 / quota / timeout."
                  : `Custom priority order: ${selectedBrains.join(" → ")}`}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            {goals.length > 0 ? (
              <div className="flex flex-wrap items-center gap-2">
                <label className="text-[11px] font-medium text-slate-400">
                  Carry Forward Saved State:
                </label>
                <select
                  value={parentCampaignId}
                  onChange={(e) => setParentCampaignId(e.target.value)}
                  className="max-w-xs rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-[11px] text-slate-200"
                >
                  <option value="">Start fresh (no prior state)</option>
                  {goals.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.title} (P{g.phase || 1} · {g.facts_count} facts · {g.status})
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <div />
            )}
            <button
              type="button"
              disabled={submitting}
              onClick={() => void handleCreateGoal()}
              className="inline-flex items-center gap-2 rounded-xl bg-violet-600 px-5 py-2.5 text-xs font-semibold text-white shadow hover:bg-violet-500 disabled:opacity-50"
            >
              {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
              {submitting ? "Generating Plan..." : "Generate Execution Plan"}
            </button>
          </div>
        </div>
      </div>

      {/* Existing Campaigns */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-white">
            Goal Campaigns ({goals.length})
          </h3>
        </div>

        {goals.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-8 text-center text-xs text-slate-400">
            No Goal campaigns yet. Enter an overall goal above to generate your first reviewable plan.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {goals.map((g) => {
              const pct = g.intents_total > 0 ? Math.round((g.intents_completed / g.intents_total) * 100) : 0;
              return (
                <div
                  key={g.id}
                  onClick={() => onSelectGoal(g.id)}
                  className="group cursor-pointer rounded-xl border border-slate-800 bg-slate-900/60 p-4 transition hover:border-violet-500/50"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="truncate text-sm font-semibold text-white group-hover:text-violet-200">
                          {g.title}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium ${goalStatusStyle(
                            g.status
                          )}`}
                        >
                          {g.status === "succeeded" && <CheckCircle2 className="h-3 w-3" />}
                          {(g.status === "awaiting_approval" || g.status === "awaiting_replan") && (
                            <AlertTriangle className="h-3 w-3" />
                          )}
                          {g.status === "running" && <Play className="h-3 w-3" />}
                          {g.status === "paused" && <Pause className="h-3 w-3" />}
                          {g.status === "planning" && <Clock className="h-3 w-3" />}
                          {goalStatusLabel(g.status)}
                        </span>
                        {g.playbook_name && (
                          <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                            <Pin className="h-2.5 w-2.5" /> {g.playbook_name}
                          </span>
                        )}
                        {(g.phase || 1) > 1 && (
                          <span className="rounded bg-violet-500/15 px-1.5 py-0.5 font-mono text-[10px] text-violet-300">
                            Phase {g.phase}
                          </span>
                        )}
                        {g.parent_campaign_id && (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] text-sky-300">
                            continued
                          </span>
                        )}
                      </div>
                      <p className="mt-1 line-clamp-2 text-xs text-slate-400">{g.goal_prompt}</p>
                    </div>
                    <button
                      type="button"
                      onClick={async (e) => {
                        e.stopPropagation();
                        await api.deleteGoal(g.id);
                        onRefresh();
                      }}
                      title="Delete goal campaign"
                      className="rounded p-1 text-slate-500 hover:bg-rose-950/60 hover:text-rose-300"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>

                  <div className="mt-3 space-y-1.5">
                    <div className="flex items-center justify-between text-[11px] text-slate-400">
                      <span className="inline-flex items-center gap-1.5">
                        <Layers className="h-3 w-3 text-violet-400" />
                        Steps: <strong className="text-slate-200">{g.intents_completed}/{g.intents_total}</strong>
                        {" · "}
                        Facts: <strong className="text-emerald-300">{g.facts_count}</strong>
                      </span>
                      <span className="font-mono text-[10px] text-slate-500">
                        {g.security_profile.replace("_", " ")} · {new Date(g.updated_at).toLocaleTimeString()}
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-violet-500 to-emerald-400 transition-all"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
