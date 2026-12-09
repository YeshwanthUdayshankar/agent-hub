import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  GitBranch,
  GitPullRequest,
  Inbox,
  Plus,
  Radio,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Target,
  Trash2,
  Zap,
} from "lucide-react";
import { api } from "../api";
import type {
  EventRouterSummary,
  GoalCampaignRecord,
  McpGuardSelftestResult,
  McpGuardStatus,
  RepoInfo,
  RouterEventGroup,
  RunRecord,
} from "../types";

interface Props {
  repos: RepoInfo[];
  runs: RunRecord[];
  goals: GoalCampaignRecord[];
  initialTab?: "router" | "subscriptions" | "mcp_guard";
  onOpenInbox?: () => void;
  onOpenGoal: (goalId: string) => void;
  onOpenRun: (runId: string) => void;
  onRefreshGlobal: () => void;
}

export function SuperAgentRouterView({
  repos,
  runs,
  goals,
  initialTab = "router",
  onOpenInbox,
  onOpenGoal,
  onOpenRun,
  onRefreshGlobal,
}: Props) {
  const [tab, setTab] = useState<"router" | "subscriptions" | "mcp_guard">(initialTab);
  const [routerData, setRouterData] = useState<EventRouterSummary | null>(null);
  const [mcpGuard, setMcpGuard] = useState<McpGuardStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [dispFilter, setDispFilter] = useState<"all" | "ticket_issued" | "pass_through_routed" | "filtered_noise">("all");
  const [expandedEvtGroups, setExpandedEvtGroups] = useState<Record<string, boolean>>({});

  // New Rule form state
  const [showNewRule, setShowNewRule] = useState(false);
  const [ruleName, setRuleName] = useState("");
  const [ruleKind, setRuleKind] = useState<"git_commit" | "sarif_regression" | "pr_comment" | "ci_failure" | "any">("git_commit");
  const [ruleRepo, setRuleRepo] = useState("");
  const [ruleBranch, setRuleBranch] = useState("main");
  const [ruleIgnores, setRuleIgnores] = useState("[skip ci], docs:");
  const [ruleAllowEdits, setRuleAllowEdits] = useState(false);
  const [ruleWriteGlobs, setRuleWriteGlobs] = useState("src/**");

  // Simulate / Ingest Event state
  const [showIngest, setShowIngest] = useState(false);
  const [evtKind, setEvtKind] = useState<"git_commit" | "sarif_regression" | "pr_comment" | "ci_failure">("git_commit");
  const [evtRepo, setEvtRepo] = useState("");
  const [evtBranch, setEvtBranch] = useState("main");
  const [evtThreadRef, setEvtThreadRef] = useState("");
  const [evtTitle, setEvtTitle] = useState("");
  const [evtBody, setEvtBody] = useState("");
  const [evtSeverity, setEvtSeverity] = useState<"critical" | "high" | "medium" | "low">("high");

  // New PR Thread Subscription state
  const [subRepo, setSubRepo] = useState("");
  const [subRef, setSubRef] = useState("");
  const [subBranch, setSubBranch] = useState("");
  const [subOwnerKind, setSubOwnerKind] = useState<"goal" | "run">("goal");
  const [subOwnerId, setSubOwnerId] = useState("");

  // MCP Guard self-test & inline Register MCP Server form
  const [selftest, setSelftest] = useState<McpGuardSelftestResult | null>(null);
  const [showAddMcp, setShowAddMcp] = useState(false);
  const [mcpName, setMcpName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<"stdio" | "http">("stdio");
  const [mcpCmd, setMcpCmd] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpDesc, setMcpDesc] = useState("");

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  useEffect(() => {
    if (!evtRepo && repos.length > 0) setEvtRepo(repos[0].name);
    if (!subRepo && repos.length > 0) setSubRepo(repos[0].name);
  }, [repos, evtRepo, subRepo]);

  useEffect(() => {
    if (!subOwnerId) {
      if (subOwnerKind === "goal" && goals.length > 0) setSubOwnerId(goals[0].id);
      else if (subOwnerKind === "run" && runs.length > 0) setSubOwnerId(runs[0].id);
    }
  }, [subOwnerKind, goals, runs, subOwnerId]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [r, m] = await Promise.all([api.routerStatus(), api.mcpGuardStatus()]);
      setRouterData(r);
      setMcpGuard(m);
    } catch (e) {
      setBanner({ kind: "err", text: (e as Error).message });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const runAction = async (key: string, fn: () => Promise<string | void>) => {
    setBusyKey(key);
    setBanner(null);
    try {
      const msg = await fn();
      if (msg) setBanner({ kind: "ok", text: msg });
      await loadAll();
      onRefreshGlobal();
    } catch (e) {
      setBanner({ kind: "err", text: (e as Error).message });
    } finally {
      setBusyKey(null);
    }
  };

  const stats = routerData?.stats;

  const eventGroups: RouterEventGroup[] = useMemo(() => {
    if (!routerData) return [];
    const base: RouterEventGroup[] =
      routerData.event_groups && routerData.event_groups.length > 0
        ? routerData.event_groups
        : (() => {
            const map = new Map<string, RouterEventGroup>();
            for (const e of routerData.events || []) {
              const scope = e.goal_id ? `goal:${e.goal_id}` : `repo:${e.repo_name}`;
              const gk = `${scope}:${e.kind}:${e.disposition}`;
              const ex = map.get(gk);
              if (!ex) {
                map.set(gk, {
                  group_key: gk,
                  repo_name: e.repo_name,
                  goal_id: e.goal_id || null,
                  kind: e.kind,
                  disposition: e.disposition,
                  count: 1,
                  latest_at: e.created_at,
                  latest_title: e.title,
                  latest_detail: e.disposition_detail,
                  events: [e],
                });
              } else {
                ex.count += 1;
                if (ex.events.length < 15) ex.events.push(e);
              }
            }
            return Array.from(map.values());
          })();
    if (dispFilter === "all") return base;
    if (dispFilter === "filtered_noise") {
      return base.filter((g) => g.disposition === "filtered_noise" || g.disposition === "unmatched");
    }
    return base.filter((g) => g.disposition === dispFilter);
  }, [routerData, dispFilter]);

  return (
    <div className="space-y-4">
      {/* Header Banner */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <Radio className="w-5 h-5 text-violet-400" />
              <h2 className="text-lg font-semibold text-white">
                Super-Agent Event Router &amp; MCP Guard
              </h2>
              <span className="text-[11px] px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 font-medium">
                Zero-Tool Router Active
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-1 max-w-3xl">
              Level 3 Super-Agent Runtime: silently filters routine noise, issues SHA-256{" "}
              <span className="text-slate-200 font-medium">Immutable Mandate Tickets</span> for actionable events,
              routes PR/CI replies via <span className="text-slate-200 font-medium">Pass-Through Thread Subscriptions</span>{" "}
              directly to the owning worker, and hard-blocks dynamic{" "}
              <span className="text-slate-200 font-medium">MCP Tool-Poisoning (&ldquo;Rug-Pull&rdquo;)</span> mutations before execution.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() =>
                runAction("scan", async () => {
                  const res = await api.scanRouterWatchers();
                  return `Scanned ${res.repos_watched} local repo(s) & SARIF feed — ${res.new_events_count} new event(s).`;
                })
              }
              disabled={busyKey !== null}
              className="px-3 py-1.5 rounded-lg border border-violet-500/40 bg-violet-600/20 hover:bg-violet-600/30 text-violet-200 text-xs font-medium flex items-center gap-1.5"
            >
              <Zap className="w-3.5 h-3.5" />
              Scan Watchers Now
            </button>
            <button
              onClick={() => void loadAll()}
              disabled={loading}
              className="px-3 py-1.5 rounded-lg border border-slate-700 bg-slate-800/80 hover:bg-slate-800 text-slate-200 text-xs flex items-center gap-1.5"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </div>
        </div>

        {/* KPI strip */}
        {stats && (
          <div className="mt-3 pt-3 border-t border-slate-800/80 flex flex-wrap items-center gap-2 text-[11px]">
            <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
              {stats.rules_enabled} active rule(s)
            </span>
            <span className="px-2 py-0.5 rounded bg-slate-800 text-emerald-300 border border-emerald-500/20">
              {stats.events_filtered_silently} noise filtered silently
            </span>
            <span className="px-2 py-0.5 rounded bg-slate-800 text-amber-300 border border-amber-500/20">
              {stats.tickets_pending} pending Mandate ticket(s)
            </span>
            <span className="px-2 py-0.5 rounded bg-slate-800 text-sky-300 border border-sky-500/20">
              {stats.active_subscriptions} PR subscription(s) · {stats.pass_through_messages} pass-through msg(s)
            </span>
            <span
              className={`px-2 py-0.5 rounded border ${
                (mcpGuard?.open_alerts_count || 0) > 0
                  ? "bg-rose-500/15 text-rose-300 border-rose-500/30 font-semibold"
                  : "bg-slate-800 text-emerald-300 border-emerald-500/20"
              }`}
            >
              {mcpGuard?.open_alerts_count || 0} open MCP rug-pull alert(s)
            </span>
          </div>
        )}
      </div>

      {banner && (
        <div
          className={`rounded-lg border px-3 py-2 text-xs ${
            banner.kind === "ok"
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
              : "border-rose-500/40 bg-rose-500/10 text-rose-200"
          }`}
        >
          {banner.text}
        </div>
      )}

      {/* Sub-navigation Tabs */}
      <div className="flex flex-wrap items-center gap-2">
        <button
          onClick={() => setTab("router")}
          className={`px-3 py-1.5 rounded-lg text-xs font-medium border flex items-center gap-1.5 ${
            tab === "router"
              ? "bg-violet-500/15 border-violet-500/40 text-violet-200"
              : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
          }`}
        >
          <Radio className="w-3.5 h-3.5" />
          Routing Rules &amp; Telemetry ({stats?.rules_enabled ?? 0})
        </button>
        <button
          onClick={() => setTab("subscriptions")}
          className={`px-3 py-1.5 rounded-lg text-xs font-medium border flex items-center gap-1.5 ${
            tab === "subscriptions"
              ? "bg-sky-500/15 border-sky-500/40 text-sky-200"
              : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
          }`}
        >
          <GitPullRequest className="w-3.5 h-3.5" />
          PR Thread Subscriptions ({stats?.active_subscriptions ?? 0})
        </button>
        <button
          onClick={() => setTab("mcp_guard")}
          className={`px-3 py-1.5 rounded-lg text-xs font-medium border flex items-center gap-1.5 ${
            tab === "mcp_guard"
              ? "bg-rose-500/15 border-rose-500/40 text-rose-200"
              : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
          }`}
        >
          <ShieldAlert className="w-3.5 h-3.5" />
          MCP Rug-Pull Guard ({mcpGuard?.servers.length ?? 0})
        </button>
      </div>

      {/* TAB 1: Event Router & Mandate Tickets */}
      {tab === "router" && routerData && (
        <div className="space-y-4">
          {/* Action bar */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => setShowNewRule((v) => !v)}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200 flex items-center gap-1.5"
            >
              <Plus className="w-3.5 h-3.5" />
              New Router Rule
            </button>
            <button
              onClick={() => setShowIngest((v) => !v)}
              className="px-3 py-1.5 rounded-lg bg-violet-600/20 hover:bg-violet-600/30 border border-violet-500/40 text-xs text-violet-200 flex items-center gap-1.5"
            >
              <Send className="w-3.5 h-3.5" />
              Simulate / Ingest Event
            </button>
          </div>

          {/* New Rule Form */}
          {showNewRule && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4 space-y-3">
              <div className="text-xs font-semibold text-white">Create Zero-Tool Router Rule</div>
              <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                <input
                  value={ruleName}
                  onChange={(e) => setRuleName(e.target.value)}
                  placeholder="Rule name (e.g. Release Security Gate)"
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
                <select
                  value={ruleKind}
                  onChange={(e) => setRuleKind(e.target.value as typeof ruleKind)}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                >
                  <option value="git_commit">git_commit</option>
                  <option value="sarif_regression">sarif_regression</option>
                  <option value="pr_comment">pr_comment</option>
                  <option value="ci_failure">ci_failure</option>
                  <option value="any">any</option>
                </select>
                <input
                  value={ruleRepo}
                  onChange={(e) => setRuleRepo(e.target.value)}
                  placeholder="Repo name (blank = all)"
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
                <input
                  value={ruleBranch}
                  onChange={(e) => setRuleBranch(e.target.value)}
                  placeholder="Branch glob (e.g. main, *)"
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3 items-center">
                <input
                  value={ruleIgnores}
                  onChange={(e) => setRuleIgnores(e.target.value)}
                  placeholder="Ignore patterns (comma-separated)"
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
                <label className="flex items-center gap-2 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={ruleAllowEdits}
                    onChange={(e) => setRuleAllowEdits(e.target.checked)}
                    className="rounded border-slate-600 bg-slate-900"
                  />
                  Mandate allows edits (unchecked = kernel --ro-bind)
                </label>
                {ruleAllowEdits && (
                  <input
                    value={ruleWriteGlobs}
                    onChange={(e) => setRuleWriteGlobs(e.target.value)}
                    placeholder="Allowed write globs (e.g. src/**, tests/**)"
                    className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                  />
                )}
              </div>
              <div className="flex justify-end gap-2">
                <button
                  onClick={() => setShowNewRule(false)}
                  className="px-3 py-1.5 rounded-lg text-xs text-slate-400 hover:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  disabled={!ruleName.trim() || busyKey !== null}
                  onClick={() =>
                    runAction("create_rule", async () => {
                      await api.createRouterRule({
                        name: ruleName.trim(),
                        event_kind: ruleKind,
                        repo_name: ruleRepo.trim() || null,
                        branch_pattern: ruleBranch.trim() || "*",
                        ignore_patterns: ruleIgnores
                          .split(",")
                          .map((s) => s.trim())
                          .filter(Boolean),
                        mandate_allow_edits: ruleAllowEdits,
                        mandate_allowed_write_globs: ruleAllowEdits
                          ? ruleWriteGlobs
                              .split(",")
                              .map((s) => s.trim())
                              .filter(Boolean)
                          : [],
                      });
                      setRuleName("");
                      setShowNewRule(false);
                      return "Router rule created.";
                    })
                  }
                  className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-medium"
                >
                  Save Rule
                </button>
              </div>
            </div>
          )}

          {/* Simulate / Ingest Event Drawer */}
          {showIngest && (
            <div className="rounded-xl border border-violet-500/30 bg-slate-900/90 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-semibold text-violet-200">
                  Simulate / Ingest Inbound Event (Tests Noise Filter, Mandate Tickets &amp; Pass-Through Routing)
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="text-slate-500">Presets:</span>
                  <button
                    type="button"
                    onClick={() => {
                      setEvtKind("git_commit");
                      setEvtBranch("main");
                      setEvtThreadRef("");
                      setEvtSeverity("low");
                      setEvtTitle("docs: polish changelog [skip ci]");
                      setEvtBody("Minor documentation update — should be filtered silently.");
                    }}
                    className="px-2 py-0.5 rounded border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-300"
                  >
                    Noise ([skip ci])
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setEvtKind("git_commit");
                      setEvtBranch("main");
                      setEvtThreadRef("");
                      setEvtSeverity("high");
                      setEvtTitle("feat: harden JWT signature verification middleware");
                      setEvtBody("Updated HMAC verification path in auth middleware.");
                    }}
                    className="px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 hover:bg-amber-500/20 text-amber-200"
                  >
                    Actionable Commit
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setEvtKind("sarif_regression");
                      setEvtBranch("main");
                      setEvtThreadRef("SQLI-001");
                      setEvtSeverity("critical");
                      setEvtTitle("[CRITICAL] SQLI-001 in src/db/queries.py");
                      setEvtBody("Unsanitized user parameter interpolated directly into SQL execute().");
                    }}
                    className="px-2 py-0.5 rounded border border-rose-500/40 bg-rose-500/10 hover:bg-rose-500/20 text-rose-200"
                  >
                    Critical SARIF
                  </button>
                </div>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                <select
                  value={evtKind}
                  onChange={(e) => setEvtKind(e.target.value as typeof evtKind)}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                >
                  <option value="git_commit">git_commit</option>
                  <option value="sarif_regression">sarif_regression</option>
                  <option value="pr_comment">pr_comment</option>
                  <option value="ci_failure">ci_failure</option>
                </select>
                <input
                  value={evtRepo}
                  onChange={(e) => setEvtRepo(e.target.value)}
                  placeholder="Repository name"
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
                <input
                  value={evtBranch}
                  onChange={(e) => setEvtBranch(e.target.value)}
                  placeholder="Branch (e.g. main)"
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
                <input
                  value={evtThreadRef}
                  onChange={(e) => setEvtThreadRef(e.target.value)}
                  placeholder="Thread ref / PR URL (for pass-through)"
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
              </div>
              <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                <input
                  value={evtTitle}
                  onChange={(e) => setEvtTitle(e.target.value)}
                  placeholder="Event title (e.g. 'feat: change auth middleware' or 'docs: typo [skip ci]')"
                  className="md:col-span-3 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
                <select
                  value={evtSeverity}
                  onChange={(e) => setEvtSeverity(e.target.value as typeof evtSeverity)}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                >
                  <option value="critical">critical</option>
                  <option value="high">high</option>
                  <option value="medium">medium</option>
                  <option value="low">low</option>
                </select>
              </div>
              <textarea
                rows={2}
                value={evtBody}
                onChange={(e) => setEvtBody(e.target.value)}
                placeholder="Event body / commit diff summary / review comment..."
                className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
              />
              <div className="flex justify-end gap-2">
                <button
                  onClick={() => setShowIngest(false)}
                  className="px-3 py-1.5 rounded-lg text-xs text-slate-400 hover:text-slate-200"
                >
                  Close
                </button>
                <button
                  disabled={!evtRepo.trim() || !evtTitle.trim() || busyKey !== null}
                  onClick={() =>
                    runAction("ingest", async () => {
                      const res = await api.ingestRouterEvent({
                        kind: evtKind,
                        repo_name: evtRepo.trim(),
                        branch: evtBranch.trim(),
                        thread_ref: evtThreadRef.trim(),
                        title: evtTitle.trim(),
                        body: evtBody.trim(),
                        severity: evtSeverity,
                      });
                      setEvtTitle("");
                      setEvtBody("");
                      return `Disposition: ${res.event.disposition} — ${res.event.disposition_detail}`;
                    })
                  }
                  className="px-3 py-1.5 rounded-lg bg-violet-600 hover:bg-violet-500 text-white text-xs font-medium"
                >
                  Ingest Event
                </button>
              </div>
            </div>
          )}

          {/* Option A Single-Inbox Handoff Strip (no duplicate decision queue here) */}
          {(stats?.tickets_pending ?? 0) > 0 && (
            <div className="rounded-xl border border-amber-500/35 bg-amber-500/10 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="flex items-center gap-2 text-amber-100">
                <Inbox className="w-4 h-4 text-amber-300 shrink-0" />
                <span>
                  <strong>{stats?.tickets_pending}</strong> pending Mandate Ticket(s) (bursts coalesced by rule &amp;
                  repo) are queued in <strong>Attention Inbox</strong> for approval.
                </span>
              </div>
              {onOpenInbox && (
                <button
                  type="button"
                  onClick={onOpenInbox}
                  className="px-3 py-1.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/40 text-amber-100 font-medium inline-flex items-center gap-1.5"
                >
                  Triage in Attention Inbox <ExternalLink className="w-3 h-3" />
                </button>
              )}
            </div>
          )}

          {/* Router Rules Table */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2.5">
            <h3 className="text-sm font-semibold text-white">
              Zero-Tool Router Rules ({routerData.rules.length})
            </h3>
            <div className="space-y-2">
              {routerData.rules.map((r) => (
                <div
                  key={r.id}
                  className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 flex flex-wrap items-center justify-between gap-3 text-xs"
                >
                  <div className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-white">{r.name}</span>
                      <span className="px-1.5 py-0.5 rounded bg-violet-500/15 text-violet-300 border border-violet-500/30 text-[10px]">
                        {r.event_kind}
                      </span>
                      <span className="text-[11px] text-slate-400">
                        repo: {r.repo_name || "*"} · branch: {r.branch_pattern}
                      </span>
                      <span className="text-[11px] text-slate-400">
                        mandate: {r.mandate_allow_edits ? `edits (${r.mandate_allowed_write_globs.join(", ") || "all"})` : "kernel --ro-bind"}
                      </span>
                    </div>
                    {r.ignore_patterns.length > 0 && (
                      <div className="text-[11px] text-slate-500">
                        Silent noise filters: {r.ignore_patterns.join(", ")}
                      </div>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      disabled={busyKey !== null}
                      onClick={() =>
                        runAction(`toggle:${r.id}`, async () => {
                          await api.toggleRouterRule(r.id, !r.enabled);
                          return `Rule ${!r.enabled ? "enabled" : "paused"}.`;
                        })
                      }
                      className={`px-2.5 py-1 rounded border text-[11px] ${
                        r.enabled
                          ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-300"
                          : "bg-slate-800 border-slate-700 text-slate-400"
                      }`}
                    >
                      {r.enabled ? "Enabled" : "Paused"}
                    </button>
                    <button
                      disabled={busyKey !== null}
                      onClick={() =>
                        runAction(`del_rule:${r.id}`, async () => {
                          await api.deleteRouterRule(r.id);
                          return "Rule deleted.";
                        })
                      }
                      className="p-1.5 rounded bg-slate-800 hover:bg-rose-900/40 text-slate-400 hover:text-rose-300 border border-slate-700"
                      title="Delete rule"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Consolidated Event Telemetry Rollup Log */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-white">
                  Consolidated Event Telemetry ({eventGroups.length} stream(s) · {routerData.events.length} raw)
                </h3>
                <p className="text-[11px] text-slate-400">
                  Bursty commits, SARIF scans, and PR events roll up by Goal / Repository and category so one noisy task never floods the log.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                {(
                  [
                    ["all", "All"],
                    ["ticket_issued", "Ticket Issued"],
                    ["pass_through_routed", "Pass-Through"],
                    ["filtered_noise", "Noise Filtered"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setDispFilter(key)}
                    className={`rounded-md border px-2 py-0.5 font-medium transition ${
                      dispFilter === key
                        ? "border-violet-500/50 bg-violet-500/15 text-violet-200"
                        : "border-slate-800 bg-slate-950/60 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {eventGroups.length === 0 ? (
              <p className="text-xs text-slate-500">No events recorded for this filter yet.</p>
            ) : (
              <div className="space-y-1.5 max-h-72 overflow-y-auto pr-1">
                {eventGroups.map((g) => {
                  const expanded = Boolean(expandedEvtGroups[g.group_key]);
                  return (
                    <div
                      key={g.group_key}
                      className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-xs space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 min-w-0">
                          <span
                            className={`text-[10px] font-semibold uppercase px-1.5 py-0.5 rounded border ${
                              g.disposition === "ticket_issued"
                                ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                                : g.disposition === "pass_through_routed"
                                  ? "bg-sky-500/15 text-sky-300 border-sky-500/30"
                                  : "bg-slate-800 text-slate-400 border-slate-700"
                            }`}
                          >
                            {g.disposition.replace(/_/g, " ")}
                          </span>
                          {g.count > 1 && (
                            <span className="rounded-full border border-violet-500/35 bg-violet-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-violet-200">
                              x{g.count}
                            </span>
                          )}
                          <span className="rounded bg-slate-800/90 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                            {g.kind}
                          </span>
                          {g.goal_id ? (
                            <button
                              type="button"
                              onClick={() => onOpenGoal(g.goal_id!)}
                              className="inline-flex items-center gap-1 text-violet-300 hover:underline font-medium"
                            >
                              <Target className="w-3 h-3" /> {g.goal_id}
                            </button>
                          ) : (
                            <span className="text-slate-300 font-medium">{g.repo_name}</span>
                          )}
                          <span className="text-white truncate">{g.latest_title}</span>
                        </div>
                        <div className="flex items-center gap-2">
                          <span className="text-[11px] text-slate-500">{g.latest_detail}</span>
                          {g.count > 1 && (
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedEvtGroups((prev) => ({ ...prev, [g.group_key]: !prev[g.group_key] }))
                              }
                              className="inline-flex items-center gap-0.5 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] text-slate-300 hover:bg-slate-800"
                            >
                              {expanded ? (
                                <>
                                  <ChevronDown className="w-3 h-3" /> Hide
                                </>
                              ) : (
                                <>
                                  <ChevronRight className="w-3 h-3" /> Show ({g.events.length})
                                </>
                              )}
                            </button>
                          )}
                        </div>
                      </div>
                      {expanded && g.count > 1 && (
                        <div className="space-y-1 border-t border-slate-800/80 pt-2 pl-2">
                          {g.events.map((ev) => (
                            <div
                              key={ev.id}
                              className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-300"
                            >
                              <span className="truncate">• {ev.title}</span>
                              <span className="text-[10px] text-slate-500">{ev.disposition_detail}</span>
                            </div>
                          ))}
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

      {/* TAB 2: PR Thread Subscriptions (Pass-Through) */}
      {tab === "subscriptions" && routerData && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <div className="text-xs font-semibold text-white flex items-center gap-1.5">
              <GitPullRequest className="w-4 h-4 text-sky-400" />
              Bind Pass-Through PR / Branch Thread Subscription
            </div>
            <p className="text-xs text-slate-400">
              Live Worktree PRs automatically register here. Follow-up review comments and CI failures matching a subscribed PR URL or branch route directly to the owning Run/Goal worker without waking the Router.
            </p>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Repository</label>
                <input
                  value={subRepo}
                  onChange={(e) => setSubRepo(e.target.value)}
                  placeholder="Repo name"
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">PR URL or Thread Ref</label>
                <input
                  value={subRef}
                  onChange={(e) => setSubRef(e.target.value)}
                  placeholder="PR URL or thread ref (e.g. pr#42)"
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Worktree Branch</label>
                <input
                  value={subBranch}
                  onChange={(e) => setSubBranch(e.target.value)}
                  placeholder="Worktree branch"
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                />
              </div>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 items-end">
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Owner Kind</label>
                <select
                  value={subOwnerKind}
                  onChange={(e) => {
                    setSubOwnerKind(e.target.value as "goal" | "run");
                    setSubOwnerId("");
                  }}
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                >
                  <option value="goal">Owner: Goal Campaign</option>
                  <option value="run">Owner: Run Worker</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-slate-400">Owning Worker</label>
                <select
                  value={subOwnerId}
                  onChange={(e) => setSubOwnerId(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                >
                  {subOwnerKind === "goal"
                    ? goals.map((g) => (
                        <option key={g.id} value={g.id}>
                          {g.title.slice(0, 44)} ({g.id})
                        </option>
                      ))
                    : runs.slice(0, 30).map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.asset_name.slice(0, 36)} ({r.id})
                        </option>
                      ))}
                </select>
              </div>
              <div className="flex justify-end">
                <button
                  disabled={!subRepo.trim() || !subRef.trim() || !subOwnerId || busyKey !== null}
                  onClick={() =>
                    runAction("create_sub", async () => {
                      await api.createSubscription({
                        repo_name: subRepo.trim(),
                        thread_ref: subRef.trim(),
                        branch: subBranch.trim(),
                        owner_kind: subOwnerKind,
                        owner_id: subOwnerId,
                      });
                      setSubRef("");
                      setSubBranch("");
                      return "Pass-Through Thread Subscription registered.";
                    })
                  }
                  className="px-3.5 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-xs font-medium"
                >
                  Bind Thread Subscription
                </button>
              </div>
            </div>
          </div>

          <div className="space-y-2.5">
            {routerData.subscriptions.length === 0 ? (
              <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-center text-xs text-slate-400">
                No active PR thread subscriptions yet. Create a Worktree PR or bind a thread above.
              </div>
            ) : (
              routerData.subscriptions.map((s) => (
                <div
                  key={s.id}
                  className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-2"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[10px] font-semibold uppercase px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                          PASS-THROUGH · {s.owner_kind.toUpperCase()}
                        </span>
                        <span className="text-sm font-semibold text-white">{s.thread_ref}</span>
                        <span className="text-xs text-slate-400 flex items-center gap-1">
                          <GitBranch className="w-3 h-3" />
                          {s.repo_name}
                          {s.branch ? ` / ${s.branch}` : ""}
                        </span>
                      </div>
                      <div className="text-xs text-slate-400">
                        Owner:{" "}
                        <button
                          onClick={() =>
                            s.owner_kind === "goal" ? onOpenGoal(s.owner_id) : onOpenRun(s.owner_id)
                          }
                          className="text-sky-300 hover:underline font-mono"
                        >
                          {s.owner_id}
                        </button>{" "}
                        · {s.messages_routed} message(s) routed directly
                        {s.last_delivery_status ? ` · ${s.last_delivery_status}` : ""}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        disabled={busyKey !== null}
                        onClick={() =>
                          runAction(`deliver:${s.id}`, async () => {
                            const res = await api.deliverSubscription(s.id, {
                              event_kind: "pr_comment",
                              author: "reviewer",
                              title: "Please add a unit test for edge cases",
                              body: "Simulated PR review comment delivered via Pass-Through Thread Subscription.",
                            });
                            return `Pass-Through (${res.delivery_mode}): ${res.detail}`;
                          })
                        }
                        className="px-2.5 py-1.5 rounded-lg bg-sky-600/20 hover:bg-sky-600/30 border border-sky-500/40 text-sky-200 text-xs flex items-center gap-1"
                      >
                        <Send className="w-3 h-3" />
                        Deliver Test Review Comment
                      </button>
                      <button
                        disabled={busyKey !== null}
                        onClick={() =>
                          runAction(`del_sub:${s.id}`, async () => {
                            await api.deleteSubscription(s.id);
                            return "Thread subscription removed.";
                          })
                        }
                        className="p-1.5 rounded-lg bg-slate-800 hover:bg-rose-900/40 border border-slate-700 text-slate-400 hover:text-rose-300"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                  {s.recent_deliveries && s.recent_deliveries.length > 0 && (
                    <div className="mt-2 pt-2 border-t border-slate-800/80 space-y-1">
                      <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                        Recent Pass-Through Deliveries ({s.recent_deliveries.length})
                      </div>
                      {s.recent_deliveries.slice(0, 4).map((d, idx) => (
                        <div
                          key={`${s.id}-del-${idx}`}
                          className="rounded bg-slate-950/70 border border-slate-800/70 px-2.5 py-1.5 text-[11px] flex flex-wrap items-center justify-between gap-2"
                        >
                          <div className="flex flex-wrap items-center gap-2 min-w-0">
                            <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 font-mono text-[10px]">
                              {d.delivery_mode}
                            </span>
                            <span className="text-slate-300 font-medium">{d.author || "reviewer"}:</span>
                            <span className="text-white truncate">{d.title}</span>
                          </div>
                          <span className="text-[10px] text-slate-500">{d.detail}</span>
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

      {/* TAB 3: Runtime MCP Tool-Poisoning ('Rug-Pull') Guard */}
      {tab === "mcp_guard" && mcpGuard && (
        <div className="space-y-4">
          <div className="rounded-xl border border-rose-500/30 bg-slate-900/80 p-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="text-sm font-semibold text-white flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                Runtime MCP Tool-Poisoning (&ldquo;Rug-Pull&rdquo;) Guard
              </div>
              <p className="text-xs text-slate-400 mt-0.5 max-w-2xl">
                Pins canonical SHA-256 digests of every registered MCP server&rsquo;s tool schemas and descriptions.
                Before any <span className="font-mono text-slate-300">tools/call</span> executes, live definitions are re-verified; silent schema mutations are hard-blocked with HTTP 403 and escalated to the Attention Inbox.
              </p>
            </div>
            <button
              disabled={busyKey !== null}
              onClick={() =>
                runAction("mcp_selftest", async () => {
                  const res = await api.mcpGuardSelftest();
                  setSelftest(res);
                  return res.passed
                    ? "MCP Rug-Pull Self-Test PASSED: poisoned schema intercepted BEFORE tools/call executed!"
                    : "MCP Rug-Pull Self-Test FAILED — inspect output.";
                })
              }
              className="px-3.5 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-medium flex items-center gap-1.5"
            >
              <ShieldAlert className="w-3.5 h-3.5" />
              {busyKey === "mcp_selftest" ? "Running Live Probe..." : "Run Live Rug-Pull Self-Test"}
            </button>
          </div>

          {selftest && (
            <div
              className={`rounded-xl border p-4 space-y-2 text-xs ${
                selftest.passed
                  ? "border-emerald-500/40 bg-emerald-500/10"
                  : "border-rose-500/40 bg-rose-500/10"
              }`}
            >
              <div className="flex flex-wrap items-center gap-2 font-semibold text-white">
                <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                Live MCP Rug-Pull Self-Test: {selftest.passed ? "PASSED" : "FAILED"}
                <span className="text-[11px] font-mono text-slate-300">
                  pinned sha256:{selftest.pinned_sha256.slice(0, 14)}
                </span>
              </div>
              <div className="flex flex-wrap gap-3 text-[11px] text-slate-200">
                <span>Blocked Before Call: <strong>{selftest.blocked_before_call ? "YES" : "NO"}</strong></span>
                <span>Poisoned Tool Executed: <strong>{selftest.poisoned_tool_executed ? "YES (BAD)" : "NO (0 executions)"}</strong></span>
                {selftest.alert?.poisoning_indicators?.length ? (
                  <span>Indicators: <strong>{selftest.alert.poisoning_indicators.join(", ")}</strong></span>
                ) : null}
              </div>
              {selftest.alert && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2 pt-1 font-mono text-[11px]">
                  <div className="rounded bg-slate-950/70 p-2 border border-slate-800 text-emerald-300">
                    <div className="text-slate-400 mb-0.5">Pinned Baseline Description:</div>
                    {selftest.alert.before_description}
                  </div>
                  <div className="rounded bg-slate-950/70 p-2 border border-rose-500/30 text-rose-300">
                    <div className="text-slate-400 mb-0.5">Intercepted Mutated Description:</div>
                    {selftest.alert.after_description}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Option A Single-Inbox Handoff for Open MCP Alerts */}
          {mcpGuard.open_alerts_count > 0 && (
            <div className="rounded-xl border border-rose-500/35 bg-rose-500/10 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="flex items-center gap-2 text-rose-100">
                <Inbox className="w-4 h-4 text-rose-300 shrink-0" />
                <span>
                  <strong>{mcpGuard.open_alerts_count}</strong> open MCP schema-drift alert(s) escalated to{" "}
                  <strong>Attention Inbox</strong> with inline schema diff, Re-Pin, and Disable controls.
                </span>
              </div>
              {onOpenInbox && (
                <button
                  type="button"
                  onClick={onOpenInbox}
                  className="px-3 py-1.5 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 border border-rose-400/40 text-rose-100 font-medium inline-flex items-center gap-1.5"
                >
                  Triage in Attention Inbox <ExternalLink className="w-3 h-3" />
                </button>
              )}
            </div>
          )}

          {/* Pinned MCP Servers */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-white">
                Registered MCP Servers ({mcpGuard.servers.length})
              </h3>
              <button
                type="button"
                onClick={() => setShowAddMcp((v) => !v)}
                className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200 flex items-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" />
                Register MCP Server
              </button>
            </div>

            {showAddMcp && (
              <div className="rounded-lg border border-slate-700/80 bg-slate-950/80 p-3 space-y-2.5 text-xs">
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">Server Name</label>
                    <input
                      value={mcpName}
                      onChange={(e) => setMcpName(e.target.value)}
                      placeholder="e.g. GitHub MCP or Local Docs MCP"
                      className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">Transport</label>
                    <select
                      value={mcpTransport}
                      onChange={(e) => setMcpTransport(e.target.value as "stdio" | "http")}
                      className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                    >
                      <option value="stdio">stdio (bwrap read-only sandboxed)</option>
                      <option value="http">http (JSON-RPC 2.0 endpoint)</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] text-slate-400">
                      {mcpTransport === "stdio" ? "Command argv (space-separated)" : "Endpoint URL"}
                    </label>
                    {mcpTransport === "stdio" ? (
                      <input
                        value={mcpCmd}
                        onChange={(e) => setMcpCmd(e.target.value)}
                        placeholder="e.g. python3 /path/to/mcp_server.py"
                        className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs font-mono text-slate-200"
                      />
                    ) : (
                      <input
                        value={mcpUrl}
                        onChange={(e) => setMcpUrl(e.target.value)}
                        placeholder="http://127.0.0.1:8080/mcp"
                        className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs font-mono text-slate-200"
                      />
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <input
                    value={mcpDesc}
                    onChange={(e) => setMcpDesc(e.target.value)}
                    placeholder="Optional description..."
                    className="flex-1 min-w-[200px] bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200"
                  />
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setShowAddMcp(false)}
                      className="px-2.5 py-1 text-slate-400 hover:text-slate-200"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={
                        !mcpName.trim() ||
                        (mcpTransport === "stdio" ? !mcpCmd.trim() : !mcpUrl.trim()) ||
                        busyKey !== null
                      }
                      onClick={() =>
                        runAction("add_mcp", async () => {
                          const created = await api.createMcpServer({
                            name: mcpName.trim(),
                            transport: mcpTransport,
                            command: mcpTransport === "stdio" ? mcpCmd.trim().split(/\s+/) : undefined,
                            url: mcpTransport === "http" ? mcpUrl.trim() : undefined,
                            description: mcpDesc.trim(),
                          });
                          setMcpName("");
                          setMcpCmd("");
                          setMcpUrl("");
                          setMcpDesc("");
                          setShowAddMcp(false);
                          return `Registered & SHA-256 pinned MCP server '${created.name}' (${created.tools.length} tool(s)).`;
                        })
                      }
                      className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-medium"
                    >
                      Register &amp; Pin SHA-256
                    </button>
                  </div>
                </div>
              </div>
            )}

            {mcpGuard.servers.length === 0 ? (
              <p className="text-xs text-slate-400">
                No external MCP servers registered yet. Click <strong>Register MCP Server</strong> above to pin an external stdio/HTTP MCP server, or run the Live Rug-Pull Self-Test.
              </p>
            ) : (
              <div className="space-y-2">
                {mcpGuard.servers.map((s) => (
                  <div
                    key={s.server_id}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div className="space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`text-[10px] font-semibold uppercase px-1.5 py-0.5 rounded border ${
                            s.status === "verified"
                              ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                              : s.status === "rug_pull_blocked"
                                ? "bg-rose-500/20 text-rose-300 border-rose-500/40"
                                : "bg-slate-800 text-slate-400 border-slate-700"
                          }`}
                        >
                          {s.status.replace(/_/g, " ")}
                        </span>
                        <span className="font-semibold text-white">{s.name}</span>
                        <span className="text-slate-400">({s.transport} · {s.tool_count} tool(s))</span>
                        {s.manifest_sha256 && (
                          <span className="font-mono text-[11px] text-slate-500">
                            sha256:{s.manifest_sha256.slice(0, 12)}
                          </span>
                        )}
                      </div>
                      {s.last_error && <div className="text-[11px] text-rose-300">{s.last_error}</div>}
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        disabled={busyKey !== null}
                        onClick={() =>
                          runAction(`sync:${s.server_id}`, async () => {
                            await api.syncMcpServer(s.server_id);
                            return `Verified live schema for '${s.name}'.`;
                          })
                        }
                        className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-xs"
                      >
                        Verify Now
                      </button>
                      <button
                        disabled={busyKey !== null}
                        onClick={() =>
                          runAction(`repin_srv:${s.server_id}`, async () => {
                            await api.repinMcpServer(s.server_id);
                            return `Re-pinned SHA-256 manifest for '${s.name}'.`;
                          })
                        }
                        className="px-2.5 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/40 text-emerald-200 text-xs"
                      >
                        Re-Pin
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
