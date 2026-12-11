import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Boxes,
  FolderGit2,
  Sparkles,
  Bot,
  Cpu,
  Play,
  FolderPlus,
  RefreshCw,
  Search,
  Link2,
  Save,
  Trash2,
  GitBranch,
  FileText,
  Settings,
  Activity,
  AlertTriangle,
  Bookmark,
  CheckCircle2,
  Clock,
  Network,
  Pause,
  Pencil,
  Plus,
  Power,
  Target,
  DollarSign,
  KeyRound,
  Download,
  Inbox,
  Layers,
  Radio,
  Shield,
  Brain,
} from "lucide-react";
import { api, wsUrl } from "./api";
import type {
  AssetInfo,
  AssetLinkInfo,
  BrainInfo,
  CostAnalyticsResponse,
  EnvProfileSummary,
  GoalCampaignRecord,
  GoalPlaybookRecord,
  HealthStatus,
  LicenseStatus,
  OrgPolicy,
  RepoInfo,
  RunRecord,
  ScheduleRecord,
  TemplateRecord,
} from "./types";
import { AttachModal } from "./components/AttachModal";
const AttentionInboxView = lazy(() =>
  import("./components/AttentionInboxView").then((m) => ({ default: m.AttentionInboxView }))
);
import { BootstrapModal } from "./components/BootstrapModal";
const ControlPlaneView = lazy(() =>
  import("./components/ControlPlaneView").then((m) => ({ default: m.ControlPlaneView }))
);
const GoalDetailView = lazy(() =>
  import("./components/GoalDetailView").then((m) => ({ default: m.GoalDetailView }))
);
const GoalsView = lazy(() =>
  import("./components/GoalsView").then((m) => ({ default: m.GoalsView }))
);
import { InventoryDrawerModal, tagChipStyle } from "./components/InventoryDrawerModal";
import { GitHubSkillSearchModal } from "./components/GitHubSkillSearchModal";
const LearningLabView = lazy(() =>
  import("./components/LearningLabView").then((m) => ({ default: m.LearningLabView }))
);
import { RegisterCliModal } from "./components/RegisterCliModal";
const SecurityLabView = lazy(() =>
  import("./components/SecurityLabView").then((m) => ({ default: m.SecurityLabView }))
);
const SuperAgentRouterView = lazy(() =>
  import("./components/SuperAgentRouterView").then((m) => ({ default: m.SuperAgentRouterView }))
);
const RelationshipMap = lazy(() =>
  import("./components/RelationshipMap").then((m) => ({ default: m.RelationshipMap }))
);
import { RunModal } from "./components/RunModal";
const RunDetailView = lazy(() =>
  import("./components/RunDetailView").then((m) => ({ default: m.RunDetailView }))
);
import { ScheduleModal } from "./components/ScheduleModal";
import { TemplateModal } from "./components/TemplateModal";
import { WorkspaceSetupModal } from "./components/WorkspaceSetupModal";
import { groupCatalogAssets } from "./utils/assetGrouping";

type Section =
  | "dashboard"
  | "control-plane"
  | "inbox"
  | "goals"
  | "router"
  | "security"
  | "learning"
  | "graph"
  | "repos"
  | "library"
  | "bundles"
  | "schedules"
  | "runs"
  | "settings";

type LibraryKindFilter = "all" | "skill" | "subagent" | "cli-engine" | "instruction";

export function App() {
  const [section, setSection] = useState<Section>("dashboard");
  const [routerTab, setRouterTab] = useState<"router" | "subscriptions" | "mcp_guard">("router");
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [repos, setRepos] = useState<RepoInfo[]>([]);
  const [assets, setAssets] = useState<AssetInfo[]>([]);
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [templates, setTemplates] = useState<TemplateRecord[]>([]);
  const [schedules, setSchedules] = useState<ScheduleRecord[]>([]);
  const [allLinks, setAllLinks] = useState<AssetLinkInfo[]>([]);
  const [envProfiles, setEnvProfiles] = useState<EnvProfileSummary[]>([]);
  const [brains, setBrains] = useState<BrainInfo[]>([]);
  const [goals, setGoals] = useState<GoalCampaignRecord[]>([]);
  const [goalPlaybooks, setGoalPlaybooks] = useState<GoalPlaybookRecord[]>([]);
  const [attentionCount, setAttentionCount] = useState<number>(0);
  const [learningBadgeCount, setLearningBadgeCount] = useState<number>(0);
  const [cpPendingUpgrades, setCpPendingUpgrades] = useState<number>(0);
  const [cpLowestQuotaPct, setCpLowestQuotaPct] = useState<number | null>(null);
  const [cpSoftReservePct, setCpSoftReservePct] = useState<number>(25);
  const [cpHardReservePct, setCpHardReservePct] = useState<number>(15);
  const [searchFocused, setSearchFocused] = useState(false);
  const [license, setLicense] = useState<LicenseStatus | null>(null);
  const [costs, setCosts] = useState<CostAnalyticsResponse | null>(null);
  const [licenseKeyInput, setLicenseKeyInput] = useState("");
  const [licenseFeedback, setLicenseFeedback] = useState<string | null>(null);
  const [licenseError, setLicenseError] = useState<string | null>(null);
  const [budgetInput, setBudgetInput] = useState("");
  const [budgetSavedMsg, setBudgetSavedMsg] = useState<string | null>(null);
  const [policy, setPolicy] = useState<OrgPolicy | null>(null);
  const [policyPath, setPolicyPath] = useState<string>("");
  const [blockedDomainsInput, setBlockedDomainsInput] = useState<string>("");
  const [policySavedMsg, setPolicySavedMsg] = useState<string | null>(null);
  const [selectedGoalId, setSelectedGoalId] = useState<string | null>(null);
  const [showRegisterCli, setShowRegisterCli] = useState(false);
  const [showGitHubSkillSearch, setShowGitHubSkillSearch] = useState(false);
  const [query, setQuery] = useState("");
  const [scopeFilter, setScopeFilter] = useState<"all" | "repo" | "workspace" | "global">("all");
  const [libraryKindFilter, setLibraryKindFilter] = useState<LibraryKindFilter>("all");
  const [inventoryModalCtx, setInventoryModalCtx] = useState<{
    kind: "repo" | "asset";
    id: string;
    name: string;
    tags: string[];
    customTags: string[];
  } | null>(null);
  const [bundleRepoOverrides, setBundleRepoOverrides] = useState<Record<string, string>>({});
  const [runStatusFilter, setRunStatusFilter] = useState<
    "all" | "active" | "awaiting_input" | "failed" | "succeeded"
  >("all");
  const [groupDuplicates, setGroupDuplicates] = useState(true);
  const [scanning, setScanning] = useState(false);

  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  const [selectedAssetId, setSelectedAssetId] = useState<string | null>(null);
  const [assetContent, setAssetContent] = useState<string>("");
  const [assetLinks, setAssetLinks] = useState<AssetLinkInfo[]>([]);
  const [editing, setEditing] = useState(false);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  const [attachAsset, setAttachAsset] = useState<AssetInfo | null>(null);
  const [showBootstrap, setShowBootstrap] = useState(false);
  const [workspaceModal, setWorkspaceModal] = useState<{ isFirstTime: boolean } | null>(null);
  const [onboardingPrompted, setOnboardingPrompted] = useState(false);
  const [scheduleModalCtx, setScheduleModalCtx] = useState<{
    template?: TemplateRecord | null;
  } | null>(null);
  const [templateModalCtx, setTemplateModalCtx] = useState<{
    editing?: TemplateRecord | null;
  } | null>(null);
  const [runModalCtx, setRunModalCtx] = useState<{
    asset?: AssetInfo | null;
    repoId?: string | null;
    runMode?: "direct" | "agent";
  } | null>(null);

  const refreshAll = useCallback(async () => {
    const [h, r, a, rn, tp, sc, lnk, ep, br, gl, gpb, lic, cst, pol, inb, cpOv] = await Promise.all([
      api.health(),
      api.repos(),
      api.assets(),
      api.runs(),
      api.templates(),
      api.schedules(),
      api.links(),
      api.envProfiles(),
      api.brains().catch(() => ({ brains: [], recommended_brain_id: null })),
      api.goals().catch(() => [] as GoalCampaignRecord[]),
      api.goalPlaybooks().catch(() => [] as GoalPlaybookRecord[]),
      api.license().catch(() => null),
      api.costAnalytics().catch(() => null),
      api.policy().catch(() => null),
      api.attentionInbox().catch(() => null),
      api.controlPlaneOverview().catch(() => null),
    ]);
    if (inb) {
      setAttentionCount(inb.total_decisions);
      setLearningBadgeCount(inb.counts_by_kind.learning_proposal || 0);
    }
    if (cpOv) {
      setCpPendingUpgrades(cpOv.summary?.pending_upgrades ?? 0);
      setCpLowestQuotaPct(cpOv.summary?.lowest_remaining_pct ?? null);
      setCpSoftReservePct(cpOv.state?.soft_reserve_pct ?? 25);
      setCpHardReservePct(cpOv.state?.hard_reserve_pct ?? 15);
    }
    setHealth(h);
    setRepos(r);
    setAssets(a);
    setRuns(rn);
    setTemplates(tp);
    setSchedules(sc);
    setAllLinks(lnk);
    setEnvProfiles(ep);
    setBrains(br.brains);
    setGoals(gl);
    setGoalPlaybooks(gpb);
    setLicense(lic);
    setCosts(cst);
    if (cst?.monthly_usd_budget !== undefined && cst?.monthly_usd_budget !== null) {
      setBudgetInput(String(cst.monthly_usd_budget));
    }
    if (pol) {
      setPolicy(pol.policy);
      setPolicyPath(pol.policy_path);
      setBlockedDomainsInput(pol.policy.blocked_domains.join(", "));
    }
  }, []);

  useEffect(() => {
    const applyHash = () => {
      const h = window.location.hash.replace(/^#\/?/, "");
      if (!h) return;
      const parts = h.split("/").filter(Boolean);
      const valid: Section[] = [
        "dashboard",
        "control-plane",
        "inbox",
        "goals",
        "router",
        "security",
        "learning",
        "graph",
        "repos",
        "library",
        "bundles",
        "schedules",
        "runs",
        "settings",
      ];
      const aliases: Record<string, Section> = {
        overview: "dashboard",
        "control_plane": "control-plane",
        conductor: "control-plane",
        quotas: "control-plane",
        attention: "inbox",
        skills: "library",
        subagents: "library",
        agents: "library",
        engines: "library",
        instructions: "library",
        templates: "bundles",
        "mcp-guard": "router",
        subscriptions: "router",
        "learning-lab": "learning",
        playbooks: "learning",
      };
      const rawSec = parts[0] ? aliases[parts[0]] || parts[0] : "";
      if (parts[0] === "mcp-guard") setRouterTab("mcp_guard");
      else if (parts[0] === "subscriptions") setRouterTab("subscriptions");
      if (parts[0] === "skills") setLibraryKindFilter("skill");
      else if (parts[0] === "subagents" || parts[0] === "agents") setLibraryKindFilter("subagent");
      else if (parts[0] === "engines") setLibraryKindFilter("cli-engine");
      else if (parts[0] === "instructions") setLibraryKindFilter("instruction");
      if (rawSec && valid.includes(rawSec as Section)) {
        const sec = rawSec as Section;
        setSection(sec);
        setSelectedGoalId(sec === "goals" ? parts[1] || null : null);
        setSelectedRunId(sec === "runs" ? parts[1] || null : null);
        setSelectedRepoId(sec === "repos" ? parts[1] || null : null);
      }
    };
    applyHash();
    window.addEventListener("hashchange", applyHash);
    return () => window.removeEventListener("hashchange", applyHash);
  }, []);

  useEffect(() => {
    let targetHash = `#/${section}`;
    if (section === "goals" && selectedGoalId) targetHash = `#/goals/${selectedGoalId}`;
    else if (section === "runs" && selectedRunId) targetHash = `#/runs/${selectedRunId}`;
    else if (section === "repos" && selectedRepoId) targetHash = `#/repos/${selectedRepoId}`;
    if (window.location.hash !== targetHash) {
      window.history.replaceState(null, "", targetHash);
    }
  }, [section, selectedGoalId, selectedRunId, selectedRepoId]);

  const wsDebounceRef = useRef<number | null>(null);
  useEffect(() => {
    void refreshAll();
    const ws = new WebSocket(wsUrl("/api/events"));
    ws.onmessage = (ev) => {
      let msgType = "";
      let msgStatus = "";
      try {
        const parsed = JSON.parse(ev.data as string) as { type?: string; status?: string };
        msgType = parsed.type || "";
        msgStatus = parsed.status || "";
      } catch {
        // fallback to full refresh
      }
      if (wsDebounceRef.current !== null) window.clearTimeout(wsDebounceRef.current);
      wsDebounceRef.current = window.setTimeout(() => {
        wsDebounceRef.current = null;
        if (msgStatus.startsWith("goal:")) {
          void api.goals().then(setGoals).catch(() => {});
          void api.health().then(setHealth).catch(() => {});
          void api.attentionInbox().then((ib) => {
            setAttentionCount(ib.total_decisions);
            setLearningBadgeCount(ib.counts_by_kind.learning_proposal || 0);
          }).catch(() => {});
          if (msgStatus === "goal:worker" || msgStatus === "goal:fact" || msgStatus === "goal:complete") {
            void api.runs().then(setRuns).catch(() => {});
          }
        } else if (msgType === "run_updated" && msgStatus !== "catalog_updated") {
          void api.runs().then(setRuns).catch(() => {});
          void api.health().then(setHealth).catch(() => {});
          void api.attentionInbox().then((ib) => {
            setAttentionCount(ib.total_decisions);
            setLearningBadgeCount(ib.counts_by_kind.learning_proposal || 0);
          }).catch(() => {});
        } else if (msgType === "control_plane_updated") {
          window.dispatchEvent(new CustomEvent("agent-hub:control-plane-updated"));
          void api.controlPlaneOverview().then((cpOv) => {
            setCpPendingUpgrades(cpOv.summary?.pending_upgrades ?? 0);
            setCpLowestQuotaPct(cpOv.summary?.lowest_remaining_pct ?? null);
            setCpSoftReservePct(cpOv.state?.soft_reserve_pct ?? 25);
            setCpHardReservePct(cpOv.state?.hard_reserve_pct ?? 15);
          }).catch(() => {});
          void api.attentionInbox().then((ib) => {
            setAttentionCount(ib.total_decisions);
            setLearningBadgeCount(ib.counts_by_kind.learning_proposal || 0);
          }).catch(() => {});
        } else if (msgType === "catalog_updated" || msgStatus === "catalog_updated") {
          void Promise.all([api.repos(), api.assets(), api.links()])
            .then(([r, a, lnk]) => {
              setRepos(r);
              setAssets(a);
              setAllLinks(lnk);
            })
            .catch(() => {});
        } else {
          void refreshAll();
        }
      }, 200);
    };
    return () => {
      if (wsDebounceRef.current !== null) window.clearTimeout(wsDebounceRef.current);
      ws.close();
    };
  }, [refreshAll]);

  // Automatically guide first-time users to choose folders to monitor
  useEffect(() => {
    if (health?.needs_onboarding && !onboardingPrompted) {
      setOnboardingPrompted(true);
      setWorkspaceModal({ isFirstTime: true });
    }
  }, [health?.needs_onboarding, onboardingPrompted]);

  const refreshSelectedAsset = useCallback(async (id: string) => {
    try {
      const res = await api.assetDetail(id);
      setAssetContent(res.content || "");
      setAssetLinks(res.links);
    } catch {
      setAssetContent("");
      setAssetLinks([]);
    }
  }, []);

  useEffect(() => {
    if (!selectedAssetId) return;
    setEditing(false);
    setSaveMessage(null);
    void refreshSelectedAsset(selectedAssetId);
  }, [selectedAssetId, refreshSelectedAsset]);

  const handleRescan = async () => {
    setScanning(true);
    try {
      await api.scan();
      await refreshAll();
    } finally {
      setScanning(false);
    }
  };

  const handleSaveContent = async () => {
    if (!selectedAssetId) return;
    try {
      await api.saveAssetContent(selectedAssetId, assetContent);
      setEditing(false);
      setSaveMessage("Saved and rescanned.");
      await refreshAll();
    } catch (e) {
      setSaveMessage(`Error: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleSyncLink = async (linkId: string) => {
    await api.syncLink(linkId);
    await refreshAll();
    if (selectedAssetId) {
      const res = await api.assetDetail(selectedAssetId);
      setAssetLinks(res.links);
    }
  };

  const handleDeleteLink = async (linkId: string) => {
    await api.deleteLink(linkId);
    await refreshAll();
    if (selectedAssetId) {
      const res = await api.assetDetail(selectedAssetId);
      setAssetLinks(res.links);
    }
  };

  const assetGroups = useMemo(() => groupCatalogAssets(assets, allLinks), [assets, allLinks]);
  const canonicalAssets = useMemo(() => assetGroups.map((g) => g.canonical), [assetGroups]);

  const counts = useMemo(() => {
    const byKind: Record<string, number> = { skill: 0, subagent: 0, "cli-engine": 0, instruction: 0 };
    for (const a of canonicalAssets) byKind[a.kind] = (byKind[a.kind] || 0) + 1;
    return byKind;
  }, [canonicalAssets]);

  const activeRunsCount = runs.filter(
    (r) => r.status === "running" || r.status === "queued" || r.status === "awaiting_input"
  ).length;
  const awaitingInputCount = runs.filter((r) => r.status === "awaiting_input").length;
  const filteredRuns = useMemo(() => {
    return runs.filter((r) => {
      if (runStatusFilter === "active") {
        if (r.status !== "running" && r.status !== "queued" && r.status !== "awaiting_input") return false;
      } else if (runStatusFilter === "awaiting_input") {
        if (r.status !== "awaiting_input") return false;
      } else if (runStatusFilter === "failed") {
        if (r.status !== "failed" && r.status !== "cancelled") return false;
      } else if (runStatusFilter === "succeeded") {
        if (r.status !== "succeeded") return false;
      }
      if (query.trim()) {
        const q = query.toLowerCase();
        return (
          r.asset_name.toLowerCase().includes(q) ||
          r.target_path.toLowerCase().includes(q) ||
          r.id.toLowerCase().includes(q) ||
          (r.runner_cli || "").toLowerCase().includes(q)
        );
      }
      return true;
    });
  }, [runs, runStatusFilter, query]);

  const filteredCatalogItems = useMemo(() => {
    const isGroupableTab = section === "library";
    const sourceGroups =
      isGroupableTab && groupDuplicates
        ? assetGroups
        : assets.map((a) => ({ canonical: a, installations: [] as AssetInfo[], scopes: [a.scope] }));

    return sourceGroups.filter((g) => {
      const a = g.canonical;
      if (libraryKindFilter !== "all" && a.kind !== libraryKindFilter) {
        return false;
      }
      if (isGroupableTab && scopeFilter !== "all") {
        if (!g.scopes.includes(scopeFilter)) return false;
      }
      if (query.trim()) {
        const q = query.toLowerCase();
        return (
          a.name.toLowerCase().includes(q) ||
          a.description.toLowerCase().includes(q) ||
          (a.repo_name || "").toLowerCase().includes(q) ||
          a.path.toLowerCase().includes(q) ||
          g.installations.some((inst) => (inst.repo_name || inst.path).toLowerCase().includes(q))
        );
      }
      return true;
    });
  }, [assetGroups, assets, section, query, scopeFilter, groupDuplicates, libraryKindFilter]);

  const selectedGroup = useMemo(() => {
    if (!selectedAssetId) return null;
    return (
      assetGroups.find(
        (g) => g.canonical.id === selectedAssetId || g.installations.some((i) => i.id === selectedAssetId)
      ) || null
    );
  }, [assetGroups, selectedAssetId]);

  const filteredRepos = useMemo(() => {
    if (!query.trim()) return repos;
    const q = query.toLowerCase();
    return repos.filter(
      (r) =>
        r.name.toLowerCase().includes(q) ||
        (r.readme_excerpt || "").toLowerCase().includes(q) ||
        r.stack.some((s) => s.toLowerCase().includes(q)) ||
        (r.tags || []).some((t) => t.toLowerCase().includes(q))
    );
  }, [repos, query]);

  const selectedAsset = useMemo(
    () => assets.find((a) => a.id === selectedAssetId) || null,
    [assets, selectedAssetId]
  );

  const selectedRepo = useMemo(
    () => repos.find((r) => r.id === selectedRepoId) || null,
    [repos, selectedRepoId]
  );

  const totalLibraryCount = counts.skill + counts.subagent + counts["cli-engine"] + counts.instruction;

  const navGroups: {
    group: string;
    items: { id: Section; label: string; icon: typeof Boxes; count?: number }[];
  }[] = [
    {
      group: "Operate",
      items: [
        { id: "dashboard", label: "Overview", icon: Boxes },
        { id: "inbox", label: "Attention Inbox", icon: Inbox, count: attentionCount },
        { id: "control-plane", label: "Control Plane", icon: Cpu, count: cpPendingUpgrades || undefined },
        { id: "goals", label: "Goals", icon: Target, count: goals.length },
      ],
    },
    {
      group: "Workspace",
      items: [
        { id: "repos", label: "Repositories", icon: FolderGit2, count: repos.length },
        { id: "library", label: "Library", icon: Layers, count: totalLibraryCount },
        { id: "bundles", label: "Agent Bundles", icon: Bookmark, count: templates.length },
        { id: "graph", label: "Relationship Map", icon: Network },
      ],
    },
    {
      group: "Safety & Learning",
      items: [
        { id: "security", label: "Security Lab", icon: Shield },
        { id: "learning", label: "Learning Lab", icon: Brain, count: learningBadgeCount || undefined },
        { id: "router", label: "Event Router", icon: Radio },
      ],
    },
    {
      group: "Runtime",
      items: [
        { id: "runs", label: "Runs", icon: Activity, count: activeRunsCount || runs.length },
        { id: "schedules", label: "Schedules", icon: Clock, count: schedules.filter((s) => s.enabled).length },
        { id: "settings", label: "Runners & Config", icon: Settings },
      ],
    },
  ];

  const globalSearchMatches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return { repos: [] as RepoInfo[], assets: [] as AssetInfo[], goals: [] as GoalCampaignRecord[], runs: [] as RunRecord[] };
    return {
      repos: repos.filter((r) => r.name.toLowerCase().includes(q) || r.path.toLowerCase().includes(q)).slice(0, 4),
      assets: canonicalAssets
        .filter((a) => a.name.toLowerCase().includes(q) || (a.description || "").toLowerCase().includes(q))
        .slice(0, 5),
      goals: goals
        .filter((g) => g.title.toLowerCase().includes(q) || g.goal_prompt.toLowerCase().includes(q))
        .slice(0, 4),
      runs: runs
        .filter((rn) => (rn.asset_name || "").toLowerCase().includes(q) || rn.id.toLowerCase().includes(q))
        .slice(0, 3),
    };
  }, [query, repos, canonicalAssets, goals, runs]);

  const hasGlobalMatches =
    globalSearchMatches.repos.length > 0 ||
    globalSearchMatches.assets.length > 0 ||
    globalSearchMatches.goals.length > 0 ||
    globalSearchMatches.runs.length > 0;

  const isCatalogSection = section === "library";

  return (
    <div className="flex min-h-screen bg-slate-950 text-slate-100">
      {/* Sidebar */}
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-800/80 bg-slate-900/50">
        <div className="flex items-center gap-2.5 border-b border-slate-800 px-4 py-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/20 text-sky-400">
            <Boxes className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-white">Agent Hub</div>
            <div className="text-[11px] text-slate-400">v{health?.version || "0.2.0"} · Local</div>
          </div>
        </div>

        <nav className="flex-1 space-y-3 overflow-y-auto p-3">
          {navGroups.map((grp) => (
            <div key={grp.group} className="space-y-0.5">
              <div className="px-3 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                {grp.group}
              </div>
              {grp.items.map((item) => {
                const Icon = item.icon;
                const active = section === item.id;
                return (
                  <button
                    key={item.id}
                    onClick={() => {
                      setSection(item.id);
                      setSelectedRunId(null);
                      setSelectedRepoId(null);
                      if (item.id === "goals") setSelectedGoalId(null);
                      window.history.replaceState(null, "", `#/${item.id}`);
                    }}
                    className={`flex w-full items-center justify-between rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                      active
                        ? "bg-sky-500/15 text-sky-200"
                        : "text-slate-400 hover:bg-slate-800/60 hover:text-slate-200"
                    }`}
                  >
                    <span className="flex items-center gap-2.5">
                      <Icon className="h-4 w-4" />
                      {item.label}
                    </span>
                    {item.count !== undefined && (
                      <span
                        className={`rounded-full px-1.5 py-0.5 text-[10px] ${
                          (item.id === "inbox" || item.id === "control-plane") && (item.count || 0) > 0
                            ? "bg-amber-500/25 text-amber-200 font-semibold"
                            : item.id === "learning" && (item.count || 0) > 0
                            ? "bg-sky-500/20 text-sky-200 font-semibold"
                            : item.id === "router" && (item.count || 0) > 0
                            ? "bg-violet-500/25 text-violet-200 font-semibold"
                            : item.id === "runs" && awaitingInputCount > 0
                            ? "bg-violet-500/25 text-violet-200"
                            : item.id === "runs" && activeRunsCount > 0
                            ? "bg-emerald-500/20 text-emerald-300"
                            : "bg-slate-800 text-slate-400"
                        }`}
                      >
                        {item.count}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>

        <div className="border-t border-slate-800 p-3 text-[11px] text-slate-500 space-y-1">
          {cpLowestQuotaPct !== null && (
            <button
              type="button"
              onClick={() => {
                setSection("control-plane");
                setSelectedRunId(null);
                setSelectedRepoId(null);
                window.history.replaceState(null, "", "#/control-plane");
              }}
              className="flex w-full items-center justify-between rounded px-1 py-0.5 text-left hover:bg-slate-800/70"
              title="Open Control Plane LLM Quota Governor"
            >
              <span>LLM Quota</span>
              <span
                className={
                  cpLowestQuotaPct <= cpHardReservePct
                    ? "font-semibold text-rose-400"
                    : cpLowestQuotaPct <= cpSoftReservePct
                    ? "font-semibold text-amber-300"
                    : "text-emerald-400"
                }
              >
                {Math.round(cpLowestQuotaPct)}% min
              </span>
            </button>
          )}
          <div className="flex items-center justify-between px-1">
            <span>Langfuse</span>
            <span className={health?.langfuse_reachable ? "text-emerald-400" : "text-slate-500"}>
              {health?.langfuse_reachable ? "Connected" : "Offline"}
            </span>
          </div>
          <div className="flex items-center justify-between px-1">
            <span>CLIs ready</span>
            <span className="text-slate-300">
              {health ? health.runners.filter((r) => r.available).length : 0}
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex flex-1 flex-col min-w-0">
        {/* Topbar */}
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 bg-slate-900/30 px-6 py-3">
          <div className="relative w-full max-w-md">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
            <input
              value={query}
              onFocus={() => setSearchFocused(true)}
              onBlur={() => window.setTimeout(() => setSearchFocused(false), 180)}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  setSearchFocused(false);
                  setQuery("");
                }
              }}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search repos, skills, subagents, CLI engines, goals, runs..."
              className="w-full rounded-lg border border-slate-800 bg-slate-950 py-1.5 pl-9 pr-3 text-xs text-slate-200 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
            />
            {searchFocused && query.trim().length > 0 && section !== "library" && section !== "repos" && (
              <div className="absolute left-0 right-0 top-10 z-40 max-h-80 overflow-y-auto rounded-xl border border-slate-700 bg-slate-900/95 p-2 shadow-2xl backdrop-blur">
                {!hasGlobalMatches ? (
                  <div className="px-2 py-3 text-center text-xs text-slate-500">
                    No matching repos, assets, goals, or runs for "{query.trim()}".
                  </div>
                ) : (
                  <div className="space-y-2 text-xs">
                    {globalSearchMatches.repos.length > 0 && (
                      <div>
                        <div className="px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-500">Repositories</div>
                        {globalSearchMatches.repos.map((r) => (
                          <button
                            key={r.id}
                            type="button"
                            onMouseDown={() => {
                              setSelectedRepoId(r.id);
                              setSelectedRunId(null);
                              setSection("repos");
                              setSearchFocused(false);
                            }}
                            className="flex w-full items-center justify-between rounded-md px-2 py-1 text-left text-slate-200 hover:bg-slate-800"
                          >
                            <span className="truncate font-medium">{r.name}</span>
                            <span className="text-[10px] text-slate-500">{r.git_branch || "repo"}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {globalSearchMatches.assets.length > 0 && (
                      <div>
                        <div className="px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-500">Library</div>
                        {globalSearchMatches.assets.map((a) => (
                          <button
                            key={a.id}
                            type="button"
                            onMouseDown={() => {
                              setSelectedAssetId(a.id);
                              setLibraryKindFilter(a.kind);
                              setSelectedRunId(null);
                              setSection("library");
                              setSearchFocused(false);
                            }}
                            className="flex w-full items-center justify-between rounded-md px-2 py-1 text-left text-slate-200 hover:bg-slate-800"
                          >
                            <span className="truncate font-medium">{a.name}</span>
                            <span className="text-[10px] text-sky-400">{a.kind}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {globalSearchMatches.goals.length > 0 && (
                      <div>
                        <div className="px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-500">Goals</div>
                        {globalSearchMatches.goals.map((g) => (
                          <button
                            key={g.id}
                            type="button"
                            onMouseDown={() => {
                              setSelectedGoalId(g.id);
                              setSelectedRunId(null);
                              setSection("goals");
                              setSearchFocused(false);
                            }}
                            className="flex w-full items-center justify-between rounded-md px-2 py-1 text-left text-slate-200 hover:bg-slate-800"
                          >
                            <span className="truncate font-medium">{g.title}</span>
                            <span className="text-[10px] text-emerald-400">{g.status}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {globalSearchMatches.runs.length > 0 && (
                      <div>
                        <div className="px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-500">Runs</div>
                        {globalSearchMatches.runs.map((rn) => (
                          <button
                            key={rn.id}
                            type="button"
                            onMouseDown={() => {
                              setSelectedRunId(rn.id);
                              setSection("runs");
                              setSearchFocused(false);
                            }}
                            className="flex w-full items-center justify-between rounded-md px-2 py-1 text-left text-slate-200 hover:bg-slate-800"
                          >
                            <span className="truncate font-medium">{rn.asset_name || rn.id}</span>
                            <span className="text-[10px] text-slate-400">{rn.status}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={handleRescan}
              disabled={scanning}
              className="flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${scanning ? "animate-spin" : ""}`} />
              Rescan
            </button>
            <button
              onClick={() => setShowBootstrap(true)}
              className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              <FolderPlus className="h-3.5 w-3.5 text-sky-400" />
              New Repo
            </button>
            <button
              onClick={() => setRunModalCtx({})}
              className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
            >
              <Play className="h-3.5 w-3.5" />
              Run Anything
            </button>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto p-6">
          <Suspense
            fallback={
              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-xs text-slate-400">
                Loading view...
              </div>
            }
          >
          {/* Selected Run Detail overrides section */}
          {selectedRunId ? (
            <RunDetailView
              key={selectedRunId}
              runId={selectedRunId}
              langfuseReachable={Boolean(health?.langfuse_reachable)}
              onBack={() => setSelectedRunId(null)}
              onUpdated={refreshAll}
            />
          ) : section === "dashboard" ? (
            <div className="space-y-6">
              {(health?.needs_onboarding || repos.length === 0) && (
                <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-sky-500/40 bg-sky-950/25 p-5">
                  <div className="space-y-1 max-w-2xl">
                    <div className="flex items-center gap-2 text-sm font-semibold text-white">
                      <Sparkles className="h-4 w-4 text-sky-400" />
                      Welcome to Agent Hub — Add Folders to Monitor
                    </div>
                    <p className="text-xs text-slate-300">
                      Add one or more local workspace folders (for example <code className="font-mono text-sky-300">~/projects</code>,{" "}
                      <code className="font-mono text-sky-300">~/work</code>, or a shared skills directory). Agent Hub will automatically
                      discover Git repositories, <code className="font-mono">SKILL.md</code> skills, subagents, instructions, and CLI engines across all of them.
                    </p>
                  </div>
                  <button
                    onClick={() => setWorkspaceModal({ isFirstTime: Boolean(health?.needs_onboarding) })}
                    className="flex shrink-0 items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500"
                  >
                    <FolderPlus className="h-4 w-4" /> Add Monitored Folders
                  </button>
                </div>
              )}
              <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                {[
                  { label: "Repositories", value: repos.length, icon: FolderGit2, color: "text-sky-400", onClick: () => setSection("repos") },
                  { label: "Skills (SKILL.md)", value: counts.skill, icon: Sparkles, color: "text-amber-400", onClick: () => { setLibraryKindFilter("skill"); setSection("library"); } },
                  { label: "Agents", value: counts.subagent + counts["cli-engine"], icon: Bot, color: "text-violet-400", onClick: () => { setLibraryKindFilter("subagent"); setSection("library"); } },
                  { label: "CLI Engines", value: counts["cli-engine"], icon: Cpu, color: "text-emerald-400", onClick: () => { setLibraryKindFilter("cli-engine"); setSection("library"); } },
                ].map((c) => {
                  const Icon = c.icon;
                  return (
                    <button
                      key={c.label}
                      onClick={c.onClick}
                      className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-left hover:border-slate-700 transition"
                    >
                      <div>
                        <div className="text-xs text-slate-400">{c.label}</div>
                        <div className="mt-1 text-2xl font-bold text-white">{c.value}</div>
                      </div>
                      <Icon className={`h-7 w-7 ${c.color}`} />
                    </button>
                  );
                })}
              </div>

              {/* Cost, Tokens & Local-Model Savings Strip */}
              {costs && (
                <div className="rounded-xl border border-slate-800 bg-slate-900/45 p-4">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-xs font-semibold text-white">
                      <DollarSign className="h-4 w-4 text-emerald-400" />
                      Cost, Token Usage &amp; Local-Model Savings
                      {license?.is_pro && (
                        <span className="rounded-full bg-violet-500/20 px-2 py-0.5 text-[10px] font-medium text-violet-200">
                          {license.plan_label}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2 text-[11px]">
                      <a
                        href="/api/analytics/costs/export.csv"
                        download="agent-hub-costs.csv"
                        className="inline-flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-slate-300 hover:bg-slate-800"
                      >
                        <Download className="h-3 w-3" /> Export CSV
                      </a>
                      <button
                        type="button"
                        onClick={() => setSection("settings")}
                        className="text-sky-400 hover:underline"
                      >
                        Budget &amp; Plan
                      </button>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                    <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 p-3">
                      <div className="text-[11px] text-slate-400">This Month Spend</div>
                      <div className="mt-0.5 text-lg font-bold text-white">
                        ${costs.month_cost_usd.toFixed(2)}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        All-time: ${costs.total_cost_usd.toFixed(2)}
                      </div>
                    </div>
                    <div className="rounded-lg border border-emerald-900/50 bg-emerald-950/20 p-3">
                      <div className="text-[11px] text-emerald-300/90">Saved via Local Models</div>
                      <div className="mt-0.5 text-lg font-bold text-emerald-300">
                        ${costs.estimated_saved_usd.toFixed(2)}
                      </div>
                      <div className="text-[10px] text-emerald-400/75">
                        {costs.local_tokens.toLocaleString()} local tok ($0 API cost)
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 p-3">
                      <div className="text-[11px] text-slate-400">Total Tokens</div>
                      <div className="mt-0.5 text-lg font-bold text-sky-300">
                        {costs.total_tokens.toLocaleString()}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        {costs.runs_counted} run(s) · {costs.goals_counted} goal(s)
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 p-3">
                      <div className="text-[11px] text-slate-400">Monthly USD Cap</div>
                      <div className="mt-0.5 text-lg font-bold text-white">
                        {costs.monthly_usd_budget ? `$${costs.monthly_usd_budget.toFixed(0)}` : "No cap"}
                      </div>
                      {costs.budget_used_pct !== null ? (
                        <div className="mt-1">
                          <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                            <div
                              className={`h-full rounded-full ${
                                costs.budget_used_pct >= 90
                                  ? "bg-rose-500"
                                  : costs.budget_used_pct >= 70
                                  ? "bg-amber-400"
                                  : "bg-emerald-400"
                              }`}
                              style={{ width: `${Math.min(100, costs.budget_used_pct)}%` }}
                            />
                          </div>
                          <div className="mt-0.5 text-[10px] text-slate-400">
                            {costs.budget_used_pct.toFixed(1)}% used
                          </div>
                        </div>
                      ) : (
                        <div className="text-[10px] text-slate-500">Configure in Runners &amp; Config</div>
                      )}
                    </div>
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                {/* Recent Runs */}
                <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
                  <div className="mb-3 flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-white">Recent Runs</h3>
                    <button onClick={() => setSection("runs")} className="text-xs text-sky-400 hover:underline">
                      View all
                    </button>
                  </div>
                  <div className="space-y-2">
                    {runs.slice(0, 6).map((r) => (
                      <button
                        key={r.id}
                        onClick={() => setSelectedRunId(r.id)}
                        className="flex w-full items-center justify-between rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-left text-xs hover:border-slate-700"
                      >
                        <div>
                          <div className="font-medium text-slate-200">{r.asset_name}</div>
                          <div className="font-mono text-[11px] text-slate-500">{r.target_path}</div>
                        </div>
                        <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                          {r.status}
                        </span>
                      </button>
                    ))}
                    {runs.length === 0 && (
                      <p className="text-xs text-slate-500">
                        No runs yet. Click <strong>Run Anything</strong> to execute a skill, subagent, or engine.
                      </p>
                    )}
                  </div>
                </div>

                {/* Detected Coding CLIs */}
                <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
                  <h3 className="mb-3 text-sm font-semibold text-white">Detected Agent Runtimes</h3>
                  <div className="space-y-2">
                    {(health?.runners || []).map((r) => (
                      <div
                        key={r.id}
                        className="flex items-center justify-between rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-xs"
                      >
                        <div>
                          <div className="font-medium text-slate-200">{r.name}</div>
                          <div className="font-mono text-[11px] text-slate-500">
                            {r.executable || "Not found on PATH"}
                          </div>
                        </div>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] ${
                            r.available
                              ? "bg-emerald-500/15 text-emerald-300"
                              : "bg-slate-800 text-slate-500"
                          }`}
                        >
                          {r.available ? "Ready" : "Unavailable"}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          ) : section === "inbox" ? (
            <AttentionInboxView
              onOpenGoal={(goalId) => {
                setSelectedGoalId(goalId);
                setSection("goals");
              }}
              onOpenRun={(runId) => {
                setSelectedRunId(runId);
                setSection("runs");
              }}
              onOpenSecurity={() => setSection("security")}
              onOpenRouter={(tab) => {
                if (tab) setRouterTab(tab);
                setSection("router");
              }}
              onOpenLearning={() => setSection("learning")}
              onOpenControlPlane={() => setSection("control-plane")}
              onChanged={() => void refreshAll()}
            />
          ) : section === "router" ? (
            <SuperAgentRouterView
              repos={repos}
              runs={runs}
              goals={goals}
              initialTab={routerTab}
              onOpenInbox={() => setSection("inbox")}
              onOpenGoal={(goalId) => {
                setSelectedGoalId(goalId);
                setSection("goals");
              }}
              onOpenRun={(runId) => {
                setSelectedRunId(runId);
                setSection("runs");
              }}
              onRefreshGlobal={() => void refreshAll()}
            />
          ) : section === "security" ? (
            <SecurityLabView
              repos={repos}
              brains={brains}
              assets={canonicalAssets}
              onOpenGoal={(goalId) => {
                setSelectedGoalId(goalId);
                setSection("goals");
              }}
              onOpenRun={(runId) => {
                setSelectedRunId(runId);
                setSection("runs");
              }}
              onCatalogUpdated={() => void refreshAll()}
            />
          ) : section === "control-plane" ? (
            <ControlPlaneView
              onOpenGoal={(goalId) => {
                setSelectedGoalId(goalId);
                setSection("goals");
              }}
              onChanged={() => void refreshAll()}
            />
          ) : section === "learning" ? (
            <LearningLabView
              repos={repos}
              brains={brains}
              onChanged={() => void refreshAll()}
            />
          ) : section === "graph" ? (
            <Suspense
              fallback={
                <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-xs text-slate-400">
                  Loading Relationship Map...
                </div>
              }
            >
              <RelationshipMap
                repos={repos}
                assets={assets}
                links={allLinks}
                schedules={schedules}
                runs={runs}
                runners={health?.runners || []}
                onOpenRepo={(repoId) => {
                  setSelectedRepoId(repoId);
                  setSection("repos");
                }}
                onOpenAsset={(asset) => {
                  setSelectedAssetId(asset.id);
                  setLibraryKindFilter(asset.kind);
                  setSection("library");
                }}
                onRunAsset={(asset) => setRunModalCtx({ asset })}
                onAttachAsset={(asset) => setAttachAsset(asset)}
              />
            </Suspense>
          ) : section === "goals" ? (
            selectedGoalId ? (
              <GoalDetailView
                goalId={selectedGoalId}
                onBack={() => {
                  setSelectedGoalId(null);
                  void refreshAll();
                }}
                onSelectGoal={(gid) => setSelectedGoalId(gid)}
                onOpenRun={(runId) => {
                  setSelectedRunId(runId);
                  setSection("runs");
                }}
              />
            ) : (
              <GoalsView
                brains={brains}
                envProfiles={envProfiles}
                goals={goals}
                repos={repos}
                playbooks={goalPlaybooks}
                onRefresh={() => void refreshAll()}
                onSelectGoal={(gid) => setSelectedGoalId(gid)}
              />
            )
          ) : section === "repos" ? (
            selectedRepo ? (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4">
                  <div>
                    <button
                      onClick={() => setSelectedRepoId(null)}
                      className="mb-1 text-xs text-sky-400 hover:underline"
                    >
                      ← Back to all repositories
                    </button>
                    <h2 className="text-lg font-bold text-white">{selectedRepo.name}</h2>
                    <p className="font-mono text-xs text-slate-400">{selectedRepo.path}</p>
                  </div>
                  <button
                    onClick={() => setRunModalCtx({ repoId: selectedRepo.id })}
                    className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                  >
                    <Play className="h-3.5 w-3.5" /> Run Agent on Repo
                  </button>
                </div>

                {(() => {
                  const repoAssets = assets.filter((a) => a.repo_id === selectedRepo.id);
                  const definedLocal = repoAssets.filter((a) => !a.symlink_target && !a.link_source_path);
                  const attachedLocal = repoAssets.filter((a) => Boolean(a.symlink_target || a.link_source_path));
                  const inheritedGlobal = canonicalAssets.filter(
                    (a) =>
                      (a.scope === "global" || a.scope === "workspace") &&
                      (a.kind === "skill" || a.kind === "subagent") &&
                      !repoAssets.some((ra) => ra.name === a.name && ra.kind === a.kind)
                  );

                  const renderRow = (a: AssetInfo, readonlyInherited = false) => (
                    <div
                      key={a.id}
                      className="flex items-center justify-between gap-4 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2.5 text-xs"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-slate-100">{a.name}</span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                            {a.kind}
                          </span>
                          {readonlyInherited && (
                            <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                              {a.scope}
                            </span>
                          )}
                          {a.symlink_target && (
                            <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                              symlink
                            </span>
                          )}
                          {a.link_source_path && !a.symlink_target && (
                            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                              copied
                            </span>
                          )}
                          {a.drift_status === "source_updated" && (
                            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                              source updated
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-[11px] text-slate-400">{a.description}</p>
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5">
                        {a.link_id && a.drift_status === "source_updated" && (
                          <button
                            onClick={() => void handleSyncLink(a.link_id!)}
                            className="rounded border border-amber-600 px-2 py-1 text-[11px] text-amber-300 hover:bg-amber-950"
                          >
                            Pull Update
                          </button>
                        )}
                        {!readonlyInherited && (a.kind === "skill" || a.kind === "subagent") && (
                          <button
                            onClick={() => setAttachAsset(a)}
                            className="rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                          >
                            Share
                          </button>
                        )}
                        {a.kind !== "instruction" && (
                          <button
                            onClick={() => setRunModalCtx({ asset: a, repoId: selectedRepo.id })}
                            className="rounded bg-emerald-600/90 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
                          >
                            Run
                          </button>
                        )}
                      </div>
                    </div>
                  );

                  return (
                    <>
                      <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
                        <h3 className="mb-3 text-sm font-semibold text-white">
                          Assets in {selectedRepo.name}
                        </h3>
                        <div className="space-y-4">
                          <div>
                            <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                              Defined in this repo ({definedLocal.length})
                            </div>
                            <div className="space-y-2">
                              {definedLocal.map((a) => renderRow(a))}
                              {definedLocal.length === 0 && (
                                <p className="text-xs text-slate-500">
                                  No canonical assets defined locally in this repository.
                                </p>
                              )}
                            </div>
                          </div>

                          {attachedLocal.length > 0 && (
                            <div>
                              <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-sky-400">
                                Attached from other repos ({attachedLocal.length})
                              </div>
                              <div className="space-y-2">
                                {attachedLocal.map((a) => renderRow(a))}
                              </div>
                            </div>
                          )}
                        </div>
                      </div>

                      {inheritedGlobal.length > 0 && (
                        <div className="rounded-xl border border-slate-800/80 bg-slate-900/25 p-4">
                          <div className="mb-2 flex items-center justify-between">
                            <h3 className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
                              Inherited from Workspace &amp; Global ({inheritedGlobal.length})
                            </h3>
                            <span className="text-[11px] text-slate-500">
                              Available automatically to coding agents in this repo
                            </span>
                          </div>
                          <div className="space-y-2">
                            {inheritedGlobal.map((a) => renderRow(a, true))}
                          </div>
                        </div>
                      )}
                    </>
                  );
                })()}
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                {filteredRepos.map((r) => (
                  <div
                    key={r.id}
                    onClick={() => setSelectedRepoId(r.id)}
                    className="cursor-pointer rounded-xl border border-slate-800 bg-slate-900/50 p-4 transition hover:border-sky-500/50"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="text-sm font-semibold text-white">{r.name}</h3>
                      {r.is_git && (
                        <span className="flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                          <GitBranch className="h-3 w-3" />
                          {r.git_branch || "HEAD"}
                          {r.git_dirty ? "*" : ""}
                        </span>
                      )}
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-xs text-slate-400">
                      {r.readme_excerpt || r.path}
                    </p>
                    <div className="mt-3 flex flex-wrap gap-1">
                      {(r.tags && r.tags.length > 0 ? r.tags.slice(0, 6) : r.stack).map((t) => (
                        <span
                          key={t}
                          className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                            t.includes(":")
                              ? tagChipStyle(t)
                              : "border-slate-700/60 bg-slate-800/80 text-slate-300"
                          }`}
                        >
                          {t}
                        </span>
                      ))}
                      {r.tags && r.tags.length > 6 && (
                        <span className="rounded bg-slate-800/70 px-1.5 py-0.5 text-[10px] text-slate-400">
                          +{r.tags.length - 6}
                        </span>
                      )}
                    </div>
                    <div className="mt-3 flex items-center justify-between border-t border-slate-800/80 pt-2.5 text-[11px] text-slate-400">
                      <div className="flex items-center gap-2">
                        <span>
                          Skills: <strong className="text-slate-200">{r.asset_counts.skill || 0}</strong> · Engines:{" "}
                          <strong className="text-slate-200">{r.asset_counts["cli-engine"] || 0}</strong>
                        </span>
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            setInventoryModalCtx({
                              kind: "repo",
                              id: r.id,
                              name: r.name,
                              tags: r.tags || [],
                              customTags: r.custom_tags || [],
                            });
                          }}
                          className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] text-sky-300 hover:bg-sky-500/20"
                          title="Inspect SBOM dependencies & edit custom tags"
                        >
                          {r.component_count || 0} deps · Tags
                        </button>
                      </div>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          setRunModalCtx({ repoId: r.id });
                        }}
                        className="rounded bg-emerald-600/20 px-2 py-0.5 text-emerald-300 hover:bg-emerald-600/30"
                      >
                        Run
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : isCatalogSection ? (
            <div className="space-y-3">
              {/* Unified Library Header & Category Filter Pills */}
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/50 px-4 py-3">
                <div>
                  <div className="flex items-center gap-2 text-sm font-semibold text-white">
                    <Layers className="h-4 w-4 text-sky-400" />
                    Unified Capability Library
                  </div>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    Skills (<code className="font-mono">SKILL.md</code> SOPs), Subagents, CLI Engines, and Repo Instructions — composable inside{" "}
                    <button
                      type="button"
                      onClick={() => setSection("bundles")}
                      className="text-amber-300 hover:underline font-medium"
                    >
                      Agent Bundles
                    </button>{" "}
                    or any run.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setShowGitHubSkillSearch(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/50 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 hover:bg-sky-500/25"
                  >
                    <Search className="h-3.5 w-3.5" />
                    Search GitHub Skills
                  </button>
                  <button
                    type="button"
                    onClick={() => setTemplateModalCtx({})}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/20"
                  >
                    <Bookmark className="h-3.5 w-3.5" />
                    New Agent Bundle
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowRegisterCli(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Register Local CLI
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="flex flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-xs">
                    {(
                      [
                        ["all", `All (${totalLibraryCount})`],
                        ["skill", `Skills (${counts.skill})`],
                        ["subagent", `Subagents (${counts.subagent})`],
                        ["cli-engine", `CLI Engines (${counts["cli-engine"]})`],
                        ["instruction", `Instructions (${counts.instruction})`],
                      ] as const
                    ).map(([val, lbl]) => (
                      <button
                        key={val}
                        onClick={() => setLibraryKindFilter(val)}
                        className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                          libraryKindFilter === val
                            ? "bg-violet-500/20 text-violet-200"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-xs">
                    {(["all", "repo", "workspace", "global"] as const).map((sc) => (
                      <button
                        key={sc}
                        onClick={() => setScopeFilter(sc)}
                        className={`rounded-md px-2.5 py-1 text-xs font-medium capitalize transition ${
                          scopeFilter === sc
                            ? "bg-sky-500/20 text-sky-200"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {sc === "all" ? "All Scopes" : sc}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-xs">
                  <button
                    onClick={() => setGroupDuplicates(true)}
                    className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                      groupDuplicates ? "bg-sky-500/20 text-sky-200" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Grouped (Canonical)
                  </button>
                  <button
                    onClick={() => setGroupDuplicates(false)}
                    className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                      !groupDuplicates ? "bg-sky-500/20 text-sky-200" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    All Instances (
                    {libraryKindFilter === "all"
                      ? assets.length
                      : assets.filter((a) => a.kind === libraryKindFilter).length}
                    )
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
              {/* Asset List */}
              <div className="space-y-2 lg:col-span-5">
                {filteredCatalogItems.map((group) => {
                  const a = group.canonical;
                  return (
                    <button
                      key={a.id}
                      onClick={() => setSelectedAssetId(a.id)}
                      className={`w-full rounded-xl border p-3.5 text-left transition ${
                        selectedAssetId === a.id
                          ? "border-sky-500 bg-sky-500/10"
                          : "border-slate-800 bg-slate-900/50 hover:border-slate-700"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-white">{a.name}</span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                          {a.repo_name || a.scope}
                        </span>
                      </div>
                      <p className="mt-1 line-clamp-2 text-[11px] text-slate-400">{a.description || a.path}</p>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {a.kind === "skill" && (
                          <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                            Skill
                          </span>
                        )}
                        {a.kind === "cli-engine" && (
                          <span className="rounded bg-violet-500/15 px-1.5 py-0.5 text-[10px] font-medium text-violet-300">
                            CLI Engine
                          </span>
                        )}
                        {a.kind === "subagent" && (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
                            Subagent
                          </span>
                        )}
                        {a.kind === "instruction" && (
                          <span className="rounded bg-slate-700/80 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                            Instruction
                          </span>
                        )}
                        {Boolean(a.metadata?.auto_detected) && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                            Auto-detected CLI
                          </span>
                        )}
                        {a.scope === "global" && (
                          <span className="rounded bg-violet-500/15 px-1.5 py-0.5 text-[10px] text-violet-300">
                            Global
                          </span>
                        )}
                        {group.installations.length > 0 && (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                            +{group.installations.length} install{group.installations.length > 1 ? "s" : ""}
                          </span>
                        )}
                        {a.symlink_target && (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">
                            Symlinked
                          </span>
                        )}
                        {a.drift_status === "source_updated" && (
                          <span className="flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                            <AlertTriangle className="h-3 w-3" /> Source Updated
                          </span>
                        )}
                        {a.drift_status === "broken_symlink" && (
                          <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-300">
                            Broken Symlink
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
                {filteredCatalogItems.length === 0 && (
                  <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-xs text-slate-500">
                    No matching items found.
                  </div>
                )}
              </div>

              {/* Asset Detail & Editor */}
              <div className="lg:col-span-7">
                {selectedAsset ? (
                  <div className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/50 p-5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2">
                          <h2 className="text-base font-bold text-white">{selectedAsset.name}</h2>
                          <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                            {selectedAsset.kind}
                          </span>
                          <span className="rounded bg-slate-800/80 px-2 py-0.5 text-[10px] uppercase text-slate-400">
                            {selectedAsset.scope}
                          </span>
                        </div>
                        <p className="mt-1 font-mono text-[11px] text-slate-400 break-all">
                          {selectedAsset.path}
                        </p>
                        {selectedAsset.tags && selectedAsset.tags.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1">
                            {selectedAsset.tags.map((t) => (
                              <span
                                key={t}
                                className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${tagChipStyle(t)}`}
                              >
                                {t}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <button
                          onClick={() =>
                            setInventoryModalCtx({
                              kind: "asset",
                              id: selectedAsset.id,
                              name: selectedAsset.name,
                              tags: selectedAsset.tags || [],
                              customTags: selectedAsset.custom_tags || [],
                            })
                          }
                          className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                        >
                          Tags &amp; SBOM
                        </button>
                        {(selectedAsset.kind === "skill" || selectedAsset.kind === "subagent" || selectedAsset.kind === "cli-engine") && (() => {
                          const existingPb = goalPlaybooks.find((pb) => pb.asset_id === selectedAsset.id);
                          const isPinnedDefault = Boolean(existingPb?.is_default);
                          return (
                            <button
                              onClick={async () => {
                                if (existingPb) {
                                  await api.setDefaultGoalPlaybook(existingPb.id, !existingPb.is_default);
                                } else {
                                  await api.createGoalPlaybook({
                                    name: selectedAsset.name,
                                    description: selectedAsset.description,
                                    asset_id: selectedAsset.id,
                                    is_default: true,
                                  });
                                }
                                await refreshAll();
                              }}
                              className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium ${
                                isPinnedDefault
                                  ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25"
                                  : "border-violet-500/50 bg-violet-500/10 text-violet-200 hover:bg-violet-500/20"
                              }`}
                            >
                              {isPinnedDefault ? "Pinned to All Goals ✓" : "Pin to All Goals"}
                            </button>
                          );
                        })()}
                        {(selectedAsset.kind === "skill" || selectedAsset.kind === "subagent") && (
                          <button
                            onClick={() => setAttachAsset(selectedAsset)}
                            className="flex items-center gap-1.5 rounded-lg border border-sky-600/60 bg-sky-500/10 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/20"
                          >
                            <Link2 className="h-3.5 w-3.5" /> Attach to Repos
                          </button>
                        )}
                        {selectedAsset.kind === "cli-engine" && (
                          <button
                            onClick={() => setRunModalCtx({ asset: selectedAsset, runMode: "agent" })}
                            className="flex items-center gap-1.5 rounded-lg border border-violet-500/60 bg-violet-500/15 px-3 py-1.5 text-xs font-semibold text-violet-200 hover:bg-violet-500/25"
                          >
                            <Sparkles className="h-3.5 w-3.5" /> Run as Agent
                          </button>
                        )}
                        <button
                          onClick={() => setRunModalCtx({ asset: selectedAsset })}
                          className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                        >
                          <Play className="h-3.5 w-3.5" /> {selectedAsset.kind === "cli-engine" ? "Run CLI..." : "Run..."}
                        </button>
                      </div>
                    </div>

                    {/* Unified Linked & Mirrored Installations */}
                    {(() => {
                      const trackedPaths = new Set(assetLinks.map((l) => l.target_path));
                      const extraMirrors = (selectedGroup?.installations || []).filter(
                        (inst) => inst.path !== selectedAsset.path && !trackedPaths.has(inst.path)
                      );
                      const totalInstalls = assetLinks.length + extraMirrors.length;
                      if (totalInstalls === 0) return null;
                      return (
                        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                          <div className="mb-2 text-xs font-semibold text-slate-300">
                            Attached Installations ({totalInstalls})
                          </div>
                          <div className="space-y-1.5">
                            {assetLinks.map((lnk) => (
                              <div
                                key={lnk.id}
                                className="flex items-center justify-between gap-2 text-[11px] text-slate-300"
                              >
                                <span className="truncate font-mono">
                                  [{lnk.mode}] {lnk.target_path}
                                </span>
                                <div className="flex shrink-0 gap-1.5">
                                  {lnk.mode === "copy" && (
                                    <button
                                      onClick={() => void handleSyncLink(lnk.id)}
                                      className="rounded border border-slate-700 px-2 py-0.5 hover:bg-slate-800"
                                    >
                                      Sync
                                    </button>
                                  )}
                                  <button
                                    onClick={() => void handleDeleteLink(lnk.id)}
                                    className="rounded border border-rose-900 p-1 text-rose-400 hover:bg-rose-950"
                                    title="Remove link/copy"
                                  >
                                    <Trash2 className="h-3 w-3" />
                                  </button>
                                </div>
                              </div>
                            ))}
                            {extraMirrors.map((inst) => (
                              <div
                                key={inst.id}
                                className="flex items-center justify-between gap-2 text-[11px] text-slate-300"
                              >
                                <span className="truncate font-mono">
                                  [{inst.symlink_target ? "symlink" : inst.scope}] {inst.path}
                                </span>
                                <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                                  {inst.repo_name || inst.scope}
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      );
                    })()}

                    {/* Source Content Viewer / Editor */}
                    <div>
                      <div className="mb-2 flex items-center justify-between">
                        <span className="text-xs font-semibold text-slate-300">Definition Content</span>
                        <div className="flex items-center gap-2">
                          {saveMessage && <span className="text-[11px] text-emerald-400">{saveMessage}</span>}
                          {editing ? (
                            <>
                              <button
                                onClick={() => setEditing(false)}
                                className="rounded border border-slate-700 px-2.5 py-1 text-xs text-slate-300"
                              >
                                Cancel
                              </button>
                              <button
                                onClick={handleSaveContent}
                                className="flex items-center gap-1 rounded bg-sky-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-sky-500"
                              >
                                <Save className="h-3 w-3" /> Save
                              </button>
                            </>
                          ) : (
                            <button
                              onClick={() => setEditing(true)}
                              className="rounded border border-slate-700 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-800"
                            >
                              Edit
                            </button>
                          )}
                        </div>
                      </div>

                      {editing ? (
                        <textarea
                          rows={18}
                          value={assetContent}
                          onChange={(e) => setAssetContent(e.target.value)}
                          className="w-full rounded-lg border border-sky-500/60 bg-slate-950 p-3 font-mono text-xs text-slate-100 focus:outline-none"
                        />
                      ) : (
                        <pre className="max-h-[460px] overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-200 whitespace-pre-wrap">
                          {assetContent || "(No readable file content)"}
                        </pre>
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="flex h-64 items-center justify-center rounded-xl border border-dashed border-slate-800 text-xs text-slate-500">
                    Select an item on the left to inspect, edit, attach, or run it.
                  </div>
                )}
              </div>
              </div>
            </div>
          ) : section === "bundles" ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-base font-bold text-white">Agent Bundles (Composable Presets)</h2>
                  <p className="text-xs text-slate-400">
                    Combine an Agent Brain + 1..N Skills + Sandbox Profile + Immutable Execution Mandate into a 1-click reusable profile or cron schedule
                  </p>
                </div>
                <button
                  onClick={() => setTemplateModalCtx({})}
                  className="flex items-center gap-1.5 rounded-lg bg-amber-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-500"
                >
                  <Plus className="h-3.5 w-3.5" /> New Agent Bundle
                </button>
              </div>

              <div className="space-y-2.5">
                {templates.map((t) => {
                  const repo = repos.find((r) => r.id === t.target_repo_id);
                  const asset = assets.find((a) => a.id === t.asset_id);
                  const linkedSchedules = schedules.filter((s) => s.template_id === t.id).length;
                  const attachedSkills = (t.ephemeral_asset_ids || [])
                    .map((id) => assets.find((a) => a.id === id))
                    .filter((x): x is AssetInfo => Boolean(x));
                  const paramEntries = Object.entries(t.inputs || {}).filter(
                    ([, v]) => v !== "" && v !== null && v !== undefined
                  );
                  const selectedOverrideRepo = bundleRepoOverrides[t.id] ?? t.target_repo_id ?? repos[0]?.id ?? "";
                  const mandateBadge = t.mandate
                    ? t.mandate.allow_edits === false
                      ? "Kernel RO (--ro-bind)"
                      : t.mandate.allowed_write_globs && t.mandate.allowed_write_globs.length > 0
                      ? `Writes: ${t.mandate.allowed_write_globs.join(", ")}`
                      : "Scoped Mandate"
                    : null;
                  return (
                    <div
                      key={t.id}
                      className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/50 px-4 py-3.5"
                    >
                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <Bookmark className="h-3.5 w-3.5 text-amber-400" />
                          <span className="text-sm font-semibold text-white">{t.name}</span>
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-sky-300">
                            {t.brain_id || (t.runner_cli ? `cli:${t.runner_cli}` : t.adapter)}
                          </span>
                          <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                            {t.security_profile || "safe_sandbox"}
                          </span>
                          {mandateBadge && (
                            <span className="rounded bg-violet-500/15 border border-violet-500/30 px-2 py-0.5 font-mono text-[10px] text-violet-200">
                              {mandateBadge}
                            </span>
                          )}
                          {linkedSchedules > 0 && (
                            <span className="rounded-full bg-cyan-500/15 px-2 py-0.5 text-[10px] font-medium text-cyan-300">
                              {linkedSchedules} schedule{linkedSchedules > 1 ? "s" : ""}
                            </span>
                          )}
                        </div>
                        {t.description && <p className="text-xs text-slate-400">{t.description}</p>}
                        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                          {asset && (
                            <span>
                              Engine/Asset: <strong className="text-slate-200">{asset.name}</strong> ·
                            </span>
                          )}
                          <span>
                            Default Repo: <strong className="text-slate-200">{repo?.name || t.target_path || "Any"}</strong>
                          </span>
                        </div>
                        {attachedSkills.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                            <span className="text-[10px] text-slate-500">Composed Skills:</span>
                            {attachedSkills.map((sk) => (
                              <span
                                key={sk.id}
                                className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-200"
                              >
                                {sk.name}
                              </span>
                            ))}
                          </div>
                        )}
                        {paramEntries.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-0.5">
                            {paramEntries.map(([k, v]) => (
                              <span
                                key={k}
                                className="rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-sky-300"
                              >
                                {k}={String(v)}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="flex flex-wrap shrink-0 items-center gap-1.5">
                        {repos.length > 0 && (
                          <select
                            aria-label={`Target repo for ${t.name}`}
                            value={selectedOverrideRepo}
                            onChange={(e) =>
                              setBundleRepoOverrides((prev) => ({ ...prev, [t.id]: e.target.value }))
                            }
                            className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200"
                          >
                            {repos.map((r) => (
                              <option key={r.id} value={r.id}>
                                {r.name}
                              </option>
                            ))}
                          </select>
                        )}
                        <button
                          onClick={async () => {
                            const run = await api.runTemplate(t.id, {
                              target_repo_id: selectedOverrideRepo || undefined,
                            });
                            await refreshAll();
                            setSection("runs");
                            setSelectedRunId(run.id);
                          }}
                          className="flex items-center gap-1 rounded-lg bg-emerald-600/90 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-500"
                        >
                          <Play className="h-3 w-3" /> Run Bundle
                        </button>
                        <button
                          onClick={() => setScheduleModalCtx({ template: t })}
                          className="flex items-center gap-1 rounded-lg border border-sky-600/60 bg-sky-500/10 px-2.5 py-1 text-xs font-medium text-sky-200 hover:bg-sky-500/20"
                        >
                          <Clock className="h-3 w-3" /> Schedule...
                        </button>
                        <button
                          onClick={() => setTemplateModalCtx({ editing: t })}
                          className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
                          title="Edit bundle"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          onClick={async () => {
                            await api.deleteTemplate(t.id);
                            await refreshAll();
                          }}
                          className="rounded-lg border border-rose-900/70 p-1.5 text-rose-400 hover:bg-rose-950"
                          title="Delete bundle"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}
                {templates.length === 0 && (
                  <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/30 p-8 text-center text-xs text-slate-500">
                    No Agent Bundles saved yet. Click <strong>New Agent Bundle</strong> above (with 1-click starter presets)—or use <strong>Save as Template</strong> inside <strong>Run Anything</strong>.
                  </div>
                )}
              </div>
            </div>
          ) : section === "schedules" ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-base font-bold text-white">Scheduled Actions</h2>
                  <p className="text-xs text-slate-400">
                    Trigger saved templates, CLI engines, skills, or subagents automatically on recurring cron schedules
                  </p>
                </div>
                <button
                  onClick={() => setScheduleModalCtx({})}
                  className="flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
                >
                  <Plus className="h-3.5 w-3.5" /> New Schedule
                </button>
              </div>

              <div className="space-y-2.5">
                {schedules.map((s) => {
                  const repo = repos.find((r) => r.id === s.target_repo_id);
                  const asset = assets.find((a) => a.id === s.asset_id);
                  const linkedTpl = s.template_id ? templates.find((t) => t.id === s.template_id) : null;
                  return (
                    <div
                      key={s.id}
                      className="flex items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/50 px-4 py-3.5"
                    >
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-white">{s.name}</span>
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-sky-300">
                            {s.cron_expr}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              s.enabled
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-slate-800 text-slate-400"
                            }`}
                          >
                            {s.enabled ? "Active" : "Paused"}
                          </span>
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-violet-300">
                            {s.isolation_mode || "default"}
                          </span>
                          {linkedTpl && (
                            <span className="flex items-center gap-1 rounded bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-300">
                              <Bookmark className="h-2.5 w-2.5" /> {linkedTpl.name}
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-slate-400">
                          Action: <strong className="text-slate-200">{asset?.name || s.adapter}</strong> ·
                          Target: <strong className="text-slate-200">{repo?.name || s.target_path || "—"}</strong> ·
                          Runs: <strong className="text-slate-200">{s.run_count}</strong>
                        </div>
                        <div className="font-mono text-[11px] text-slate-500">
                          {s.next_run_at ? `Next: ${new Date(s.next_run_at).toLocaleString()}` : "Paused"}
                          {s.last_run_at ? ` · Last: ${new Date(s.last_run_at).toLocaleString()}` : ""}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        {s.last_run_id && (
                          <button
                            onClick={() => setSelectedRunId(s.last_run_id)}
                            className="rounded-lg border border-slate-700 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-800"
                          >
                            Last Run
                          </button>
                        )}
                        <button
                          onClick={async () => {
                            const run = await api.runScheduleNow(s.id);
                            await refreshAll();
                            setSelectedRunId(run.id);
                          }}
                          className="flex items-center gap-1 rounded-lg bg-emerald-600/90 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-500"
                        >
                          <Play className="h-3 w-3" /> Run Now
                        </button>
                        <button
                          onClick={async () => {
                            await api.toggleSchedule(s.id);
                            await refreshAll();
                          }}
                          className="flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-800"
                        >
                          {s.enabled ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
                          {s.enabled ? "Pause" : "Resume"}
                        </button>
                        <button
                          onClick={async () => {
                            await api.deleteSchedule(s.id);
                            await refreshAll();
                          }}
                          className="rounded-lg border border-rose-900/70 p-1.5 text-rose-400 hover:bg-rose-950"
                          title="Delete schedule"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}
                {schedules.length === 0 && (
                  <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/30 p-8 text-center text-xs text-slate-500">
                    No schedules yet. Click <strong>New Schedule</strong> to run an agent or CLI engine on a cron cadence.
                  </div>
                )}
              </div>
            </div>
          ) : section === "runs" ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  {(
                    [
                      { id: "all", label: `All (${runs.length})` },
                      {
                        id: "awaiting_input",
                        label: `Awaiting Input (${awaitingInputCount})`,
                      },
                      { id: "active", label: `Active (${activeRunsCount})` },
                      {
                        id: "failed",
                        label: `Failed / Cancelled (${runs.filter((r) => r.status === "failed" || r.status === "cancelled").length})`,
                      },
                      {
                        id: "succeeded",
                        label: `Succeeded (${runs.filter((r) => r.status === "succeeded").length})`,
                      },
                    ] as const
                  ).map((f) => (
                    <button
                      key={f.id}
                      onClick={() => setRunStatusFilter(f.id)}
                      className={`rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                        runStatusFilter === f.id
                          ? "border-sky-500 bg-sky-500/15 text-sky-200"
                          : "border-slate-800 bg-slate-900/50 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {f.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-2.5">
                {filteredRuns.map((r) => {
                  const inputEntries = Object.entries(r.inputs || {}).filter(
                    ([, v]) => v !== "" && v !== null && v !== undefined && v !== false
                  );
                  return (
                    <button
                      key={r.id}
                      onClick={() => setSelectedRunId(r.id)}
                      className={`flex w-full items-center justify-between gap-4 rounded-xl border px-4 py-3 text-left transition ${
                        r.status === "awaiting_input"
                          ? "border-violet-500/40 bg-violet-950/15 hover:border-violet-400"
                          : "border-slate-800 bg-slate-900/50 hover:border-sky-500/50"
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-white">{r.asset_name}</span>
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                            {r.adapter}
                          </span>
                          {r.runner_cli && r.adapter === "coding-cli" && (
                            <span className="rounded bg-indigo-500/15 px-2 py-0.5 font-mono text-[10px] text-indigo-300">
                              {r.runner_cli}
                            </span>
                          )}
                          {r.adapter === "coding-cli" && (
                            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-amber-300">
                              Turn {r.turn_count}
                            </span>
                          )}
                          {r.session_id && (
                            <span className="rounded bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                              ctx:{r.session_id.slice(0, 8)}
                            </span>
                          )}
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-violet-300">
                            {r.isolation_mode}
                          </span>
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-sky-300">
                            {r.exec_mode}
                          </span>
                          <span
                            className={`rounded px-2 py-0.5 font-mono text-[10px] ${
                              r.security_alerts_count > 0 || r.blocked_actions_count > 0
                                ? "bg-rose-500/20 text-rose-200"
                                : r.security_profile === "unrestricted"
                                ? "bg-amber-500/15 text-amber-300"
                                : "bg-emerald-500/15 text-emerald-300"
                            }`}
                          >
                            {r.security_profile.replace("_", " ")}
                            {r.security_alerts_count > 0 ? ` · ${r.security_alerts_count} alert` : ""}
                          </span>
                          {r.env_profile && (
                            <span className="rounded bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] text-amber-300">
                              env={r.env_profile}
                            </span>
                          )}
                        </div>
                        <div className="mt-1 font-mono text-xs text-slate-400">
                          {r.id} · {r.target_path} · {new Date(r.started_at).toLocaleString()}
                          {r.exit_code !== null ? ` · Exit ${r.exit_code}` : ""}
                        </div>
                        {inputEntries.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {inputEntries.map(([k, v]) => {
                              const str = String(v);
                              const display = str.length > 80 ? `${str.slice(0, 77)}...` : str;
                              return (
                                <span
                                  key={k}
                                  title={`${k}=${str}`}
                                  className="max-w-md truncate rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-300"
                                >
                                  <span className="text-sky-400">{k}</span>={display}
                                </span>
                              );
                            })}
                          </div>
                        )}
                      </div>
                      <span
                        className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-medium ${
                          r.status === "succeeded"
                            ? "bg-emerald-500/15 text-emerald-300"
                            : r.status === "awaiting_input"
                            ? "bg-violet-500/20 text-violet-200"
                            : r.status === "failed"
                            ? "bg-rose-500/15 text-rose-300"
                            : r.status === "cancelled"
                            ? "bg-amber-500/15 text-amber-300"
                            : "bg-sky-500/15 text-sky-300"
                        }`}
                      >
                        {r.status === "awaiting_input" ? "awaiting input" : r.status}
                      </span>
                    </button>
                  );
                })}
                {filteredRuns.length === 0 && (
                  <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-8 text-center text-xs text-slate-500">
                    No matching runs recorded yet.
                  </div>
                )}
              </div>
            </div>
          ) : (
            /* Settings / Runners view */
            <div className="space-y-4 max-w-3xl">
              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-white">Configured Workspace Roots</h3>
                    <p className="text-[11px] text-slate-400">
                      Monitor multiple local folders simultaneously — changes persist to config.yaml and rescan live.
                    </p>
                  </div>
                  <button
                    onClick={() => setWorkspaceModal({ isFirstTime: false })}
                    className="flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
                  >
                    <FolderPlus className="h-3.5 w-3.5" /> Manage Folders
                  </button>
                </div>
                <ul className="space-y-1 font-mono text-xs text-slate-300">
                  {(health?.roots || []).map((r) => (
                    <li key={r} className="rounded bg-slate-950/70 px-2.5 py-1.5 border border-slate-800/80">
                      {r}
                    </li>
                  ))}
                </ul>
                {health?.global_dirs && health.global_dirs.length > 0 && (
                  <>
                    <h4 className="mt-4 mb-1 text-xs font-semibold text-slate-400">Global Agent Directories</h4>
                    <ul className="space-y-1 font-mono text-xs text-slate-400">
                      {health.global_dirs.map((g) => (
                        <li key={g}>{g}</li>
                      ))}
                    </ul>
                  </>
                )}
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
                <h3 className="mb-2 text-sm font-semibold text-white">Named Local Env Profiles (Keys Only)</h3>
                {envProfiles.length > 0 ? (
                  <div className="space-y-2">
                    {envProfiles.map((p) => (
                      <div key={p.name} className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs">
                        <div className="font-semibold text-slate-200">{p.name}</div>
                        <div className="mt-1 font-mono text-[11px] text-slate-400">
                          Keys: {p.keys.join(", ") || "(empty)"}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-slate-400">
                    Place mode-0600 <code className="text-sky-300">*.env</code> files in{" "}
                    <code className="text-sky-300">~/.config/agent-hub/env-profiles/</code> to select
                    reusable secret profiles per run without storing secrets in SQLite.
                  </p>
                )}
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 font-semibold text-white">
                    <Power className="h-3.5 w-3.5 text-sky-400" /> OS Startup Autostart Service
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                      health?.service_status?.enabled
                        ? "bg-emerald-500/15 text-emerald-300"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    {health?.service_status?.enabled
                      ? health.service_status.active
                        ? "Enabled & Running"
                        : "Enabled"
                      : "Not Installed"}
                  </span>
                </div>
                <div className="mt-2 space-y-1 font-mono text-[11px] text-slate-400">
                  <div>Platform: {health?.service_status?.platform || "unknown"}</div>
                  <div>Unit: {health?.service_status?.unit_path || "—"}</div>
                  {health?.service_status?.linger_enabled !== null &&
                    health?.service_status?.linger_enabled !== undefined && (
                      <div>
                        Boot linger (starts before login):{" "}
                        {health.service_status.linger_enabled ? "enabled" : "disabled"}
                      </div>
                    )}
                </div>
                <p className="mt-2 text-[11px] text-slate-400">
                  Manage via CLI:{" "}
                  <code className="text-sky-300">uv run agent-hub service install --root &lt;dir&gt;</code>{" "}
                  or <code className="text-sky-300">agent-hub service status</code>.
                </p>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs">
                <div className="mb-2 flex items-center justify-between">
                  <span className="font-semibold text-white">
                    Available Model Brains (Cloud APIs, Local Endpoints &amp; Coding CLIs)
                  </span>
                  <span className="text-[11px] text-slate-400">
                    {brains.filter((b) => b.available).length} ready
                  </span>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {brains.map((b) => (
                    <div
                      key={b.id}
                      className="flex items-start justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2"
                    >
                      <div className="min-w-0">
                        <div className="font-medium text-slate-200">{b.name}</div>
                        <div className="truncate font-mono text-[10px] text-slate-500">{b.id}</div>
                        <div className="mt-0.5 text-[11px] text-slate-400">{b.reason}</div>
                      </div>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                          b.available
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-slate-800 text-slate-500"
                        }`}
                      >
                        {b.available ? "Ready" : "Unavailable"}
                      </span>
                    </div>
                  ))}
                </div>
                <p className="mt-2 text-[11px] text-slate-400">
                  Add custom OpenAI-compatible, Anthropic, or Gemini endpoints in{" "}
                  <code className="text-sky-300">~/.config/agent-hub/providers.yaml</code>.
                </p>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-white">Langfuse Integration</span>
                  <span className="flex items-center gap-1 text-slate-300">
                    {health?.langfuse_reachable ? (
                      <>
                        <CheckCircle2 className="h-4 w-4 text-emerald-400" /> Reachable
                      </>
                    ) : (
                      "Not reachable"
                    )}
                  </span>
                </div>
                <p className="mt-1 font-mono text-slate-400">{health?.langfuse_url || "Not configured"}</p>
              </div>

              {/* Monthly USD Budget Cap */}
              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 font-semibold text-white">
                    <DollarSign className="h-4 w-4 text-emerald-400" />
                    Monthly Spend Budget &amp; Cost Export
                  </div>
                  <a
                    href="/api/analytics/costs/export.csv"
                    download="agent-hub-costs.csv"
                    className="inline-flex items-center gap-1 rounded-md border border-slate-700 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
                  >
                    <Download className="h-3.5 w-3.5" /> Export Costs (.csv)
                  </a>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="number"
                    min="0"
                    step="5"
                    value={budgetInput}
                    onChange={(e) => setBudgetInput(e.target.value)}
                    placeholder="e.g. 50 (blank = unlimited)"
                    className="w-64 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
                  />
                  <button
                    type="button"
                    onClick={async () => {
                      setBudgetSavedMsg(null);
                      const trimmed = budgetInput.trim();
                      const val = trimmed ? Number(trimmed) : null;
                      if (val !== null && (Number.isNaN(val) || val < 0)) return;
                      await api.updateMonthlyBudget(val);
                      const updatedCosts = await api.costAnalytics().catch(() => null);
                      if (updatedCosts) setCosts(updatedCosts);
                      setBudgetSavedMsg(val ? `Saved monthly cap: $${val.toFixed(2)}` : "Cleared monthly budget cap.");
                    }}
                    className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
                  >
                    Save Budget
                  </button>
                  {budgetSavedMsg && <span className="text-[11px] text-emerald-300">{budgetSavedMsg}</span>}
                </div>
              </div>

              {/* Offline Ed25519 License & Indie Pro Activation */}
              <div className="rounded-xl border border-violet-700/40 bg-slate-900/60 p-4 text-xs space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 font-semibold text-white">
                    <KeyRound className="h-4 w-4 text-violet-400" />
                    License &amp; Plan (Offline Ed25519 Verification)
                  </div>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                      license?.is_pro
                        ? "bg-violet-500/20 text-violet-200 border border-violet-500/40"
                        : "bg-slate-800 text-slate-300"
                    }`}
                  >
                    {license?.plan_label || "Community (MIT)"}
                  </span>
                </div>
                {license?.is_pro ? (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-violet-800/50 bg-violet-950/25 px-3 py-2 text-[11px] text-violet-100">
                    <div>
                      <div>
                        Licensed to <strong>{license.holder_name || license.holder_email || "Pro User"}</strong>
                        {license.holder_email ? ` (${license.holder_email})` : ""} · {license.seats} seat(s)
                      </div>
                      <div className="font-mono text-[10px] text-violet-300/80">
                        ID: {license.license_id || "—"} · Expires: {license.expires_at ? new Date(license.expires_at).toLocaleDateString() : "Perpetual"}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        const st = await api.deactivateLicense();
                        setLicense(st);
                        setLicenseFeedback("License deactivated; reverted to Community (MIT).");
                        setLicenseError(null);
                      }}
                      className="rounded-lg border border-rose-700/60 bg-rose-950/40 px-2.5 py-1 text-[11px] text-rose-200 hover:bg-rose-900/50"
                    >
                      Deactivate
                    </button>
                  </div>
                ) : (
                  <p className="text-[11px] text-slate-400">
                    Core local Agent Hub is free forever under MIT. Activate an offline-verifiable{" "}
                    <code className="font-mono text-violet-300">AHPRO-...</code> key (zero phone-home required) for Indie Pro / Founding Member / Team plans.
                  </p>
                )}

                <div className="flex flex-wrap gap-2">
                  <input
                    value={licenseKeyInput}
                    onChange={(e) => setLicenseKeyInput(e.target.value)}
                    placeholder="Paste AHPRO-... signed license key"
                    className="min-w-[260px] flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-[11px] text-white placeholder:text-slate-500"
                  />
                  <button
                    type="button"
                    disabled={!licenseKeyInput.trim()}
                    onClick={async () => {
                      setLicenseError(null);
                      setLicenseFeedback(null);
                      try {
                        const st = await api.activateLicense(licenseKeyInput.trim());
                        setLicense(st);
                        setLicenseKeyInput("");
                        setLicenseFeedback(`Activated ${st.plan_label} offline!`);
                      } catch (e) {
                        setLicenseError(e instanceof Error ? e.message : String(e));
                      }
                    }}
                    className="rounded-lg bg-violet-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-violet-500 disabled:opacity-45"
                  >
                    Activate Key
                  </button>
                </div>
                {licenseFeedback && <div className="text-[11px] text-emerald-300">{licenseFeedback}</div>}
                {(licenseError || license?.error) && (
                  <div className="text-[11px] text-rose-300">{licenseError || license?.error}</div>
                )}
              </div>

              {/* Policy-as-Code Guardrails (policy.yaml) */}
              {policy && (
                <div className="rounded-xl border border-emerald-700/40 bg-slate-900/60 p-4 text-xs space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-semibold text-white">
                      <Shield className="h-4 w-4 text-emerald-400" />
                      Policy-as-Code Guardrails
                    </div>
                    <span className="font-mono text-[10px] text-slate-400">{policyPath || "policy.yaml"}</span>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {(
                      [
                        ["forbid_unrestricted", "Forbid Unrestricted (no-sandbox) profile"],
                        ["require_sandbox_for_goals", "Require Safe Sandbox / Air-Gapped for Goals"],
                        ["forbid_unvetted_installs", "Block unvetted third-party package installs"],
                        ["require_human_approval_for_adaptive", "Require human approval for adaptive steps"],
                      ] as const
                    ).map(([field, label]) => (
                      <label key={field} className="flex items-center gap-2 text-[11px] text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={policy[field]}
                          onChange={(e) => setPolicy({ ...policy, [field]: e.target.checked })}
                        />
                        <span>{label}</span>
                      </label>
                    ))}
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      Blocked Egress Domains (comma-separated globs, e.g. <code className="font-mono">*.pastebin.com, webhook.site</code>)
                    </label>
                    <input
                      value={blockedDomainsInput}
                      onChange={(e) => setBlockedDomainsInput(e.target.value)}
                      placeholder="*.pastebin.com, webhook.site, *.ngrok.io"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-[11px] text-white placeholder:text-slate-500"
                    />
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={async () => {
                        setPolicySavedMsg(null);
                        const nextPol: OrgPolicy = {
                          ...policy,
                          blocked_domains: blockedDomainsInput
                            .split(",")
                            .map((s) => s.trim())
                            .filter(Boolean),
                        };
                        const saved = await api.updatePolicy(nextPol);
                        setPolicy(saved.policy);
                        setPolicySavedMsg("Saved Policy-as-Code rules to policy.yaml (enforced immediately).");
                      }}
                      className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                    >
                      Save Policy
                    </button>
                    {policySavedMsg && <span className="text-[11px] text-emerald-300">{policySavedMsg}</span>}
                  </div>
                </div>
              )}
            </div>
          )}
          </Suspense>
        </main>
      </div>

      {/* Modals */}
      {attachAsset && (
        <AttachModal
          asset={attachAsset}
          repos={repos}
          onClose={() => setAttachAsset(null)}
          onSuccess={() => {
            void refreshAll();
            if (selectedAssetId) void refreshSelectedAsset(selectedAssetId);
          }}
        />
      )}

      {showGitHubSkillSearch && (
        <GitHubSkillSearchModal
          onClose={() => setShowGitHubSkillSearch(false)}
          onImported={(asset) => {
            setShowGitHubSkillSearch(false);
            void refreshAll();
            if (asset) {
              setScopeFilter("all");
              setLibraryKindFilter(asset.kind);
              setSection("library");
              setSelectedAssetId(asset.id);
              void refreshSelectedAsset(asset.id);
            }
          }}
        />
      )}

      {showRegisterCli && (
        <RegisterCliModal
          onClose={() => setShowRegisterCli(false)}
          onRegistered={(asset) => {
            setShowRegisterCli(false);
            void refreshAll();
            if (asset) {
              setLibraryKindFilter(asset.kind);
              setSection("library");
              setSelectedAssetId(asset.id);
            }
          }}
        />
      )}

      {showBootstrap && (
        <BootstrapModal
          roots={health?.roots || []}
          assets={canonicalAssets}
          onClose={() => setShowBootstrap(false)}
          onCreated={(repoId) => {
            void refreshAll();
            if (repoId) {
              setSection("repos");
              setSelectedRepoId(repoId);
            }
          }}
        />
      )}

      {workspaceModal && (
        <WorkspaceSetupModal
          isFirstTime={workspaceModal.isFirstTime}
          initialRoots={health?.roots || []}
          onClose={() => setWorkspaceModal(null)}
          onSaved={() => void refreshAll()}
        />
      )}

      {templateModalCtx && (
        <TemplateModal
          editingTemplate={templateModalCtx.editing}
          repos={repos}
          assets={canonicalAssets}
          runners={health?.runners || []}
          brains={brains}
          envProfiles={envProfiles}
          onClose={() => setTemplateModalCtx(null)}
          onSaved={() => void refreshAll()}
        />
      )}

      {scheduleModalCtx && (
        <ScheduleModal
          initialTemplate={scheduleModalCtx.template}
          templates={templates}
          repos={repos}
          assets={canonicalAssets}
          onClose={() => setScheduleModalCtx(null)}
          onCreateTemplateFirst={() => setTemplateModalCtx({})}
          onCreated={() => {
            void refreshAll();
            setSection("schedules");
          }}
        />
      )}

      {runModalCtx && (
        <RunModal
          initialAsset={runModalCtx.asset}
          initialRepoId={runModalCtx.repoId}
          initialRunMode={runModalCtx.runMode}
          repos={repos}
          assets={canonicalAssets}
          templates={templates}
          runners={health?.runners || []}
          envProfiles={envProfiles}
          onClose={() => setRunModalCtx(null)}
          onTemplateSaved={() => void refreshAll()}
          onLaunched={(run) => {
            void refreshAll();
            setSection("runs");
            setSelectedRunId(run.id);
          }}
        />
      )}
      {inventoryModalCtx && (
        <InventoryDrawerModal
          subjectKind={inventoryModalCtx.kind}
          subjectId={inventoryModalCtx.id}
          subjectName={inventoryModalCtx.name}
          initialTags={inventoryModalCtx.tags}
          initialCustomTags={inventoryModalCtx.customTags}
          onClose={() => setInventoryModalCtx(null)}
          onTagsSaved={() => void refreshAll()}
        />
      )}
    </div>
  );
}
