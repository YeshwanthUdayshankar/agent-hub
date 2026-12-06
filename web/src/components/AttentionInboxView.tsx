import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  ExternalLink,
  GitBranch,
  Inbox,
  Loader2,
  MessageSquare,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type { AttentionInboxItem, AttentionInboxResponse, AttentionItemKind } from "../types";

interface Props {
  onOpenGoal: (goalId: string) => void;
  onOpenRun: (runId: string) => void;
  onOpenSecurity: () => void;
  onOpenRouter?: (tab?: "router" | "subscriptions" | "mcp_guard") => void;
  onOpenLearning?: () => void;
  onChanged: () => void;
}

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
  return "Verified Diff";
}

export function AttentionInboxView({
  onOpenGoal,
  onOpenRun,
  onOpenSecurity,
  onOpenRouter,
  onOpenLearning,
  onChanged,
}: Props) {
  const [data, setData] = useState<AttentionInboxResponse | null>(null);
  const [filter, setFilter] = useState<"all" | AttentionItemKind>("all");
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

  const runAction = async (itemId: string, fn: () => Promise<string | void>) => {
    setBusyId(itemId);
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

  const items = (data?.items || []).filter((it) => (filter === "all" ? true : it.kind === filter));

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
                  {data.total_decisions} waiting
                </span>
              )}
            </div>
            <p className="mt-1 max-w-3xl text-xs text-slate-300">
              Super-Agent Attention Control: autonomous workers execute quietly in isolated sandboxes and surface{" "}
              <strong>only</strong> decisions that require human judgment—plan/Mandate approvals, verified diffs,
              multi-turn questions, and critical security alerts.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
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
      ) : (
        <div className="space-y-2.5">
          {items.map((it) => {
            const isBusy = busyId === it.id;
            const alertSubtype = String(it.meta.alert_subtype || "");
            return (
              <div
                key={it.id}
                className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-4 text-xs"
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
                    <span className="font-semibold text-white">{it.title}</span>
                  </div>
                  <p className="text-[11px] text-slate-300">{it.summary}</p>
                  {typeof it.meta.mandate_hash === "string" && it.meta.mandate_hash && (
                    <div className="font-mono text-[10px] text-emerald-300/90">
                      Immutable Mandate Verified ✓ (sha256:{it.meta.mandate_hash}…)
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
                    <button
                      type="button"
                      onClick={() => onOpenGoal(it.subject_id)}
                      className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-amber-500"
                    >
                      Review Install Gate <ExternalLink className="h-3 w-3" />
                    </button>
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
                            await api.patchSecurityFinding(it.subject_id, "suppressed", "Suppressed from Attention Inbox");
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

                  {it.kind === "security_alert" && alertSubtype === "mcp_rug_pull" && (
                    <>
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
                        Inspect Schema Diff <ExternalLink className="h-3 w-3" />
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
          })}
        </div>
      )}
    </div>
  );
}
