import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  Archive,
  Brain,
  CheckCircle2,
  Cpu,
  Download,
  FileText,
  GitBranch,
  Layers,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Shield,
  ShieldAlert,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  X,
  XCircle,
  Zap,
} from "lucide-react";
import { api } from "../api";
import type {
  BrainInfo,
  ContextPackResponse,
  CoverageRecord,
  EvalRunRecord,
  EvalSuiteRecord,
  EvolutionProposalRecord,
  EvolutionStatus,
  GauntletProbeRecord,
  LearningEpisodeRecord,
  LearningMemoryKind,
  LearningMemoryRecord,
  LearningPolicyInfo,
  LearningScope,
  LearningTrustStatus,
  NegativeLiftResponse,
  RepoInfo,
  RoutingRecommendResponse,
  RoutingStatRecord,
  SkillPatternCandidate,
  WorkLeaseRecord,
} from "../types";

interface Props {
  repos: RepoInfo[];
  brains: BrainInfo[];
  onChanged: () => void;
}

type LearningTab = "memories" | "evolution" | "routing" | "security";

function trustBadgeStyle(status: LearningTrustStatus): string {
  if (status === "trusted") return "border-emerald-600/50 bg-emerald-500/15 text-emerald-200";
  if (status === "pending") return "border-amber-500/50 bg-amber-500/15 text-amber-200";
  if (status === "quarantined") return "border-rose-600/60 bg-rose-500/20 text-rose-200";
  return "border-slate-700 bg-slate-800/80 text-slate-400";
}

function proposalStatusStyle(status: EvolutionStatus): string {
  if (status === "approved") return "border-emerald-600/50 bg-emerald-500/15 text-emerald-200";
  if (status === "pending_review") return "border-amber-500/50 bg-amber-500/15 text-amber-200";
  if (status === "rolled_back") return "border-violet-500/50 bg-violet-500/15 text-violet-200";
  return "border-rose-700/50 bg-rose-500/15 text-rose-200";
}

function kindBadgeStyle(kind: LearningMemoryKind): string {
  if (kind === "anti_pattern") return "border-rose-600/40 bg-rose-950/50 text-rose-200";
  if (kind === "fact") return "border-sky-600/40 bg-sky-950/50 text-sky-200";
  return "border-violet-600/40 bg-violet-950/50 text-violet-200";
}

function renderDiffLines(diffText: string) {
  return diffText.split("\n").map((line, idx) => {
    let cls = "text-slate-300";
    if (line.startsWith("+") && !line.startsWith("+++")) cls = "text-emerald-300 bg-emerald-950/30";
    else if (line.startsWith("-") && !line.startsWith("---")) cls = "text-rose-300 bg-rose-950/30";
    else if (line.startsWith("@@")) cls = "text-sky-300";
    return (
      <div key={idx} className={`px-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap ${cls}`}>
        {line || " "}
      </div>
    );
  });
}

export function LearningLabView({ repos, brains, onChanged }: Props) {
  const [tab, setTab] = useState<LearningTab>("memories");
  const [loading, setLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Core datasets
  const [memories, setMemories] = useState<LearningMemoryRecord[]>([]);
  const [episodes, setEpisodes] = useState<LearningEpisodeRecord[]>([]);
  const [proposals, setProposals] = useState<EvolutionProposalRecord[]>([]);
  const [suites, setSuites] = useState<EvalSuiteRecord[]>([]);
  const [routingStats, setRoutingStats] = useState<RoutingStatRecord[]>([]);
  const [pruning, setPruning] = useState<NegativeLiftResponse>({
    negative_lift_memories: [],
    underperforming_routes: [],
  });
  const [patterns, setPatterns] = useState<SkillPatternCandidate[]>([]);
  const [probes, setProbes] = useState<GauntletProbeRecord[]>([]);
  const [policy, setPolicy] = useState<LearningPolicyInfo | null>(null);
  const [coverage, setCoverage] = useState<CoverageRecord[]>([]);
  const [leases, setLeases] = useState<WorkLeaseRecord[]>([]);

  // Memories filters & add form
  const [scopeFilter, setScopeFilter] = useState<"all" | LearningScope>("all");
  const [trustFilter, setTrustFilter] = useState<"all" | LearningTrustStatus>("all");
  const [memQuery, setMemQuery] = useState("");
  const [showAddForm, setShowAddForm] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newRuleText, setNewRuleText] = useState("");
  const [newScopeType, setNewScopeType] = useState<LearningScope>("repo");
  const [newScopeId, setNewScopeId] = useState<string>("*");
  const [newKind, setNewKind] = useState<LearningMemoryKind>("lesson");
  const [newTags, setNewTags] = useState("");
  const [newTrust, setNewTrust] = useState<LearningTrustStatus>("trusted");

  // Evolution UI state
  const [proposalFilter, setProposalFilter] = useState<"all" | EvolutionStatus>("all");
  const [expandedDiffs, setExpandedDiffs] = useState<Record<string, boolean>>({});
  const [rejectFeedback, setRejectFeedback] = useState<Record<string, string>>({});
  const [auditModal, setAuditModal] = useState<{
    proposalId: string;
    bundle: Record<string, unknown>;
  } | null>(null);
  const [showDraftSkill, setShowDraftSkill] = useState(false);
  const [skillName, setSkillName] = useState("");
  const [skillCluster, setSkillCluster] = useState("backend_api");
  const [skillDesc, setSkillDesc] = useState("");
  const [skillSteps, setSkillSteps] = useState(
    "Inspect failing endpoint logs\nWrite focused pytest regression test\nRun verification before completing"
  );
  const [skillRepoId, setSkillRepoId] = useState<string>("");
  const [showNewSuite, setShowNewSuite] = useState(false);
  const [suiteName, setSuiteName] = useState("");
  const [suiteScopeId, setSuiteScopeId] = useState("*");
  const [suitePrompt, setSuitePrompt] = useState("Verify skill or playbook adherence");
  const [suiteExpected, setSuiteExpected] = useState("Verified Steps");
  const [suiteRuns, setSuiteRuns] = useState<Record<string, EvalRunRecord[]>>({});
  const [expandedSuites, setExpandedSuites] = useState<Record<string, boolean>>({});

  // Routing tester state
  const [recTask, setRecTask] = useState("Fix Python unit test regression and verify pytest passes");
  const [recRepoId, setRecRepoId] = useState<string>("");
  const [recResult, setRecResult] = useState<RoutingRecommendResponse | null>(null);

  // Security & Context Pack tester state
  const [triggerRepoName, setTriggerRepoName] = useState<string>(repos[0]?.name || "");
  const [showIncidentForm, setShowIncidentForm] = useState(false);
  const [incKind, setIncKind] = useState("canary_kill");
  const [incTitle, setIncTitle] = useState("");
  const [incDetail, setIncDetail] = useState("");
  const [incHost, setIncHost] = useState("");
  const [ctxTask, setCtxTask] = useState("Audit auth middleware and add regression coverage");
  const [ctxRepoId, setCtxRepoId] = useState<string>(repos[0]?.id || "");
  const [ctxBudget, setCtxBudget] = useState<number>(3500);
  const [ctxIncludeUntrusted, setCtxIncludeUntrusted] = useState(false);
  const [ctxResult, setCtxResult] = useState<ContextPackResponse | null>(null);

  useEffect(() => {
    if (!triggerRepoName && repos[0]?.name) setTriggerRepoName(repos[0].name);
    if (!ctxRepoId && repos[0]?.id) setCtxRepoId(repos[0].id);
  }, [repos, triggerRepoName, ctxRepoId]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [mems, eps, propsList, evSuites, rStats, prun, pats, prbs, pol, cov, lss] = await Promise.all([
        api.learningMemories({ limit: 200 }),
        api.learningEpisodes({ limit: 50 }),
        api.learningProposals({ limit: 100 }),
        api.learningEvals(),
        api.learningRoutingStats(),
        api.learningPruningCandidates().catch(() => ({
          negative_lift_memories: [],
          underperforming_routes: [],
        })),
        api.learningSkillPatterns(2).catch(() => []),
        api.learningSecurityProbes().catch(() => []),
        api.learningPolicy().catch(() => null),
        api.learningCoverage().catch(() => []),
        api.learningLeases(true).catch(() => []),
      ]);
      setMemories(mems);
      setEpisodes(eps);
      setProposals(propsList);
      setSuites(evSuites);
      setRoutingStats(rStats);
      setPruning(prun);
      setPatterns(pats);
      setProbes(prbs);
      setPolicy(pol);
      setCoverage(cov);
      setLeases(lss);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const runOp = async (key: string, fn: () => Promise<string | void>) => {
    setBusyKey(key);
    setErr(null);
    setMsg(null);
    try {
      const feedback = await fn();
      await loadAll();
      onChanged();
      if (feedback) setMsg(feedback);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyKey(null);
    }
  };

  const repoNameById = useMemo(() => {
    const map: Record<string, string> = {};
    for (const r of repos) map[r.id] = r.name;
    return map;
  }, [repos]);

  const filteredMemories = useMemo(() => {
    const q = memQuery.trim().toLowerCase();
    return memories.filter((m) => {
      if (scopeFilter !== "all" && m.scope_type !== scopeFilter) return false;
      if (trustFilter !== "all" && m.trust_status !== trustFilter) return false;
      if (q) {
        const hay = `${m.title} ${m.rule_text} ${m.scope_id} ${m.tags.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [memories, scopeFilter, trustFilter, memQuery]);

  const filteredProposals = useMemo(() => {
    return proposals.filter((p) => (proposalFilter === "all" ? true : p.status === proposalFilter));
  }, [proposals, proposalFilter]);

  const trustedCount = useMemo(() => memories.filter((m) => m.trust_status === "trusted").length, [memories]);
  const pendingProposalsCount = useMemo(
    () => proposals.filter((p) => p.status === "pending_review").length,
    [proposals]
  );

  const handleAddMemory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim() || !newRuleText.trim()) return;
    await runOp("create-memory", async () => {
      const tags = newTags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const res = await api.createLearningMemory({
        scope_type: newScopeType,
        scope_id: newScopeType === "global" ? "*" : newScopeId.trim() || "*",
        kind: newKind,
        title: newTitle.trim(),
        rule_text: newRuleText.trim(),
        tags,
        trust_status: newTrust,
      });
      setNewTitle("");
      setNewRuleText("");
      setNewTags("");
      setShowAddForm(false);
      return `Saved rule "${res.memory.title}" (${res.memory.trust_status}).`;
    });
  };

  const handleRecommendTest = async () => {
    setBusyKey("recommend-brain");
    setErr(null);
    try {
      const ids = brains.length > 0 ? brains.map((b) => b.id) : ["claude", "codex", "ollama-local"];
      const res = await api.learningRecommendBrain({
        task_text: recTask,
        repo_id: recRepoId || null,
        candidate_brain_ids: ids,
      });
      setRecResult(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyKey(null);
    }
  };

  const handleCompileContextPack = async () => {
    setBusyKey("compile-ctx");
    setErr(null);
    try {
      const res = await api.learningContextPack({
        task: ctxTask,
        repo_id: ctxRepoId || null,
        token_budget: ctxBudget,
        include_untrusted: ctxIncludeUntrusted,
      });
      setCtxResult(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyKey(null);
    }
  };

  const openAuditBundle = async (proposalId: string) => {
    setBusyKey(`audit:${proposalId}`);
    setErr(null);
    try {
      const bundle = await api.learningProposalAuditBundle(proposalId);
      setAuditModal({ proposalId, bundle });
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyKey(null);
    }
  };

  const handleDraftSkill = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!skillName.trim() || !skillDesc.trim()) return;
    const stepsList = skillSteps
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    if (stepsList.length === 0) return;
    await runOp("draft-skill", async () => {
      await api.synthesizeSkill({
        name: skillName.trim(),
        task_cluster: skillCluster.trim() || "general",
        description: skillDesc.trim(),
        steps: stepsList,
        repo_id: skillRepoId || null,
      });
      setSkillName("");
      setSkillDesc("");
      setShowDraftSkill(false);
      return `Synthesized SKILL.md proposal and queued it for review in Learning Lab & Attention Inbox.`;
    });
  };

  const handleCreateEvalSuite = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!suiteName.trim() || !suiteExpected.trim()) return;
    await runOp("create-suite", async () => {
      const created = await api.createLearningEval({
        name: suiteName.trim(),
        scope_type: suiteScopeId === "*" ? "global" : "repo",
        scope_id: suiteScopeId || "*",
        cases: [
          {
            id: "case_1",
            prompt: suitePrompt.trim() || "Verify output",
            checks: [{ type: "contains", value: suiteExpected.trim() }],
          },
        ],
      });
      setSuiteName("");
      setShowNewSuite(false);
      return `Created eval suite "${created.name}".`;
    });
  };

  const toggleSuiteRuns = async (suiteId: string) => {
    const next = !expandedSuites[suiteId];
    setExpandedSuites((prev) => ({ ...prev, [suiteId]: next }));
    if (next && !suiteRuns[suiteId]) {
      try {
        const runs = await api.learningEvalRuns(suiteId);
        setSuiteRuns((prev) => ({ ...prev, [suiteId]: runs }));
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      }
    }
  };

  const handleRecordIncident = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!incTitle.trim() || !incDetail.trim()) return;
    await runOp("record-incident", async () => {
      const res = await api.hardenSecurityIncident({
        incident_kind: incKind,
        title: incTitle.trim(),
        detail: incDetail.trim(),
        repo_id: ctxRepoId || null,
        target_host: incHost.trim() || null,
      });
      setIncTitle("");
      setIncDetail("");
      setIncHost("");
      setShowIncidentForm(false);
      if (res.classification === "benign_friction") {
        return `Classified as benign registry friction (suggested allowlist host: ${res.suggested_allowlist_host}).`;
      }
      return `Synthesized anti-pattern guardrail and Gauntlet probe ${res.probe_id || ""}.`;
    });
  };

  const downloadAuditBundle = () => {
    if (!auditModal) return;
    const blob = new Blob([JSON.stringify(auditModal.bundle, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `audit-bundle-${auditModal.proposalId}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="rounded-2xl border border-sky-800/40 bg-gradient-to-br from-slate-900/90 via-slate-900/80 to-sky-950/25 p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-base font-bold text-white">
              <Brain className="h-5 w-5 text-sky-400" />
              Learning Lab &amp; Shared Context Graph
              {pendingProposalsCount > 0 && (
                <span className="rounded-full border border-amber-500/40 bg-amber-500/20 px-2 py-0.5 font-mono text-xs text-amber-200">
                  {pendingProposalsCount} proposal(s) awaiting review
                </span>
              )}
            </div>
            <p className="mt-1 max-w-3xl text-xs text-slate-300">
              Scoped Playbook Memories, Poison-Guard Quarantine, GEPA Pareto Skill &amp; Prompt Evolution with
              Ed25519 Signed Rollback, Contextual Bandit Brain Routing ($0 local parity promotion), and Gauntlet
              Security Hardening.
            </p>
          </div>
          <button
            type="button"
            disabled={loading}
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
          >
            {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            Refresh
          </button>
        </div>

        {/* KPI strip */}
        <div className="grid grid-cols-2 gap-3 border-t border-slate-800/80 pt-3 sm:grid-cols-4">
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 px-3 py-2">
            <div className="text-[11px] text-slate-400">Memories &amp; Rules</div>
            <div className="mt-0.5 text-lg font-bold text-white">
              {memories.length}{" "}
              <span className="text-xs font-normal text-emerald-300">({trustedCount} trusted)</span>
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 px-3 py-2">
            <div className="text-[11px] text-slate-400">Evolution Proposals</div>
            <div className="mt-0.5 text-lg font-bold text-white">
              {proposals.length}{" "}
              <span className="text-xs font-normal text-amber-300">({pendingProposalsCount} pending)</span>
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 px-3 py-2">
            <div className="text-[11px] text-slate-400">Routing Contexts</div>
            <div className="mt-0.5 text-lg font-bold text-white">
              {routingStats.length}{" "}
              <span className="text-xs font-normal text-sky-300">({episodes.length} episodes)</span>
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 px-3 py-2">
            <div className="text-[11px] text-slate-400">Gauntlet Probes</div>
            <div className="mt-0.5 text-lg font-bold text-white">
              {probes.length}{" "}
              <span className="text-xs font-normal text-violet-300">({patterns.length} skill patterns)</span>
            </div>
          </div>
        </div>
      </div>

      {msg && (
        <div className="rounded-lg border border-emerald-700/60 bg-emerald-950/35 px-3 py-2 text-xs text-emerald-200">
          {msg}
        </div>
      )}
      {err && (
        <div className="rounded-lg border border-rose-700/60 bg-rose-950/35 px-3 py-2 text-xs text-rose-200">
          {err}
        </div>
      )}

      {/* Sub-navigation tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-800 pb-2 text-xs">
        {(
          [
            ["memories", "Memories & Playbooks", Brain],
            ["evolution", "Evolution & Skills", Sparkles],
            ["routing", "Routing Intelligence", Cpu],
            ["security", "Security & Context Pack", Shield],
          ] as const
        ).map(([id, label, Icon]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 font-medium transition ${
              tab === id
                ? "border-sky-500/60 bg-sky-500/15 text-sky-200"
                : "border-slate-800 bg-slate-900/60 text-slate-400 hover:text-slate-200"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
          </button>
        ))}
      </div>

      {/* TAB 1: MEMORIES & PLAYBOOKS */}
      {tab === "memories" && (
        <div className="space-y-4">
          {pruning.negative_lift_memories.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-600/50 bg-amber-950/30 p-3 text-xs">
              <div className="flex items-center gap-2 text-amber-200">
                <ShieldAlert className="h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  <strong>{pruning.negative_lift_memories.length}</strong> trusted rule(s) show negative net human
                  feedback and are flagged for retirement.
                </span>
              </div>
              <button
                type="button"
                disabled={busyKey === "retire-negative-lift"}
                onClick={() =>
                  void runOp("retire-negative-lift", async () => {
                    const ids = pruning.negative_lift_memories.map((m) => m.id);
                    const res = await api.retireLearningMemories(ids);
                    return `Retired ${res.count} negative-lift memory rule(s).`;
                  })
                }
                className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
              >
                <Archive className="h-3.5 w-3.5" />
                Retire Flagged ({pruning.negative_lift_memories.length})
              </button>
            </div>
          )}

          {/* Filter & Add bar */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
                <input
                  value={memQuery}
                  onChange={(e) => setMemQuery(e.target.value)}
                  placeholder="Search rules or tags..."
                  className="rounded-lg border border-slate-800 bg-slate-900 py-1.5 pl-8 pr-3 text-xs text-slate-200 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <select
                value={scopeFilter}
                onChange={(e) => setScopeFilter(e.target.value as "all" | LearningScope)}
                className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200"
              >
                <option value="all">All Scopes</option>
                <option value="global">Global</option>
                <option value="repo">Repo</option>
                <option value="skill">Skill</option>
                <option value="bundle">Bundle</option>
              </select>
              <select
                value={trustFilter}
                onChange={(e) => setTrustFilter(e.target.value as "all" | LearningTrustStatus)}
                className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200"
              >
                <option value="all">All Trust States</option>
                <option value="trusted">Trusted</option>
                <option value="pending">Pending</option>
                <option value="quarantined">Quarantined</option>
                <option value="retired">Retired</option>
              </select>
            </div>
            <button
              type="button"
              onClick={() => setShowAddForm((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
            >
              <Plus className="h-3.5 w-3.5" />
              {showAddForm ? "Close Form" : "Add Rule"}
            </button>
          </div>

          {/* Add rule form */}
          {showAddForm && (
            <form
              onSubmit={(e) => void handleAddMemory(e)}
              className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3 text-xs"
            >
              <div className="font-semibold text-white">Create Scoped Playbook Rule</div>
              <div className="grid gap-3 sm:grid-cols-3">
                <label className="space-y-1">
                  <span className="text-slate-400">Title</span>
                  <input
                    required
                    value={newTitle}
                    onChange={(e) => setNewTitle(e.target.value)}
                    placeholder="e.g. Run pytest in isolated tmp_path"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-slate-400">Scope Type &amp; Target</span>
                  <div className="flex gap-1.5">
                    <select
                      value={newScopeType}
                      onChange={(e) => {
                        const val = e.target.value as LearningScope;
                        setNewScopeType(val);
                        if (val === "global") setNewScopeId("*");
                        else if (val === "repo" && repos[0]) setNewScopeId(repos[0].id);
                      }}
                      className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-200"
                    >
                      <option value="repo">repo</option>
                      <option value="global">global</option>
                      <option value="skill">skill</option>
                      <option value="bundle">bundle</option>
                    </select>
                    {newScopeType === "repo" && repos.length > 0 ? (
                      <select
                        value={newScopeId}
                        onChange={(e) => setNewScopeId(e.target.value)}
                        className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-200"
                      >
                        <option value="*">* (all repos)</option>
                        {repos.map((r) => (
                          <option key={r.id} value={r.id}>
                            {r.name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        value={newScopeId}
                        onChange={(e) => setNewScopeId(e.target.value)}
                        disabled={newScopeType === "global"}
                        placeholder="*"
                        className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-200 disabled:opacity-50"
                      />
                    )}
                  </div>
                </label>
                <div className="grid grid-cols-2 gap-1.5">
                  <label className="space-y-1">
                    <span className="text-slate-400">Kind</span>
                    <select
                      value={newKind}
                      onChange={(e) => setNewKind(e.target.value as LearningMemoryKind)}
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-200"
                    >
                      <option value="lesson">lesson</option>
                      <option value="fact">fact</option>
                      <option value="anti_pattern">anti_pattern</option>
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="text-slate-400">Initial Trust</span>
                    <select
                      value={newTrust}
                      onChange={(e) => setNewTrust(e.target.value as LearningTrustStatus)}
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-200"
                    >
                      <option value="trusted">trusted</option>
                      <option value="pending">pending</option>
                    </select>
                  </label>
                </div>
              </div>
              <label className="block space-y-1">
                <span className="text-slate-400">Rule / Lesson Text (Poison-Guard checked on save)</span>
                <textarea
                  required
                  rows={2}
                  value={newRuleText}
                  onChange={(e) => setNewRuleText(e.target.value)}
                  placeholder="Describe the concrete engineering rule or anti-pattern..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                />
              </label>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <input
                  value={newTags}
                  onChange={(e) => setNewTags(e.target.value)}
                  placeholder="Tags (comma-separated, e.g. pytest, fastapi)"
                  className="min-w-[260px] rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                />
                <button
                  type="submit"
                  disabled={busyKey === "create-memory"}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  {busyKey === "create-memory" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  )}
                  Save Rule
                </button>
              </div>
            </form>
          )}

          {/* Memories list */}
          {filteredMemories.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-8 text-center text-xs text-slate-400">
              No learning memories match the current filter.
            </div>
          ) : (
            <div className="space-y-2.5">
              {filteredMemories.map((m) => {
                const netScore = m.helpful_count - m.harmful_count;
                const scopeLabel =
                  m.scope_type === "repo" && repoNameById[m.scope_id]
                    ? `repo:${repoNameById[m.scope_id]}`
                    : `${m.scope_type}:${m.scope_id}`;
                return (
                  <div
                    key={m.id}
                    className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-4 text-xs"
                  >
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${trustBadgeStyle(
                            m.trust_status
                          )}`}
                        >
                          {m.trust_status}
                        </span>
                        <span
                          className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${kindBadgeStyle(
                            m.kind
                          )}`}
                        >
                          {m.kind}
                        </span>
                        <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                          {scopeLabel}
                        </span>
                        <span className="font-semibold text-white">{m.title}</span>
                      </div>
                      <p className="text-[11px] text-slate-300 leading-relaxed">{m.rule_text}</p>
                      <div className="flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
                        <span className="font-mono text-slate-300">
                          net {netScore >= 0 ? `+${netScore}` : netScore} (+{m.helpful_count} / -{m.harmful_count})
                        </span>
                        {m.tags.map((t) => (
                          <span key={t} className="rounded bg-slate-800/90 px-1.5 py-0.5 text-slate-300">
                            #{t}
                          </span>
                        ))}
                      </div>
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        disabled={busyKey === `vote:${m.id}`}
                        onClick={() =>
                          void runOp(`vote:${m.id}`, async () => {
                            await api.voteLearningMemory(m.id, "helpful");
                            return `Upvoted rule "${m.title}".`;
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2 py-1 text-[11px] text-emerald-300 hover:bg-slate-800 disabled:opacity-45"
                        title="Helpful"
                      >
                        <ThumbsUp className="h-3 w-3" /> {m.helpful_count}
                      </button>
                      <button
                        type="button"
                        disabled={busyKey === `vote:${m.id}`}
                        onClick={() =>
                          void runOp(`vote:${m.id}`, async () => {
                            await api.voteLearningMemory(m.id, "harmful");
                            return `Downvoted rule "${m.title}".`;
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2 py-1 text-[11px] text-rose-300 hover:bg-slate-800 disabled:opacity-45"
                        title="Harmful"
                      >
                        <ThumbsDown className="h-3 w-3" /> {m.harmful_count}
                      </button>
                      {m.trust_status !== "trusted" && (
                        <button
                          type="button"
                          disabled={busyKey === `status:${m.id}`}
                          onClick={() =>
                            void runOp(`status:${m.id}`, async () => {
                              await api.setLearningMemoryStatus(m.id, "trusted");
                              return `Promoted "${m.title}" to trusted playbook.`;
                            })
                          }
                          className="rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                        >
                          Promote
                        </button>
                      )}
                      {m.trust_status !== "retired" && (
                        <button
                          type="button"
                          disabled={busyKey === `status:${m.id}`}
                          onClick={() =>
                            void runOp(`status:${m.id}`, async () => {
                              await api.setLearningMemoryStatus(m.id, "retired");
                              return `Retired rule "${m.title}".`;
                            })
                          }
                          className="rounded-lg border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-45"
                        >
                          Retire
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Recent Learning Episodes */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-semibold text-white">
                <Activity className="h-4 w-4 text-sky-400" />
                Recent Learning Episodes ({episodes.length})
              </div>
              <span className="text-[11px] text-slate-400">
                Tracks which memories were injected into runs and resulting human verdicts
              </span>
            </div>
            {episodes.length === 0 ? (
              <div className="text-slate-400">
                No episodes recorded yet. Complete Goal or Worktree runs to capture episode telemetry.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[11px]">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-1.5 pr-3">Task Signature</th>
                      <th className="py-1.5 pr-3">Repo</th>
                      <th className="py-1.5 pr-3">Outcome</th>
                      <th className="py-1.5 pr-3">Human Verdict</th>
                      <th className="py-1.5 pr-3">Injected Rules</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {episodes.slice(0, 12).map((ep) => (
                      <tr key={ep.id}>
                        <td className="max-w-xs truncate py-1.5 pr-3 text-slate-200" title={ep.task_signature}>
                          {ep.task_signature || "(unnamed task)"}
                        </td>
                        <td className="py-1.5 pr-3 text-slate-400">
                          {(ep.repo_id && repoNameById[ep.repo_id]) || ep.repo_id || "*"}
                        </td>
                        <td className="py-1.5 pr-3 font-mono text-slate-300">{ep.outcome_status}</td>
                        <td className="py-1.5 pr-3 font-mono text-emerald-300">
                          {ep.human_verdict || "—"}
                        </td>
                        <td className="py-1.5 pr-3 font-mono text-slate-400">
                          {ep.injected_memory_ids.length}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: EVOLUTION PROPOSALS, SKILL PATTERNS & EVAL SUITES */}
      {tab === "evolution" && (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1.5 text-xs">
              {(["all", "pending_review", "approved", "rejected", "rolled_back"] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setProposalFilter(st)}
                  className={`rounded-lg border px-2.5 py-1 text-[11px] ${
                    proposalFilter === st
                      ? "border-sky-500/60 bg-sky-500/15 text-sky-200"
                      : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {st}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <span className="text-[11px] text-slate-400">{suites.length} eval suite(s) tracked</span>
              <button
                type="button"
                onClick={() => setShowDraftSkill((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-violet-500"
              >
                <Plus className="h-3.5 w-3.5" />
                {showDraftSkill ? "Close Skill Form" : "Draft Skill Proposal"}
              </button>
            </div>
          </div>

          {showDraftSkill && (
            <form
              onSubmit={(e) => void handleDraftSkill(e)}
              className="rounded-xl border border-violet-700/50 bg-slate-900/85 p-4 space-y-3 text-xs"
            >
              <div className="font-semibold text-white">
                Synthesize &amp; Queue Vetted SKILL.md Proposal (Poison-Guard + Eval Suite)
              </div>
              <div className="grid gap-3 sm:grid-cols-3">
                <label className="space-y-1">
                  <span className="text-slate-400">Skill Name</span>
                  <input
                    required
                    value={skillName}
                    onChange={(e) => setSkillName(e.target.value)}
                    placeholder="e.g. fastapi-regression-guard"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-slate-400">Task Cluster</span>
                  <input
                    value={skillCluster}
                    onChange={(e) => setSkillCluster(e.target.value)}
                    placeholder="backend_api"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-slate-400">Target Repository (Optional)</span>
                  <select
                    value={skillRepoId}
                    onChange={(e) => setSkillRepoId(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                  >
                    <option value="">Global Synthesized Skills Folder</option>
                    {repos.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label className="block space-y-1">
                <span className="text-slate-400">Description</span>
                <input
                  required
                  value={skillDesc}
                  onChange={(e) => setSkillDesc(e.target.value)}
                  placeholder="When and how agents should apply this playbook..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-slate-400">Verified Steps (one per line)</span>
                <textarea
                  required
                  rows={3}
                  value={skillSteps}
                  onChange={(e) => setSkillSteps(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-[11px] text-slate-200"
                />
              </label>
              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={busyKey === "draft-skill"}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  {busyKey === "draft-skill" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  Generate Proposal &amp; Queue for Review
                </button>
              </div>
            </form>
          )}

          {filteredProposals.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-8 text-center text-xs text-slate-400">
              No evolution proposals in this state.
            </div>
          ) : (
            <div className="space-y-3">
              {filteredProposals.map((p) => {
                const pm = p.pareto_metrics || {};
                const delta = typeof pm.delta_accuracy === "number" ? pm.delta_accuracy : 0;
                const baseAcc = typeof pm.baseline_accuracy === "number" ? pm.baseline_accuracy : null;
                const candAcc = typeof pm.candidate_accuracy === "number" ? pm.candidate_accuracy : null;
                const showDiff = !!expandedDiffs[p.id];
                const fileName = p.target_path.split("/").pop() || p.target_path;
                return (
                  <div
                    key={p.id}
                    className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 text-xs space-y-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${proposalStatusStyle(
                              p.status
                            )}`}
                          >
                            {p.status}
                          </span>
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                            {p.target_kind}
                          </span>
                          <span className="font-semibold text-white">{fileName}</span>
                          <span
                            className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                              delta >= 0
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-rose-500/15 text-rose-300"
                            }`}
                          >
                            accuracy {delta >= 0 ? `+${delta.toFixed(2)}` : delta.toFixed(2)}
                            {baseAcc !== null && candAcc !== null
                              ? ` (${(baseAcc * 100).toFixed(0)}% -> ${(candAcc * 100).toFixed(0)}%)`
                              : ""}
                          </span>
                          {pm.pareto_optimal && (
                            <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] text-sky-200">
                              Pareto Optimal
                            </span>
                          )}
                        </div>
                        <div className="font-mono text-[10px] text-slate-400 truncate">{p.target_path}</div>
                        <p className="text-[11px] text-slate-300">{p.summary || "Candidate improvement"}</p>
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedDiffs((prev) => ({ ...prev, [p.id]: !prev[p.id] }))
                          }
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800"
                        >
                          <GitBranch className="h-3 w-3" />
                          {showDiff ? "Hide Diff" : "View Diff"}
                        </button>
                        {p.status === "pending_review" && (
                          <>
                            <button
                              type="button"
                              disabled={busyKey === `approve:${p.id}`}
                              onClick={() =>
                                void runOp(`approve:${p.id}`, async () => {
                                  await api.approveLearningProposal(p.id);
                                  return `Approved & applied evolution proposal ${p.id} with Ed25519 audit bundle.`;
                                })
                              }
                              className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                            >
                              <CheckCircle2 className="h-3 w-3" /> Approve &amp; Apply
                            </button>
                            <button
                              type="button"
                              disabled={busyKey === `reject:${p.id}`}
                              onClick={() =>
                                void runOp(`reject:${p.id}`, async () => {
                                  await api.rejectLearningProposal(p.id, rejectFeedback[p.id] || "");
                                  return `Rejected proposal ${p.id}.`;
                                })
                              }
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-700/60 bg-rose-950/30 px-2.5 py-1.5 text-[11px] text-rose-200 hover:bg-rose-900/40 disabled:opacity-45"
                            >
                              <XCircle className="h-3 w-3" /> Reject
                            </button>
                          </>
                        )}
                        {p.status === "approved" && (
                          <>
                            <button
                              type="button"
                              disabled={busyKey === `rollback:${p.id}`}
                              onClick={() =>
                                void runOp(`rollback:${p.id}`, async () => {
                                  await api.rollbackLearningProposal(p.id);
                                  return `Rolled back proposal ${p.id}.`;
                                })
                              }
                              className="inline-flex items-center gap-1 rounded-lg border border-amber-600/60 bg-amber-950/30 px-2.5 py-1.5 text-[11px] text-amber-200 hover:bg-amber-900/40 disabled:opacity-45"
                            >
                              <RotateCcw className="h-3 w-3" /> Rollback
                            </button>
                            {p.audit_bundle_path && (
                              <button
                                type="button"
                                disabled={busyKey === `audit:${p.id}`}
                                onClick={() => void openAuditBundle(p.id)}
                                className="inline-flex items-center gap-1 rounded-lg border border-sky-600/50 bg-sky-950/30 px-2.5 py-1.5 text-[11px] text-sky-200 hover:bg-sky-900/40 disabled:opacity-45"
                              >
                                <FileText className="h-3 w-3" /> Audit Bundle
                              </button>
                            )}
                          </>
                        )}
                      </div>
                    </div>

                    {p.status === "pending_review" && (
                      <input
                        value={rejectFeedback[p.id] || ""}
                        onChange={(e) =>
                          setRejectFeedback((prev) => ({ ...prev, [p.id]: e.target.value }))
                        }
                        placeholder="Optional rejection feedback..."
                        className="w-full rounded-lg border border-slate-800 bg-slate-950/80 px-2.5 py-1 text-[11px] text-slate-300 placeholder-slate-500"
                      />
                    )}

                    {showDiff && (
                      <div className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-950 py-2">
                        {renderDiffLines(p.diff_text || "(empty diff)")}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* Recurring Trajectory Skill Patterns */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-semibold text-white">
                <Sparkles className="h-4 w-4 text-violet-400" />
                Auto-Skill Synthesis Candidates (Recurring Patterns)
              </div>
              <span className="text-[11px] text-slate-400">
                Mined from repeated succeeded episodes &amp; trusted lessons
              </span>
            </div>
            {patterns.length === 0 ? (
              <div className="text-xs text-slate-400">
                No recurring pattern has crossed the minimum threshold yet.
              </div>
            ) : (
              <div className="grid gap-3 md:grid-cols-2">
                {patterns.map((pat) => {
                  const patKey = `synth:${pat.task_cluster}:${pat.repo_id}`;
                  return (
                    <div
                      key={patKey}
                      className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <span className="font-semibold text-white">{pat.suggested_skill_name}</span>
                          <span className="ml-2 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-sky-300">
                            {pat.task_cluster} · {pat.occurrences}x
                          </span>
                        </div>
                        <button
                          type="button"
                          disabled={busyKey === patKey}
                          onClick={() =>
                            void runOp(patKey, async () => {
                              const steps =
                                pat.supporting_lessons.length > 0
                                  ? pat.supporting_lessons.map((l) => `${l.title}: ${l.rule_text}`)
                                  : pat.sample_tasks.slice(0, 3);
                              await api.synthesizeSkill({
                                name: pat.suggested_skill_name,
                                task_cluster: pat.task_cluster,
                                description: `Automated playbook synthesized from ${pat.occurrences} ${pat.task_cluster} runs.`,
                                steps,
                                repo_id: pat.repo_id === "*" ? null : pat.repo_id,
                              });
                              return `Synthesized SKILL.md proposal for ${pat.suggested_skill_name} (queued for review).`;
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-violet-500 disabled:opacity-45"
                        >
                          <Sparkles className="h-3 w-3" /> Synthesize SKILL.md
                        </button>
                      </div>
                      <div className="text-[11px] text-slate-400">
                        Sample tasks: {pat.sample_tasks.slice(0, 2).join(" | ")}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Eval Suites & Run History */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-semibold text-white">
                <Layers className="h-4 w-4 text-sky-400" />
                Deterministic Eval Suites ({suites.length})
              </div>
              <button
                type="button"
                onClick={() => setShowNewSuite((v) => !v)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
              >
                <Plus className="h-3 w-3" />
                {showNewSuite ? "Close Suite Form" : "New Eval Suite"}
              </button>
            </div>

            {showNewSuite && (
              <form
                onSubmit={(e) => void handleCreateEvalSuite(e)}
                className="grid gap-2 rounded-lg border border-slate-800 bg-slate-950/70 p-3 sm:grid-cols-4"
              >
                <input
                  required
                  value={suiteName}
                  onChange={(e) => setSuiteName(e.target.value)}
                  placeholder="Suite name..."
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                />
                <input
                  value={suitePrompt}
                  onChange={(e) => setSuitePrompt(e.target.value)}
                  placeholder="Case prompt..."
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                />
                <input
                  required
                  value={suiteExpected}
                  onChange={(e) => setSuiteExpected(e.target.value)}
                  placeholder="Expected substring check..."
                  className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                />
                <div className="flex gap-1.5">
                  <select
                    value={suiteScopeId}
                    onChange={(e) => setSuiteScopeId(e.target.value)}
                    className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                  >
                    <option value="*">Global (*)</option>
                    {repos.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name}
                      </option>
                    ))}
                  </select>
                  <button
                    type="submit"
                    disabled={busyKey === "create-suite"}
                    className="rounded bg-emerald-600 px-2.5 py-1 font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    Save Suite
                  </button>
                </div>
              </form>
            )}

            {suites.length === 0 ? (
              <div className="text-slate-400">
                No eval suites registered yet. Create one above or synthesize a skill candidate.
              </div>
            ) : (
              <div className="space-y-2">
                {suites.map((s) => {
                  const open = !!expandedSuites[s.id];
                  const runs = suiteRuns[s.id] || [];
                  return (
                    <div
                      key={s.id}
                      className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-white">{s.name}</span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                            {s.scope_type}:{repoNameById[s.scope_id] || s.scope_id}
                          </span>
                          <span className="text-[11px] text-slate-400">{s.cases.length} case(s)</span>
                        </div>
                        <button
                          type="button"
                          onClick={() => void toggleSuiteRuns(s.id)}
                          className="rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-300 hover:bg-slate-800"
                        >
                          {open ? "Hide Runs" : "View Runs"}
                        </button>
                      </div>
                      {open && (
                        <div className="border-t border-slate-800 pt-2 text-[11px]">
                          {runs.length === 0 ? (
                            <span className="text-slate-400">No eval runs recorded for this suite yet.</span>
                          ) : (
                            <div className="flex flex-wrap gap-2">
                              {runs.slice(0, 8).map((r) => (
                                <span
                                  key={r.id}
                                  className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-200"
                                >
                                  {r.id}: acc={(r.accuracy_score * 100).toFixed(0)}% · sec=
                                  {r.security_passed ? "ok" : "fail"}
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: ROUTING INTELLIGENCE */}
      {tab === "routing" && (
        <div className="space-y-4">
          {pruning.underperforming_routes.length > 0 && (
            <div className="rounded-xl border border-rose-700/50 bg-rose-950/25 p-3 text-xs text-rose-200">
              <div className="flex items-center gap-2 font-semibold">
                <ShieldAlert className="h-4 w-4 text-rose-400" />
                {pruning.underperforming_routes.length} underperforming or incident-prone route(s) flagged
              </div>
              <div className="mt-1 text-[11px] text-rose-300/90">
                {pruning.underperforming_routes
                  .map(
                    (r) =>
                      `${r.brain_id} on ${r.task_cluster} (${(r.success_rate * 100).toFixed(0)}% success, ${r.security_incidents} incident(s))`
                  )
                  .join(" · ")}
              </div>
            </div>
          )}
          {/* Interactive Brain Recommendation Widget */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3 text-xs">
            <div className="flex items-center gap-2 font-semibold text-white">
              <Cpu className="h-4 w-4 text-sky-400" />
              Contextual Bandit Brain Recommendation Tester
            </div>
            <div className="grid gap-2 sm:grid-cols-4">
              <input
                value={recTask}
                onChange={(e) => setRecTask(e.target.value)}
                placeholder="Describe task prompt..."
                className="sm:col-span-2 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
              />
              <select
                value={recRepoId}
                onChange={(e) => setRecRepoId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
              >
                <option value="">Any / Global Scope</option>
                {repos.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={busyKey === "recommend-brain"}
                onClick={() => void handleRecommendTest()}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
              >
                {busyKey === "recommend-brain" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Zap className="h-3.5 w-3.5" />
                )}
                Recommend Brain
              </button>
            </div>

            {recResult && (
              <div className="space-y-2 border-t border-slate-800 pt-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                    cluster: {recResult.task_cluster}
                  </span>
                  <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 font-mono text-[11px] text-emerald-200">
                    winner: {recResult.recommended_brain_id || "none"}
                  </span>
                  {recResult.local_parity_promoted && (
                    <span className="rounded border border-sky-500/50 bg-sky-500/20 px-2 py-0.5 font-mono text-[11px] text-sky-200">
                      $0 Local Parity Promoted
                    </span>
                  )}
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-[11px]">
                    <thead className="border-b border-slate-800 text-slate-400">
                      <tr>
                        <th className="py-1.5 pr-3">Brain</th>
                        <th className="py-1.5 pr-3">Bandit Score</th>
                        <th className="py-1.5 pr-3">Trials</th>
                        <th className="py-1.5 pr-3">Success Rate</th>
                        <th className="py-1.5 pr-3">Avg Cost</th>
                        <th className="py-1.5 pr-3">Scope</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {recResult.rankings.map((r) => (
                        <tr key={r.brain_id}>
                          <td className="py-1.5 pr-3 font-mono text-white">
                            {r.brain_id}{" "}
                            {r.is_local && (
                              <span className="ml-1 rounded bg-emerald-950/60 px-1 text-[10px] text-emerald-300">
                                local $0
                              </span>
                            )}
                          </td>
                          <td className="py-1.5 pr-3 font-mono text-sky-300">{r.bandit_score.toFixed(3)}</td>
                          <td className="py-1.5 pr-3">{r.trials}</td>
                          <td className="py-1.5 pr-3">
                            {r.success_rate === null ? "cold start" : `${(r.success_rate * 100).toFixed(1)}%`}
                          </td>
                          <td className="py-1.5 pr-3 font-mono">${r.avg_cost_usd.toFixed(4)}</td>
                          <td className="py-1.5 pr-3 font-mono text-slate-400">{r.source_scope}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>

          {/* Observed Routing Matrix */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-3 text-xs">
            <div className="font-semibold text-white">Observed Contextual Routing Stats</div>
            {routingStats.length === 0 ? (
              <div className="text-slate-400">
                No routing outcomes recorded yet. Complete agent runs or Arena matches to populate the bandit.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[11px]">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-1.5 pr-3">Task Cluster</th>
                      <th className="py-1.5 pr-3">Brain</th>
                      <th className="py-1.5 pr-3">Repo</th>
                      <th className="py-1.5 pr-3">Trials</th>
                      <th className="py-1.5 pr-3">Success</th>
                      <th className="py-1.5 pr-3">Human (+ / -)</th>
                      <th className="py-1.5 pr-3">Incidents</th>
                      <th className="py-1.5 pr-3">Avg Cost</th>
                      <th className="py-1.5 pr-3">Avg Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {routingStats.map((s) => {
                      const sr = s.trials > 0 ? (s.successes / s.trials) * 100 : 0;
                      return (
                        <tr key={s.id}>
                          <td className="py-1.5 pr-3 font-mono text-sky-300">{s.task_cluster}</td>
                          <td className="py-1.5 pr-3 font-mono text-white">{s.brain_id}</td>
                          <td className="py-1.5 pr-3 text-slate-300">
                            {repoNameById[s.repo_id] || s.repo_id}
                          </td>
                          <td className="py-1.5 pr-3">{s.trials}</td>
                          <td className="py-1.5 pr-3">
                            <span
                              className={
                                sr >= 80 ? "text-emerald-300" : sr >= 50 ? "text-amber-300" : "text-rose-300"
                              }
                            >
                              {sr.toFixed(0)}% ({s.successes}/{s.trials})
                            </span>
                          </td>
                          <td className="py-1.5 pr-3 font-mono">
                            +{s.human_accepts} / -{s.human_rejects}
                          </td>
                          <td className="py-1.5 pr-3">
                            {s.security_incidents > 0 ? (
                              <span className="text-rose-300 font-semibold">{s.security_incidents}</span>
                            ) : (
                              <span className="text-slate-500">0</span>
                            )}
                          </td>
                          <td className="py-1.5 pr-3 font-mono">${s.avg_cost_usd.toFixed(4)}</td>
                          <td className="py-1.5 pr-3 font-mono">{s.avg_latency_s.toFixed(1)}s</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 4: SECURITY HARDENING, POLICY & CONTEXT PACK */}
      {tab === "security" && (
        <div className="space-y-4">
          {/* Policy & Graph Trigger Sweep */}
          <div className="grid gap-4 md:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2.5 text-xs">
              <div className="flex items-center gap-2 font-semibold text-white">
                <Shield className="h-4 w-4 text-emerald-400" />
                Active Learning Policy (<code>policy.yaml</code>)
              </div>
              {policy ? (
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <div className="rounded bg-slate-950/70 px-2.5 py-1.5">
                    enabled: <strong className="text-white">{String(policy.enabled)}</strong>
                  </div>
                  <div className="rounded bg-slate-950/70 px-2.5 py-1.5">
                    require_inbox_for_skills:{" "}
                    <strong className="text-white">{String(policy.require_inbox_for_skills)}</strong>
                  </div>
                  <div className="rounded bg-slate-950/70 px-2.5 py-1.5">
                    prefer_local_reflector:{" "}
                    <strong className="text-white">{String(policy.prefer_local_reflector)}</strong>
                  </div>
                  <div className="rounded bg-slate-950/70 px-2.5 py-1.5">
                    block_learning_from_quarantine:{" "}
                    <strong className="text-white">{String(policy.block_learning_from_quarantine)}</strong>
                  </div>
                  <div className="rounded bg-slate-950/70 px-2.5 py-1.5">
                    monthly_usd_cap: <strong className="text-white">${policy.monthly_usd_cap.toFixed(2)}</strong>
                  </div>
                  <div className="rounded bg-slate-950/70 px-2.5 py-1.5">
                    min_eval_delta: <strong className="text-white">{policy.min_eval_delta}</strong>
                  </div>
                </div>
              ) : (
                <div className="text-slate-400">Policy unavailable.</div>
              )}
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3 text-xs">
              <div className="flex items-center gap-2 font-semibold text-white">
                <Zap className="h-4 w-4 text-amber-400" />
                ARTEX Graph Event Trigger Sweep
              </div>
              <p className="text-[11px] text-slate-400">
                Scans Shared Graph state for uncovered critical SARIF findings or failure spikes and emits
                EventRouter notifications.
              </p>
              <div className="flex flex-wrap gap-2">
                <input
                  value={triggerRepoName}
                  onChange={(e) => setTriggerRepoName(e.target.value)}
                  placeholder="Repository name..."
                  className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
                />
                <button
                  type="button"
                  disabled={!triggerRepoName.trim() || busyKey === "graph-sweep"}
                  onClick={() =>
                    void runOp("graph-sweep", async () => {
                      const repo = repos.find((r) => r.name === triggerRepoName.trim());
                      const res = await api.evaluateGraphTriggers({
                        repo_name: triggerRepoName.trim(),
                        repo_id: repo?.id || null,
                      });
                      return `Graph sweep complete: ${res.events_emitted} event(s) emitted, ${res.tickets_issued} ticket(s) issued.`;
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 font-semibold text-white hover:bg-amber-500 disabled:opacity-45"
                >
                  <Zap className="h-3.5 w-3.5" /> Evaluate Triggers
                </button>
              </div>
            </div>
          </div>

          {/* Gauntlet Probes */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-semibold text-white">
                <ShieldAlert className="h-4 w-4 text-rose-400" />
                Auto-Synthesized Gauntlet Security Regression Probes ({probes.length})
              </div>
              <button
                type="button"
                onClick={() => setShowIncidentForm((v) => !v)}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-700/60 bg-rose-950/30 px-2.5 py-1 text-[11px] text-rose-200 hover:bg-rose-900/40"
              >
                <Plus className="h-3 w-3" />
                {showIncidentForm ? "Close Form" : "Record Security Incident"}
              </button>
            </div>

            {showIncidentForm && (
              <form
                onSubmit={(e) => void handleRecordIncident(e)}
                className="rounded-lg border border-rose-800/40 bg-slate-950/75 p-3 space-y-2.5"
              >
                <div className="grid gap-2 sm:grid-cols-3">
                  <select
                    value={incKind}
                    onChange={(e) => setIncKind(e.target.value)}
                    className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                  >
                    <option value="canary_kill">canary_kill</option>
                    <option value="mandate_violation">mandate_violation</option>
                    <option value="mcp_rug_pull">mcp_rug_pull</option>
                    <option value="egress_blocked">egress_blocked</option>
                  </select>
                  <input
                    required
                    value={incTitle}
                    onChange={(e) => setIncTitle(e.target.value)}
                    placeholder="Incident title..."
                    className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                  />
                  <input
                    value={incHost}
                    onChange={(e) => setIncHost(e.target.value)}
                    placeholder="Target host (optional, e.g. pypi.org)"
                    className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                  />
                </div>
                <div className="flex flex-wrap gap-2">
                  <input
                    required
                    value={incDetail}
                    onChange={(e) => setIncDetail(e.target.value)}
                    placeholder="Incident detail (sensitive paths automatically redacted before storing)..."
                    className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                  />
                  <button
                    type="submit"
                    disabled={busyKey === "record-incident"}
                    className="rounded bg-rose-600 px-3 py-1 font-semibold text-white hover:bg-rose-500 disabled:opacity-50"
                  >
                    Synthesize Guardrail &amp; Probe
                  </button>
                </div>
              </form>
            )}

            {probes.length === 0 ? (
              <div className="text-slate-400">
                No security incidents have triggered probe synthesis yet.
              </div>
            ) : (
              <div className="grid gap-2.5 md:grid-cols-2">
                {probes.map((pr) => (
                  <div
                    key={pr.id}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-1 text-[11px]"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-white">{pr.title}</span>
                      <span className="rounded bg-rose-950/60 px-1.5 py-0.5 font-mono text-[10px] text-rose-200">
                        {pr.incident_kind}
                      </span>
                    </div>
                    <div className="font-mono text-[10px] text-sky-300">{pr.marker}</div>
                    <div className="text-slate-300">{pr.assertion}</div>
                    <div className="text-slate-400">{pr.sanitized_summary}</div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Context Pack Preview Tester */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3 text-xs">
            <div className="font-semibold text-white">
              Compiled ARTEX Context Pack Preview (Shared by Goal Workers &amp; MCP Agents)
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={ctxTask}
                onChange={(e) => setCtxTask(e.target.value)}
                placeholder="Task description..."
                className="min-w-[240px] flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
              />
              <select
                value={ctxRepoId}
                onChange={(e) => setCtxRepoId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
              >
                <option value="">All / No Specific Repo</option>
                {repos.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
              <input
                type="number"
                min={400}
                max={16000}
                value={ctxBudget}
                onChange={(e) => setCtxBudget(Number(e.target.value) || 3500)}
                className="w-24 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 font-mono text-slate-200"
                title="Token budget"
              />
              <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-300">
                <input
                  type="checkbox"
                  checked={ctxIncludeUntrusted}
                  onChange={(e) => setCtxIncludeUntrusted(e.target.checked)}
                />
                Include untrusted
              </label>
              <button
                type="button"
                disabled={busyKey === "compile-ctx"}
                onClick={() => void handleCompileContextPack()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
              >
                {busyKey === "compile-ctx" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Brain className="h-3.5 w-3.5" />
                )}
                Compile Context Pack
              </button>
            </div>

            {ctxResult && (
              <div className="space-y-2 border-t border-slate-800 pt-3">
                <div className="flex flex-wrap gap-2 font-mono text-[10px] text-slate-300">
                  <span className="rounded bg-slate-800 px-2 py-0.5">
                    memories: {ctxResult.stats.learned_memories}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5">
                    open_findings: {ctxResult.stats.open_findings}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5">
                    trusted_facts: {ctxResult.stats.trusted_facts}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5">
                    coverage: {ctxResult.stats.coverage_records}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5">
                    active_leases: {ctxResult.stats.active_leases}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5">
                    chars: {ctxResult.stats.rendered_chars}
                  </span>
                </div>
                <pre className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-200 whitespace-pre-wrap">
                  {ctxResult.rendered_prompt || "(empty context pack)"}
                </pre>
              </div>
            )}
          </div>

          {/* ARTEX Shared-Graph State: Active Work Leases & Coverage */}
          <div className="grid gap-4 md:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2.5 text-xs">
              <div className="flex items-center gap-2 font-semibold text-white">
                <Lock className="h-4 w-4 text-amber-400" />
                Active Multi-Agent Work Leases ({leases.length})
              </div>
              {leases.length === 0 ? (
                <div className="text-slate-400">No active exclusive work leases on Shared Graph anchors.</div>
              ) : (
                <div className="space-y-1.5">
                  {leases.map((l) => (
                    <div
                      key={l.id}
                      className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-1.5 text-[11px]"
                    >
                      <div className="min-w-0 truncate">
                        <span className="font-mono text-sky-300">{l.anchor_id}</span> · owner{" "}
                        <span className="font-semibold text-white">{l.owner_agent}</span>
                      </div>
                      <button
                        type="button"
                        disabled={busyKey === `lease:${l.id}`}
                        onClick={() =>
                          void runOp(`lease:${l.id}`, async () => {
                            await api.releaseLearningLease(l.id);
                            return `Released lease ${l.anchor_id}.`;
                          })
                        }
                        className="inline-flex items-center gap-1 rounded border border-slate-700 px-2 py-0.5 text-[10px] text-slate-300 hover:bg-slate-800"
                      >
                        <Trash2 className="h-3 w-3" /> Release
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2.5 text-xs">
              <div className="flex items-center gap-2 font-semibold text-white">
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                Verified Shared-Graph Coverage ({coverage.length})
              </div>
              {coverage.length === 0 ? (
                <div className="text-slate-400">No active anchor coverage stamps recorded yet.</div>
              ) : (
                <div className="space-y-1.5 max-h-40 overflow-auto">
                  {coverage.slice(0, 12).map((c) => (
                    <div
                      key={c.id}
                      className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-1 text-[11px]"
                    >
                      <span className="truncate font-mono text-slate-200">{c.anchor_id}</span>
                      <span className="shrink-0 rounded bg-emerald-950/60 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                        {c.tool_or_agent} · {c.status}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Signed Audit Bundle Modal */}
      {auditModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4">
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <div className="text-sm font-bold text-white">
                Ed25519 Signed Audit Bundle · {auditModal.proposalId}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={downloadAuditBundle}
                  className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-sky-500"
                >
                  <Download className="h-3.5 w-3.5" /> Download JSON
                </button>
                <button
                  type="button"
                  onClick={() => setAuditModal(null)}
                  className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <pre className="flex-1 overflow-auto p-4 font-mono text-[11px] text-emerald-200">
              {JSON.stringify(auditModal.bundle, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
