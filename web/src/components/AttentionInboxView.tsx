import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  FolderGit2,
  GitBranch,
  Inbox,
  Layers,
  List,
  Loader2,
  MessageSquare,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Target,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type {
  AttentionCategory,
  AttentionInboxGroup,
  AttentionInboxItem,
  AttentionInboxResponse,
  AttentionItemKind,
  MandateTicketOccurrence,
} from "../types";

interface Props {
  onOpenGoal: (goalId: string) => void;
  onOpenRun: (runId: string) => void;
  onOpenSecurity: () => void;
  onOpenRouter?: (tab?: "router" | "subscriptions" | "mcp_guard") => void;
  onOpenLearning?: () => void;
  onOpenControlPlane?: () => void;
  onChanged: () => void;
}

const PRIORITY_ORDER: Record<AttentionInboxItem["priority"], number> = {
  critical: 0,
  high: 1,
  medium: 2,
};

function priorityStyle(p: AttentionInboxItem["priority"]): string {
  if (p === "critical") return "border-rose-600/60 bg-rose-500/20 text-rose-200";
  if (p === "high") return "border-amber-500/60 bg-amber-500/15 text-amber-200";
  return "border-sky-500/50 bg-sky-500/15 text-sky-200";
}

function kindLabel(k: AttentionItemKind): string {
  if (k === "security_alert") return "Security Alert";
  if (k === "goal_approval") return "Goal Approval";
  if (k === "install_approval") return "Install Gate";
  if (k === "run_input") return "Awaiting Reply";
  if (k === "router_ticket") return "Mandate Ticket";
  if (k === "learning_proposal") return "Evolution Proposal";
  if (k === "control_plane_upgrade") return "App Upgrade";
  return "Verified Diff";
}

function categoryLabel(c?: AttentionCategory): string {
  if (c === "security") return "Security Alerts";
  if (c === "approvals") return "Approvals & Mandates";
  if (c === "agent_output") return "Replies & Ready Diffs";
  if (c === "learning") return "Evolution Proposals";
  return "Decisions";
}

function buildSubtitleFromItems(items: AttentionInboxItem[]): string {
  const counts: Record<string, number> = {};
  let coalescedExtra = 0;
  for (const it of items) {
    counts[it.kind] = (counts[it.kind] || 0) + 1;
    const occ = Number(it.meta?.occurrence_count || 1);
    if (occ > 1) coalescedExtra += occ - 1;
  }
  const labels: Record<string, [string, string]> = {
    security_alert: ["security alert", "security alerts"],
    goal_approval: ["goal gate", "goal gates"],
    install_approval: ["install gate", "install gates"],
    router_ticket: ["Mandate ticket", "Mandate tickets"],
    run_input: ["reply needed", "replies needed"],
    worktree_ready: ["ready diff", "ready diffs"],
    learning_proposal: ["learning proposal", "learning proposals"],
  };
  const parts = Object.entries(counts).map(([k, n]) => {
    const [s, pl] = labels[k] || [k, `${k}s`];
    return `${n} ${n === 1 ? s : pl}`;
  });
  if (coalescedExtra > 0) parts.push(`+${coalescedExtra} coalesced event(s)`);
  return parts.join(" · ");
}

export function AttentionInboxView({
  onOpenGoal,
  onOpenRun,
  onOpenSecurity,
  onOpenRouter,
  onOpenLearning,
  onOpenControlPlane,
  onChanged,
}: Props) {
  const [data, setData] = useState<AttentionInboxResponse | null>(null);
  const [filter, setFilter] = useState<"all" | AttentionItemKind>("all");
  const [viewMode, setViewMode] = useState<"grouped" | "flat">("grouped");
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [expandedOccurrences, setExpandedOccurrences] = useState<Record<string, boolean>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const resp = await api.attentionInbox();
      setData(resp);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const runAction = async (actionKey: string, fn: () => Promise<string | void>) => {
    setBusyId(actionKey);
    setErr(null);
    setMsg(null);
    try {
      const feedback = await fn();
      await load();
      onChanged();
      if (feedback) setMsg(feedback);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const items = useMemo(
    () => (data?.items || []).filter((it) => (filter === "all" ? true : it.kind === filter)),
    [data?.items, filter]
  );

  const groups: AttentionInboxGroup[] = useMemo(() => {
    if (filter === "all" && data?.groups && data.groups.length > 0) {
      return data.groups;
    }
    const buckets = new Map<string, AttentionInboxItem[]>();
    for (const it of items) {
      const gkey =
        it.group_key ||
        (it.goal_id
          ? `goal:${it.goal_id}`
          : it.repo_name
            ? `repo:${it.repo_name}:${it.category || "approvals"}`
            : `system:${it.category || "approvals"}`);
      const arr = buckets.get(gkey) || [];
      arr.push(it);
      buckets.set(gkey, arr);
    }
    const built: AttentionInboxGroup[] = [];
    for (const [gkey, gItems] of buckets.entries()) {
      const first = gItems[0];
      let highest: AttentionInboxItem["priority"] = "medium";
      let latestAt = "";
      const countsByKind: Record<string, number> = {};
      const cats: AttentionCategory[] = [];
      let totalOcc = 0;
      for (const it of gItems) {
        if (PRIORITY_ORDER[it.priority] < PRIORITY_ORDER[highest]) highest = it.priority;
        if ((it.created_at || "") > latestAt) latestAt = it.created_at || "";
        countsByKind[it.kind] = (countsByKind[it.kind] || 0) + 1;
        const cat = (it.category || "approvals") as AttentionCategory;
        if (!cats.includes(cat)) cats.push(cat);
        totalOcc += Math.max(1, Number(it.meta?.occurrence_count || 1));
      }
      built.push({
        group_key: gkey,
        group_kind: first.group_kind || (first.goal_id ? "goal" : first.repo_name ? "repo" : "system"),
        category: (first.category || "approvals") as AttentionCategory,
        categories: cats,
        title:
          first.group_title ||
          (first.goal_title
            ? `Goal: ${first.goal_title}`
            : first.repo_name
              ? `${first.repo_name} · ${categoryLabel(first.category)}`
              : `Workspace · ${categoryLabel(first.category)}`),
        subtitle: buildSubtitleFromItems(gItems),
        goal_id: first.goal_id || null,
        goal_title: first.goal_title || null,
        repo_name: first.repo_name || null,
        highest_priority: highest,
        latest_at: latestAt,
        item_count: gItems.length,
        total_occurrences: totalOcc,
        counts_by_kind: countsByKind,
        items: gItems,
      });
    }
    built.sort((a, b) => {
      const pd = PRIORITY_ORDER[a.highest_priority] - PRIORITY_ORDER[b.highest_priority];
      if (pd !== 0) return pd;
      return (b.latest_at || "").localeCompare(a.latest_at || "");
    });
    return built;
  }, [data?.groups, filter, items]);

  const toggleGroup = (gkey: string) => {
    setExpandedGroups((prev) => ({ ...prev, [gkey]: !prev[gkey] }));
  };

  const renderItemCard = (it: AttentionInboxItem, nested = false) => {
    const isBusy = busyId === it.id;
    const alertSubtype = String(it.meta.alert_subtype || "");
    const occCount = Math.max(1, Number(it.meta.occurrence_count || 1));
    const recentOccs = Array.isArray(it.meta.recent_occurrences)
      ? (it.meta.recent_occurrences as MandateTicketOccurrence[])
      : [];
    const showOccs = Boolean(expandedOccurrences[it.id]);
    const beforeDesc = typeof it.meta.before_description === "string" ? it.meta.before_description : "";
    const afterDesc = typeof it.meta.after_description === "string" ? it.meta.after_description : "";
    const isVettedInstall = it.kind === "install_approval" && Boolean(it.meta.vetted);

    return (
      <div
        key={it.id}
        className={`flex flex-wrap items-start justify-between gap-3 rounded-xl border text-xs ${
          nested
            ? "border-slate-800/80 bg-slate-950/75 p-3"
            : "border-slate-800 bg-slate-900/70 p-4"
        }`}
      >
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase ${priorityStyle(
                it.priority
              )}`}
            >
              {it.priority}
            </span>
            <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
              {it.kind === "security_alert" && <ShieldAlert className="h-3 w-3 text-rose-400" />}
              {it.kind === "goal_approval" && <Sparkles className="h-3 w-3 text-violet-400" />}
              {it.kind === "install_approval" && <AlertTriangle className="h-3 w-3 text-amber-400" />}
              {it.kind === "run_input" && <MessageSquare className="h-3 w-3 text-sky-400" />}
              {it.kind === "worktree_ready" && <GitBranch className="h-3 w-3 text-emerald-400" />}
              {it.kind === "learning_proposal" && <Brain className="h-3 w-3 text-cyan-400" />}
              {kindLabel(it.kind)}
            </span>
            {!nested && it.goal_id && (
              <button
                type="button"
                onClick={() => onOpenGoal(it.goal_id!)}
                className="inline-flex items-center gap-1 rounded border border-violet-500/35 bg-violet-500/10 px-2 py-0.5 text-[10px] font-medium text-violet-200 hover:bg-violet-500/20"
              >
                <Target className="h-3 w-3" />
                {it.goal_title || it.goal_id}
              </button>
            )}
            {!nested && !it.goal_id && it.repo_name && (
              <span className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[10px] text-slate-300">
                <FolderGit2 className="h-3 w-3 text-sky-400" />
                {it.repo_name}
              </span>
            )}
            {occCount > 1 && (
              <button
                type="button"
                onClick={() =>
                  setExpandedOccurrences((prev) => ({ ...prev, [it.id]: !prev[it.id] }))
                }
                className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-200 hover:bg-amber-500/25"
              >
                x{occCount} coalesced events {showOccs ? "▴" : "▾"}
              </button>
            )}
            <span className="font-semibold text-white">{it.title}</span>
          </div>

          <p className="text-[11px] text-slate-300">{it.summary}</p>

          {typeof it.meta.mandate_hash === "string" && it.meta.mandate_hash && (
            <div className="font-mono text-[10px] text-emerald-300/90">
              Immutable Mandate Verified ✓ (sha256:{it.meta.mandate_hash}…)
            </div>
          )}

          {occCount > 1 && showOccs && recentOccs.length > 0 && (
            <div className="mt-1.5 space-y-1 rounded-lg border border-slate-800 bg-slate-950/90 p-2 text-[11px]">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                Coalesced Event Burst ({recentOccs.length} recent)
              </div>
              {recentOccs.map((occ) => (
                <div
                  key={occ.event_id}
                  className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-300"
                >
                  <span className="truncate">• {occ.title}</span>
                  <span className="font-mono text-[10px] text-slate-500">
                    {occ.thread_ref || occ.severity}
                  </span>
                </div>
              ))}
            </div>
          )}

          {it.kind === "security_alert" &&
            alertSubtype === "mcp_rug_pull" &&
            (beforeDesc || afterDesc) && (
              <div className="mt-1.5 grid grid-cols-1 gap-2 font-mono text-[10px] md:grid-cols-2">
                <div className="rounded border border-slate-800 bg-slate-950/90 p-2 text-slate-300">
                  <span className="text-slate-500">Pinned Baseline: </span>
                  {beforeDesc || "(empty)"}
                </div>
                <div className="rounded border border-rose-500/30 bg-slate-950/90 p-2 text-rose-300">
                  <span className="text-rose-400/80">Intercepted Mutation: </span>
                  {afterDesc || "(empty)"}
                </div>
              </div>
            )}

          {it.kind === "learning_proposal" &&
            typeof it.meta.diff_preview === "string" &&
            it.meta.diff_preview && (
              <pre className="mt-1.5 max-h-36 overflow-auto rounded-lg border border-slate-800 bg-slate-950/90 p-2 font-mono text-[10px] text-slate-300 whitespace-pre-wrap">
                {it.meta.diff_preview}
              </pre>
            )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {it.kind === "goal_approval" && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.approveGoal(it.subject_id);
                    return `Approved goal ${it.subject_id} — executing in sandbox.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
              >
                {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}
                Approve &amp; Execute
              </button>
              <button
                type="button"
                onClick={() => onOpenGoal(it.subject_id)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800"
              >
                Review Plan <ExternalLink className="h-3 w-3" />
              </button>
            </>
          )}

          {it.kind === "install_approval" && (
            <>
              {isVettedInstall && typeof it.meta.install_id === "string" && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() =>
                    void runAction(it.id, async () => {
                      await api.approveGoalInstall(it.subject_id, String(it.meta.install_id));
                      return `Approved vetted capability install for goal ${it.subject_id}.`;
                    })
                  }
                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                >
                  {isBusy ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <CheckCircle2 className="h-3 w-3" />
                  )}
                  Approve Install
                </button>
              )}
              <button
                type="button"
                onClick={() => onOpenGoal(it.subject_id)}
                className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-amber-500"
              >
                Review Install Gate <ExternalLink className="h-3 w-3" />
              </button>
            </>
          )}

          {it.kind === "run_input" && (
            <>
              <button
                type="button"
                onClick={() => onOpenRun(it.subject_id)}
                className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-sky-500"
              >
                <MessageSquare className="h-3 w-3" /> Open &amp; Reply
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.finishRunSession(it.subject_id);
                    return `Marked session ${it.subject_id} complete.`;
                  })
                }
                className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800 disabled:opacity-45"
              >
                Mark Complete
              </button>
            </>
          )}

          {it.kind === "worktree_ready" && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.applyWorktree(it.subject_id);
                    return `Applied verified worktree diff from ${it.subject_id}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
              >
                {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <CheckCircle2 className="h-3 w-3" />}
                Apply Diff
              </button>
              <button
                type="button"
                onClick={() => onOpenRun(it.subject_id)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800"
              >
                Inspect / PR <ExternalLink className="h-3 w-3" />
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.discardWorktree(it.subject_id);
                    return `Discarded worktree for ${it.subject_id}.`;
                  })
                }
                className="rounded-lg border border-rose-700/50 bg-rose-950/30 p-1.5 text-rose-200 hover:bg-rose-900/40 disabled:opacity-45"
                title="Discard worktree diff"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </>
          )}

          {it.kind === "security_alert" && alertSubtype === "sarif_finding" && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    const goal = await api.remediateSecurityFinding(it.subject_id);
                    onOpenGoal(goal.id);
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-violet-500 disabled:opacity-45"
              >
                <Wrench className="h-3 w-3" /> Fix &amp; Verify
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.patchSecurityFinding(
                      it.subject_id,
                      "suppressed",
                      "Suppressed from Attention Inbox"
                    );
                    return `Suppressed SARIF finding ${it.subject_id}.`;
                  })
                }
                className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-45"
              >
                Suppress
              </button>
            </>
          )}

          {it.kind === "router_ticket" && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    const res = await api.dispatchRouterTicket(it.subject_id);
                    if (res.goal?.id) onOpenGoal(res.goal.id);
                    return `Dispatched scoped Goal from Mandate Ticket ${it.subject_id}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
              >
                {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}
                Dispatch Worker
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.dismissRouterTicket(it.subject_id);
                    return `Dismissed Mandate Ticket ${it.subject_id}.`;
                  })
                }
                className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-45"
              >
                Dismiss
              </button>
            </>
          )}

          {it.kind === "learning_proposal" && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.approveLearningProposal(it.subject_id);
                    return `Approved & applied learning proposal ${it.subject_id}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
              >
                {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <CheckCircle2 className="h-3 w-3" />}
                Approve &amp; Apply
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.rejectLearningProposal(it.subject_id, "Rejected from Attention Inbox");
                    return `Rejected learning proposal ${it.subject_id}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg border border-rose-700/60 bg-rose-950/30 px-2.5 py-1.5 text-[11px] text-rose-200 hover:bg-rose-900/40 disabled:opacity-45"
              >
                <XCircle className="h-3 w-3" /> Reject
              </button>
              {onOpenLearning && (
                <button
                  type="button"
                  onClick={onOpenLearning}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800"
                >
                  Open Learning Lab <ExternalLink className="h-3 w-3" />
                </button>
              )}
            </>
          )}

          {it.kind === "control_plane_upgrade" && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    const resolved = await api.resolveControlPlaneAction(it.subject_id, {
                      decision: "approved",
                    });
                    return resolved.campaign_id
                      ? `Approved upgrade — launched isolated-worktree campaign ${resolved.campaign_id}.`
                      : `Approved Control Plane upgrade proposal ${it.subject_id}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
              >
                {isBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <CheckCircle2 className="h-3 w-3" />}
                Approve Upgrade
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.resolveControlPlaneAction(it.subject_id, {
                      decision: "rejected",
                      notes: "Rejected from Attention Inbox",
                    });
                    return `Rejected Control Plane upgrade proposal ${it.subject_id}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg border border-rose-700/60 bg-rose-950/30 px-2.5 py-1.5 text-[11px] text-rose-200 hover:bg-rose-900/40 disabled:opacity-45"
              >
                <XCircle className="h-3 w-3" /> Reject
              </button>
              {onOpenControlPlane && (
                <button
                  type="button"
                  onClick={onOpenControlPlane}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800"
                >
                  Open Control Plane <ExternalLink className="h-3 w-3" />
                </button>
              )}
            </>
          )}

          {it.kind === "security_alert" && alertSubtype === "mcp_rug_pull" && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.repinMcpServer(it.subject_id);
                    return `Approved & re-pinned MCP server ${String(it.meta.server_name || it.subject_id)}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/40 bg-emerald-600/20 px-2.5 py-1.5 text-[11px] font-semibold text-emerald-200 hover:bg-emerald-600/30 disabled:opacity-45"
              >
                <ShieldCheck className="h-3 w-3" /> Approve &amp; Re-Pin
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void runAction(it.id, async () => {
                    await api.disableMcpServer(it.subject_id);
                    return `Disabled MCP server ${it.subject_id}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-rose-500 disabled:opacity-45"
              >
                Disable Server
              </button>
              <button
                type="button"
                onClick={() => (onOpenRouter ? onOpenRouter("mcp_guard") : onOpenSecurity())}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-200 hover:bg-slate-800"
              >
                MCP Registry <ExternalLink className="h-3 w-3" />
              </button>
            </>
          )}

          {it.kind === "security_alert" &&
            alertSubtype !== "sarif_finding" &&
            alertSubtype !== "mcp_rug_pull" && (
              <>
                <button
                  type="button"
                  onClick={() =>
                    it.subject_type === "run" ? onOpenRun(it.subject_id) : onOpenSecurity()
                  }
                  className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-rose-500"
                >
                  Inspect Incident <ExternalLink className="h-3 w-3" />
                </button>
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() =>
                    void runAction(it.id, async () => {
                      await api.acknowledgeAttention(it.id);
                      return `Acknowledged incident '${it.title}'.`;
                    })
                  }
                  className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-45"
                >
                  Acknowledge
                </button>
              </>
            )}
        </div>
      </div>
    );
  };

  const renderGroupStack = (group: AttentionInboxGroup) => {
    if (group.items.length === 1) {
      return renderItemCard(group.items[0], false);
    }

    const isExpanded = Boolean(expandedGroups[group.group_key]);
    const groupBusy = busyId === `group:${group.group_key}`;
    const vettedInstalls = group.items.filter(
      (it) => it.kind === "install_approval" && Boolean(it.meta.vetted) && typeof it.meta.install_id === "string"
    );
    const sarifItems = group.items.filter(
      (it) => it.kind === "security_alert" && it.meta.alert_subtype === "sarif_finding"
    );
    const ackItems = group.items.filter(
      (it) =>
        it.kind === "security_alert" &&
        it.meta.alert_subtype !== "sarif_finding" &&
        it.meta.alert_subtype !== "mcp_rug_pull"
    );
    const ticketItems = group.items.filter((it) => it.kind === "router_ticket");

    return (
      <div
        key={group.group_key}
        className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 text-xs space-y-3"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase ${priorityStyle(
                  group.highest_priority
                )}`}
              >
                {group.highest_priority}
              </span>
              <span
                className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10px] font-medium ${
                  group.group_kind === "goal"
                    ? "border-violet-500/40 bg-violet-500/15 text-violet-200"
                    : group.group_kind === "repo"
                      ? "border-sky-500/40 bg-sky-500/15 text-sky-200"
                      : "border-slate-700 bg-slate-800 text-slate-300"
                }`}
              >
                {group.group_kind === "goal" ? (
                  <Target className="h-3 w-3" />
                ) : group.group_kind === "repo" ? (
                  <FolderGit2 className="h-3 w-3" />
                ) : (
                  <Layers className="h-3 w-3" />
                )}
                {group.group_kind === "goal"
                  ? "Goal Stack"
                  : group.group_kind === "repo"
                    ? "Repo Category"
                    : "Workspace Category"}
              </span>
              <span className="rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-200">
                {group.item_count} consolidated
              </span>
              <span className="font-semibold text-white">{group.title}</span>
            </div>
            <p className="text-[11px] text-slate-300">{group.subtitle}</p>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {group.goal_id && (
              <button
                type="button"
                onClick={() => onOpenGoal(group.goal_id!)}
                className="inline-flex items-center gap-1 rounded-lg border border-violet-500/40 bg-violet-500/15 px-2.5 py-1.5 text-[11px] font-medium text-violet-200 hover:bg-violet-500/25"
              >
                Open Goal <ExternalLink className="h-3 w-3" />
              </button>
            )}
            {vettedInstalls.length > 0 && (
              <button
                type="button"
                disabled={groupBusy}
                onClick={() =>
                  void runAction(`group:${group.group_key}`, async () => {
                    for (const inst of vettedInstalls) {
                      await api.approveGoalInstall(inst.subject_id, String(inst.meta.install_id));
                    }
                    return `Approved ${vettedInstalls.length} vetted install gate(s) for ${group.title}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
              >
                Approve Vetted ({vettedInstalls.length})
              </button>
            )}
            {sarifItems.length > 1 && (
              <button
                type="button"
                disabled={groupBusy}
                onClick={() =>
                  void runAction(`group:${group.group_key}`, async () => {
                    await Promise.all(
                      sarifItems.map((it) =>
                        api.patchSecurityFinding(
                          it.subject_id,
                          "suppressed",
                          `Batch suppressed from ${group.title}`
                        )
                      )
                    );
                    return `Suppressed ${sarifItems.length} SARIF alerts in ${group.title}.`;
                  })
                }
                className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-45"
              >
                Suppress All ({sarifItems.length})
              </button>
            )}
            {ackItems.length > 0 && (
              <button
                type="button"
                disabled={groupBusy}
                onClick={() =>
                  void runAction(`group:${group.group_key}`, async () => {
                    await api.acknowledgeAttentionBatch(ackItems.map((it) => it.id));
                    return `Acknowledged ${ackItems.length} incident(s) in ${group.title}.`;
                  })
                }
                className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-45"
              >
                Acknowledge ({ackItems.length})
              </button>
            )}
            {ticketItems.length > 1 && (
              <button
                type="button"
                disabled={groupBusy}
                onClick={() =>
                  void runAction(`group:${group.group_key}`, async () => {
                    await Promise.all(ticketItems.map((it) => api.dismissRouterTicket(it.subject_id)));
                    return `Dismissed ${ticketItems.length} Mandate Tickets in ${group.title}.`;
                  })
                }
                className="rounded-lg border border-slate-700 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-45"
              >
                Dismiss Tickets ({ticketItems.length})
              </button>
            )}
            <button
              type="button"
              onClick={() => toggleGroup(group.group_key)}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-950/80 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
            >
              {isExpanded ? (
                <>
                  <ChevronDown className="h-3.5 w-3.5" /> Collapse
                </>
              ) : (
                <>
                  <ChevronRight className="h-3.5 w-3.5" /> Expand ({group.item_count})
                </>
              )}
            </button>
          </div>
        </div>

        {isExpanded && (
          <div className="space-y-2 border-t border-slate-800/80 pt-3 pl-2">
            {group.items.map((it) => renderItemCard(it, true))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-sky-800/40 bg-gradient-to-br from-slate-900/90 via-slate-900/80 to-sky-950/25 p-5 space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-base font-bold text-white">
              <Inbox className="h-5 w-5 text-sky-400" />
              Human Attention Inbox
              {data && data.total_decisions > 0 && (
                <span className="rounded-full bg-amber-500/20 border border-amber-500/40 px-2 py-0.5 font-mono text-xs text-amber-200">
                  {groups.length < data.total_decisions && filter === "all"
                    ? `${groups.length} group(s) · ${data.total_decisions} waiting`
                    : `${data.total_decisions} waiting`}
                </span>
              )}
            </div>
            <p className="mt-1 max-w-3xl text-xs text-slate-300">
              Single Decision Control Plane: autonomous workers execute quietly in isolated sandboxes and consolidate
              alerts, Mandate Tickets, approvals, replies, and ready diffs by <strong>Goal Campaign</strong> and{" "}
              <strong>Category</strong> so one noisy task never floods your queue.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950/80 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setViewMode("grouped")}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
                  viewMode === "grouped"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <Layers className="h-3 w-3" /> By Goal &amp; Category ({groups.length})
              </button>
              <button
                type="button"
                onClick={() => setViewMode("flat")}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
                  viewMode === "flat"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <List className="h-3 w-3" /> Flat ({items.length})
              </button>
            </div>
            <button
              type="button"
              onClick={() => void load()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </button>
          </div>
        </div>

        {data && (
          <div className="flex flex-wrap items-center gap-2 border-t border-slate-800/80 pt-3 text-[11px]">
            <span className="font-semibold text-slate-400">Quiet Background Workers:</span>
            <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 font-mono text-[10px] text-emerald-300">
              {data.background_activity.active_runs} active run(s)
            </span>
            <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 font-mono text-[10px] text-violet-300">
              {data.background_activity.active_goals} active goal(s)
            </span>
            <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 font-mono text-[10px] text-slate-300">
              {data.background_activity.succeeded_runs_recent} recent succeeded runs
            </span>
          </div>
        )}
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

      {/* Filter pills */}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {(
          [
            ["all", `All Decisions (${data?.total_decisions ?? 0})`],
            ["security_alert", `Security Alerts (${data?.counts_by_kind.security_alert ?? 0})`],
            ["router_ticket", `Mandate Tickets (${data?.counts_by_kind.router_ticket ?? 0})`],
            ["goal_approval", `Goal Approvals (${data?.counts_by_kind.goal_approval ?? 0})`],
            ["install_approval", `Install Gates (${data?.counts_by_kind.install_approval ?? 0})`],
            ["run_input", `Awaiting Reply (${data?.counts_by_kind.run_input ?? 0})`],
            ["worktree_ready", `Ready Diffs (${data?.counts_by_kind.worktree_ready ?? 0})`],
            ["learning_proposal", `Evolution Proposals (${data?.counts_by_kind.learning_proposal ?? 0})`],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setFilter(key)}
            className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
              filter === key
                ? "border-sky-500/60 bg-sky-500/15 text-sky-200"
                : "border-slate-800 bg-slate-900/60 text-slate-400 hover:text-slate-200"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {items.length === 0 ? (
        <div className="rounded-2xl border border-emerald-800/35 bg-slate-900/50 p-10 text-center space-y-2">
          <CheckCircle2 className="mx-auto h-8 w-8 text-emerald-400" />
          <div className="text-sm font-semibold text-white">All Clear — Zero Decisions Waiting</div>
          <p className="mx-auto max-w-md text-xs text-slate-400">
            No pending approvals, unanswered agent questions, unmerged worktree diffs, or critical security alerts.
            Agents will stay quiet until something genuinely requires your judgment.
          </p>
        </div>
      ) : viewMode === "grouped" ? (
        <div className="space-y-2.5">
          {groups.map((group) => renderGroupStack(group))}
        </div>
      ) : (
        <div className="space-y-2.5">
          {items.map((it) => renderItemCard(it, false))}
        </div>
      )}
    </div>
  );
}
