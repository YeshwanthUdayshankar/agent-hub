import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  CheckCircle2,
  Play,
  Pause,
  Square,
  Sparkles,
  RefreshCw,
  Search,
  ExternalLink,
  GitBranch,
  Database,
  Activity,
  FileText,
  AlertTriangle,
  Shield,
  Download,
  Loader2,
  Check,
  SkipForward,
  Box,
  Save,
  ArrowRight,
  GitFork,
  History,
  PackagePlus,
  XCircle,
  Globe,
  GitPullRequest,
} from "lucide-react";
import { api, wsUrl } from "../api";
import type { GoalDetailResponse, GoalFactRecord, GoalIntentRecord, GoalTraceMatch } from "../types";
import { CreatePrModal } from "./CreatePrModal";
import { goalStatusLabel, goalStatusStyle } from "./GoalsView";

interface Props {
  goalId: string;
  onBack: () => void;
  onSelectGoal?: (goalId: string) => void;
  onOpenRun: (runId: string) => void;
}

type GoalTab = "plan" | "facts" | "timeline" | "report";

function renderInlineMarkdown(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let lastIdx = 0;
  let match: RegExpExecArray | null;
  let keyIdx = 0;
  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIdx) {
      nodes.push(text.slice(lastIdx, match.index));
    }
    const tok = match[0];
    if (tok.startsWith("`") && tok.endsWith("`")) {
      nodes.push(
        <code
          key={`c-${keyIdx++}`}
          className="rounded bg-slate-800/90 px-1.5 py-0.5 font-mono text-[11px] text-sky-200"
        >
          {tok.slice(1, -1)}
        </code>
      );
    } else if (tok.startsWith("**") && tok.endsWith("**")) {
      nodes.push(
        <strong key={`b-${keyIdx++}`} className="font-semibold text-white">
          {tok.slice(2, -2)}
        </strong>
      );
    }
    lastIdx = match.index + tok.length;
  }
  if (lastIdx < text.length) {
    nodes.push(text.slice(lastIdx));
  }
  return nodes;
}

function MarkdownReport({ markdown }: { markdown: string }) {
  const blocks = useMemo(() => {
    const lines = markdown.replace(/\r\n/g, "\n").split("\n");
    const out: ReactNode[] = [];
    let i = 0;
    let key = 0;
    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();
      if (!trimmed) {
        i += 1;
        continue;
      }
      if (trimmed.startsWith("```")) {
        const codeLines: string[] = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i += 1;
        }
        if (i < lines.length) i += 1;
        out.push(
          <pre
            key={key++}
            className="overflow-x-auto rounded-lg border border-slate-800 bg-black/50 p-3 font-mono text-[11px] text-slate-200"
          >
            {codeLines.join("\n")}
          </pre>
        );
        continue;
      }
      if (/^[-*_]{3,}$/.test(trimmed)) {
        out.push(<hr key={key++} className="border-slate-800" />);
        i += 1;
        continue;
      }
      const hMatch = /^(#{1,4})\s+(.*)$/.exec(trimmed);
      if (hMatch) {
        const level = hMatch[1].length;
        const content = renderInlineMarkdown(hMatch[2]);
        if (level === 1) {
          out.push(
            <h1 key={key++} className="border-b border-slate-800 pb-1.5 text-sm font-bold text-white">
              {content}
            </h1>
          );
        } else if (level === 2) {
          out.push(
            <h2 key={key++} className="pt-1 text-[13px] font-bold text-violet-200">
              {content}
            </h2>
          );
        } else {
          out.push(
            <h3 key={key++} className="pt-0.5 text-xs font-semibold text-sky-200">
              {content}
            </h3>
          );
        }
        i += 1;
        continue;
      }
      if (/^[-*]\s+/.test(trimmed)) {
        const items: string[] = [];
        while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
          items.push(lines[i].trim().replace(/^[-*]\s+/, ""));
          i += 1;
        }
        out.push(
          <ul key={key++} className="list-disc space-y-1 pl-5 text-xs leading-relaxed text-slate-200">
            {items.map((it, idx) => (
              <li key={idx}>{renderInlineMarkdown(it)}</li>
            ))}
          </ul>
        );
        continue;
      }
      if (/^\d+\.\s+/.test(trimmed)) {
        const items: string[] = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(lines[i].trim().replace(/^\d+\.\s+/, ""));
          i += 1;
        }
        out.push(
          <ol key={key++} className="list-decimal space-y-1 pl-5 text-xs leading-relaxed text-slate-200">
            {items.map((it, idx) => (
              <li key={idx}>{renderInlineMarkdown(it)}</li>
            ))}
          </ol>
        );
        continue;
      }
      const paraLines: string[] = [trimmed];
      i += 1;
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,4}\s+|[-*]\s+|\d+\.\s+|```|[-*_]{3,}$)/.test(lines[i].trim())
      ) {
        paraLines.push(lines[i].trim());
        i += 1;
      }
      out.push(
        <p key={key++} className="text-xs leading-relaxed text-slate-200">
          {renderInlineMarkdown(paraLines.join(" "))}
        </p>
      );
    }
    return out;
  }, [markdown]);

  return <div className="space-y-2.5">{blocks}</div>;
}

export function GoalDetailView({ goalId, onBack, onSelectGoal, onOpenRun }: Props) {
  const [detail, setDetail] = useState<GoalDetailResponse | null>(null);
  const [tab, setTab] = useState<GoalTab>("plan");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reviseFeedback, setReviseFeedback] = useState("");
  const [showRevise, setShowRevise] = useState(false);
  const [traceQuery, setTraceQuery] = useState("");
  const [traceResults, setTraceResults] = useState<GoalTraceMatch[] | null>(null);
  const [applyMsg, setApplyMsg] = useState<string | null>(null);
  const [snapshotMsg, setSnapshotMsg] = useState<string | null>(null);
  const [editingIntentId, setEditingIntentId] = useState<string | null>(null);
  const [editObjective, setEditObjective] = useState("");
  const [nextGoalPrompt, setNextGoalPrompt] = useState("");
  const [continueMode, setContinueMode] = useState<"append" | "fork">("append");
  const [continueAllowEdits, setContinueAllowEdits] = useState<boolean>(true);
  const [pkgConfirmById, setPkgConfirmById] = useState<Record<string, string>>({});
  const [repoChoiceById, setRepoChoiceById] = useState<Record<string, string>>({});
  const [wrapperChoiceById, setWrapperChoiceById] = useState<Record<string, "auto" | "skill" | "mcp">>({});
  const [reportMode, setReportMode] = useState<"formatted" | "raw">("formatted");
  const [prRepoId, setPrRepoId] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await api.goalDetail(goalId);
      setDetail(res);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [goalId]);

  useEffect(() => {
    setLoading(true);
    void refresh();
    let disposed = false;
    let wsConnected = false;
    let fallbackTimer: number | null = null;
    let ws: WebSocket | null = null;

    const startFallbackPoll = () => {
      if (fallbackTimer === null && !disposed) {
        fallbackTimer = window.setInterval(() => {
          if (!wsConnected) void refresh();
        }, 4000);
      }
    };
    const stopFallbackPoll = () => {
      if (fallbackTimer !== null) {
        window.clearInterval(fallbackTimer);
        fallbackTimer = null;
      }
    };

    try {
      ws = new WebSocket(wsUrl(`/api/goals/${goalId}/stream`));
      ws.onopen = () => {
        wsConnected = true;
        stopFallbackPoll();
      };
      ws.onmessage = () => {
        void refresh();
      };
      ws.onerror = () => {
        wsConnected = false;
        startFallbackPoll();
      };
      ws.onclose = () => {
        wsConnected = false;
        startFallbackPoll();
      };
    } catch {
      startFallbackPoll();
    }

    return () => {
      disposed = true;
      stopFallbackPoll();
      if (ws) ws.close();
    };
  }, [goalId, refresh]);

  const factsByAnchor = useMemo(() => {
    const map: Record<string, GoalFactRecord[]> = {};
    for (const f of detail?.facts || []) {
      (map[f.anchor] ||= []).push(f);
    }
    return Object.entries(map);
  }, [detail?.facts]);

  const handleApprove = async (installAll = false) => {
    setBusy(true);
    setError(null);
    try {
      await api.approveGoal(goalId, installAll ? { install_all_proposed: true } : {});
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleApproveInstall = async (
    installId: string,
    confirmOrOptions?:
      | string
      | {
          confirm_package_name?: string;
          selected_repo?: string;
          wrapper_kind?: "auto" | "skill" | "mcp";
          allow_risky?: boolean;
        }
  ) => {
    setBusy(true);
    setError(null);
    try {
      await api.approveGoalInstall(goalId, installId, confirmOrOptions);
      setSnapshotMsg("Installed and registered requested capability into Agent Hub.");
      setPkgConfirmById((prev) => {
        const next = { ...prev };
        delete next[installId];
        return next;
      });
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleRejectInstall = async (installId: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.rejectGoalInstall(goalId, installId);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleRevise = async () => {
    if (!reviseFeedback.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.replanGoal(goalId, reviseFeedback.trim());
      setReviseFeedback("");
      setShowRevise(false);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleToggleSkip = async (it: GoalIntentRecord) => {
    const nextStatus = it.status === "skipped" ? "proposed" : "skipped";
    try {
      await api.updateGoalIntent(goalId, it.id, { status: nextStatus });
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSaveObjective = async (it: GoalIntentRecord) => {
    if (!editObjective.trim()) return;
    try {
      await api.updateGoalIntent(goalId, it.id, { objective: editObjective.trim() });
      setEditingIntentId(null);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSearchTraces = async () => {
    if (!traceQuery.trim()) {
      setTraceResults(null);
      return;
    }
    try {
      const hits = await api.searchGoalTraces(goalId, traceQuery.trim());
      setTraceResults(hits);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleApplyWorktrees = async () => {
    setBusy(true);
    try {
      const res = await api.applyGoalWorktrees(goalId);
      const summary = Object.entries(res.applied)
        .map(([repo, files]) => `${repo}: ${files.length} file(s)`)
        .join(", ");
      setApplyMsg(`Applied campaign changes (${summary || "up to date"}).`);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleDiscardWorktrees = async () => {
    setBusy(true);
    try {
      await api.discardGoalWorktrees(goalId);
      setApplyMsg("Discarded campaign worktrees.");
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const downloadReport = () => {
    if (!detail?.campaign.final_report_md) return;
    const blob = new Blob([detail.campaign.final_report_md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${detail.campaign.id}-report.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleSaveCheckpoint = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.checkpointGoal(goalId);
      setSnapshotMsg("Saved full state, execution plan & Knowledge Graph checkpoint to disk.");
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleExportStateJson = async () => {
    try {
      const stateObj = await api.goalState(goalId);
      const blob = new Blob([JSON.stringify(stateObj, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${goalId}-state.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleExportPlanMd = async () => {
    try {
      const md = await api.goalPlanMd(goalId);
      const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${goalId}-execution-plan.md`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const handleContinueGoal = async () => {
    if (!nextGoalPrompt.trim()) {
      setError("Enter the follow-up goal you want to plan and execute next.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api.continueGoal(goalId, {
        next_goal_prompt: nextGoalPrompt.trim(),
        mode: continueMode,
        allow_edits: continueAllowEdits,
      });
      setNextGoalPrompt("");
      setSnapshotMsg(null);
      if (continueMode === "fork" && res.id !== goalId && onSelectGoal) {
        onSelectGoal(res.id);
      } else {
        setTab("plan");
        await refresh();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (loading && !detail) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-xs text-slate-400">
        <Loader2 className="h-4 w-4 animate-spin text-violet-400" />
        Loading Goal campaign...
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="space-y-3">
        <button onClick={onBack} className="inline-flex items-center gap-1.5 text-xs text-sky-400 hover:underline">
          <ArrowLeft className="h-3.5 w-3.5" /> Back to Goals
        </button>
        <div className="rounded-xl border border-rose-800 bg-rose-950/40 p-4 text-xs text-rose-200">
          {error || "Goal campaign not found."}
        </div>
      </div>
    );
  }

  const {
    campaign,
    intents,
    facts,
    events,
    install_requests = [],
    brain_pool_status,
    worktree_diffs,
    checkpoints = [],
  } = detail;
  const needsApproval = campaign.status === "awaiting_approval" || campaign.status === "awaiting_replan";
  const pendingInstalls = install_requests.filter((ir) => ir.status === "proposed");
  const unvettedPendingInstalls = pendingInstalls.filter(
    (ir) => ir.vetted === false || ir.install_kind === "github_repo"
  );
  const canContinue = ["succeeded", "failed", "paused", "cancelled"].includes(campaign.status);
  const seqById = Object.fromEntries(intents.map((i) => [i.id, i.seq]));
  const totalChanges = worktree_diffs.reduce((acc, d) => acc + d.files.length, 0);

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <button
              onClick={onBack}
              className="mt-0.5 rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
            >
              <ArrowLeft className="h-4 w-4" />
            </button>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-bold text-white">{campaign.title}</h2>
                <span
                  className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${goalStatusStyle(
                    campaign.status
                  )}`}
                >
                  {goalStatusLabel(campaign.status)}
                </span>
                <span className="rounded bg-violet-500/15 px-2 py-0.5 font-mono text-[10px] text-violet-200">
                  Phase {campaign.phase || 1}
                </span>
                {campaign.parent_campaign_id && (
                  <button
                    type="button"
                    onClick={() => onSelectGoal?.(campaign.parent_campaign_id!)}
                    className="inline-flex items-center gap-1 rounded bg-sky-500/15 px-2 py-0.5 font-mono text-[10px] text-sky-300 hover:bg-sky-500/25"
                    title="Open parent goal campaign"
                  >
                    <GitFork className="h-2.5 w-2.5" />
                    from {campaign.parent_campaign_id}
                  </button>
                )}
                <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                  <Shield className="h-3 w-3" />
                  {campaign.security_profile.replace("_", " ")}
                </span>
                {campaign.total_tokens > 0 && (
                  <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                    {campaign.total_tokens.toLocaleString()} tok
                  </span>
                )}
              </div>
              <p className="mt-1 text-xs text-slate-300">{campaign.goal_prompt}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSaveCheckpoint()}
              title="Save full campaign state, execution plan & Knowledge Graph checkpoint to disk"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5 text-emerald-400" /> Save Snapshot
            </button>
            <button
              type="button"
              onClick={() => void handleExportPlanMd()}
              title="Download full portable Execution Plan (.md)"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
            >
              <FileText className="h-3.5 w-3.5 text-sky-400" /> Plan .md
            </button>
            <button
              type="button"
              onClick={() => void handleExportStateJson()}
              title="Export complete campaign state bundle (.json)"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
            >
              <Download className="h-3.5 w-3.5 text-violet-400" /> State .json
            </button>
            <a
              href={`/api/goals/${goalId}/audit-bundle?download=1`}
              download={`${goalId}-audit-bundle.json`}
              title="Download tamper-evident Ed25519-signed Audit Bundle (.json)"
              className="inline-flex items-center gap-1 rounded-lg border border-emerald-700/60 bg-emerald-950/30 px-2.5 py-1.5 text-[11px] font-medium text-emerald-200 hover:bg-emerald-900/40"
            >
              <Shield className="h-3.5 w-3.5 text-emerald-400" /> Signed Audit
            </a>
            {campaign.status === "running" && (
              <button
                onClick={async () => {
                  await api.pauseGoal(goalId);
                  await refresh();
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-700/60 bg-amber-950/40 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-900/50"
              >
                <Pause className="h-3.5 w-3.5" /> Pause
              </button>
            )}
            {campaign.status === "paused" && (
              <button
                onClick={async () => {
                  await api.resumeGoal(goalId);
                  await refresh();
                }}
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
              >
                <Play className="h-3.5 w-3.5" /> Resume
              </button>
            )}
            {["planning", "awaiting_approval", "awaiting_replan", "running", "paused"].includes(
              campaign.status
            ) && (
              <button
                onClick={async () => {
                  await api.cancelGoal(goalId);
                  await refresh();
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-700/60 bg-rose-950/40 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-900/50"
              >
                <Square className="h-3.5 w-3.5" /> Cancel
              </button>
            )}
            <button
              onClick={() => void refresh()}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
              title="Refresh"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* ModelPool Failover Strip */}
        {brain_pool_status.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2.5 text-[11px]">
            <span className="text-slate-400">ModelPool:</span>
            {brain_pool_status.map((b) => {
              const qState = b.quota_state || null;
              const remPct =
                typeof b.effective_remaining_pct === "number"
                  ? Math.round(b.effective_remaining_pct)
                  : null;
              const isHardReserved = qState === "hard_reserved" || qState === "cooldown";
              const isSoftReroute = qState === "soft_reroute";
              const badgeCls =
                b.status === "cooldown"
                  ? "border-amber-600/60 bg-amber-950/50 text-amber-300"
                  : isHardReserved
                    ? "border-rose-600/60 bg-rose-950/50 text-rose-300"
                    : isSoftReroute
                      ? "border-amber-600/60 bg-amber-950/40 text-amber-300"
                      : "border-emerald-700/40 bg-emerald-950/30 text-emerald-300";
              const statusSuffix =
                b.status === "cooldown"
                  ? ` (cooldown ${b.cooldown_remaining_s}s)`
                  : isHardReserved
                    ? ` (reserved${remPct !== null ? ` ${remPct}%` : ""})`
                    : isSoftReroute
                      ? ` (soft-reroute${remPct !== null ? ` ${remPct}%` : ""})`
                      : qState === "unlimited"
                        ? " (local ∞)"
                        : remPct !== null && remPct < 100
                          ? ` (${remPct}%)`
                          : "";
              const tipParts = [
                b.cooldown_reason || `${b.name} (${b.model || "default"})`,
                b.live_window_label ? `Quota: ${b.live_window_label}` : null,
              ].filter(Boolean);
              return (
                <span
                  key={b.id}
                  title={tipParts.join(" · ")}
                  className={`rounded-md border px-2 py-0.5 font-mono text-[10px] ${badgeCls}`}
                >
                  {b.id}
                  {statusSuffix}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-rose-700/60 bg-rose-950/40 px-4 py-2.5 text-xs text-rose-200">
          {error}
        </div>
      )}

      {snapshotMsg && (
        <div className="flex items-center justify-between rounded-xl border border-emerald-700/60 bg-emerald-950/35 px-4 py-2.5 text-xs text-emerald-200">
          <span>{snapshotMsg}</span>
          <button
            type="button"
            onClick={() => setSnapshotMsg(null)}
            className="text-[11px] text-emerald-300/80 hover:text-emerald-100"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Continue with a Further Goal Panel */}
      {canContinue && (
        <div className="space-y-3 rounded-xl border border-violet-600/40 bg-gradient-to-br from-slate-900/90 via-slate-900/80 to-violet-950/25 p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="flex items-center gap-2 text-sm font-bold text-violet-200">
                <ArrowRight className="h-4 w-4 text-violet-400" />
                Continue with a Further Goal
              </div>
              <p className="mt-0.5 text-[11px] text-slate-400">
                All state, execution plan history, {facts.length} verified Knowledge Graph fact(s), sibling worker traces,
                and campaign worktrees are automatically saved and carried forward into your next plan.
              </p>
            </div>
            <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setContinueMode("append")}
                className={`rounded-md px-2.5 py-1 font-medium transition ${
                  continueMode === "append"
                    ? "bg-violet-500/20 text-violet-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Continue Here (Phase {(campaign.phase || 1) + 1})
              </button>
              <button
                type="button"
                onClick={() => setContinueMode("fork")}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
                  continueMode === "fork"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <GitFork className="h-3 w-3" />
                Fork as New Goal
              </button>
            </div>
          </div>

          <textarea
            rows={2}
            value={nextGoalPrompt}
            onChange={(e) => setNextGoalPrompt(e.target.value)}
            placeholder="Describe your next / follow-up goal building on the saved findings and plan above..."
            className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-500 focus:border-violet-500 focus:outline-none"
          />

          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={continueAllowEdits}
                onChange={(e) => setContinueAllowEdits(e.target.checked)}
              />
              <span>Allow worktree edits in next phase</span>
            </label>
            <button
              type="button"
              disabled={busy || !nextGoalPrompt.trim()}
              onClick={() => void handleContinueGoal()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-4 py-2 text-xs font-semibold text-white shadow hover:bg-violet-500 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              {busy
                ? "Saving State & Planning..."
                : continueMode === "fork"
                ? "Save State & Fork Next Goal"
                : `Save State & Plan Phase ${(campaign.phase || 1) + 1}`}
            </button>
          </div>
        </div>
      )}

      {campaign.error_message && (
        <div className="flex items-start gap-2 rounded-xl border border-rose-700/60 bg-rose-950/40 px-4 py-3 text-xs text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <div>
            <div className="font-semibold">Campaign Error</div>
            <div className="mt-0.5">{campaign.error_message}</div>
          </div>
        </div>
      )}

      {/* Final Deliverables Banner (Created Docs, Code/Tests & 1-Click PR / Apply) */}
      {totalChanges > 0 && (() => {
        const allChangedFiles = worktree_diffs.flatMap((d) =>
          d.files.map((f) => ({ repo: d.repo_name, repoId: d.repo_id, branch: d.branch, file: f }))
        );
        const docFiles = allChangedFiles.filter((x) => x.file.toLowerCase().endsWith(".md"));
        const codeFiles = allChangedFiles.filter((x) => !x.file.toLowerCase().endsWith(".md"));
        return (
          <div className="rounded-xl border border-emerald-600/45 bg-emerald-950/25 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                <div>
                  <div className="text-xs font-bold text-emerald-200">
                    Deliverables Ready ({docFiles.length} doc(s), {codeFiles.length} code/test file(s))
                  </div>
                  <div className="text-[11px] text-emerald-300/80">
                    Isolated in campaign worktree — review docs &amp; diff, then open a PR or apply directly.
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => setTab("report")}
                  className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                >
                  Inspect Diff &amp; Report
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    setPrRepoId(
                      worktree_diffs.find((d) => d.has_changes)?.repo_id ||
                        worktree_diffs[0]?.repo_id ||
                        "__first__"
                    )
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/60 bg-sky-500/20 px-3 py-1.5 text-xs font-semibold text-sky-100 hover:bg-sky-500/30 disabled:opacity-50"
                >
                  <GitPullRequest className="h-3.5 w-3.5" /> Create Pull Request
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleApplyWorktrees()}
                  className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  Apply to Target Repo
                </button>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-violet-300">
                  Generated Specs &amp; Docs ({docFiles.length})
                </div>
                {docFiles.length === 0 ? (
                  <div className="text-[11px] text-slate-500">No Markdown docs created.</div>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {docFiles.map((d) => (
                      <span
                        key={`${d.repoId}:${d.file}`}
                        className="rounded border border-violet-500/35 bg-violet-500/10 px-2 py-0.5 font-mono text-[10px] text-violet-200"
                      >
                        {d.file}
                      </span>
                    ))}
                  </div>
                )}
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-sky-300">
                  Modified Code &amp; Tests ({codeFiles.length})
                </div>
                {codeFiles.length === 0 ? (
                  <div className="text-[11px] text-slate-500">No code/test files modified yet.</div>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {codeFiles.map((c) => (
                      <span
                        key={`${c.repoId}:${c.file}`}
                        className="rounded border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-200"
                      >
                        {c.file}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        );
      })()}

      {/* Planning Spinner Banner */}
      {campaign.status === "planning" && (
        <div className="flex items-center gap-3 rounded-xl border border-sky-700/50 bg-sky-950/30 px-4 py-3.5 text-xs text-sky-200">
          <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
          <div>
            <div className="font-semibold">Strategist Planner is building your Execution Plan...</div>
            <div className="text-sky-300/80">
              Inspecting all available Agents, CLI Engines, Skills, and Workspaces (zero shell/tool execution).
            </div>
          </div>
        </div>
      )}

      {/* Human Permission Gate Banner */}
      {needsApproval && (
        <div className="space-y-3 rounded-xl border border-amber-500/50 bg-amber-950/25 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-sm font-bold text-amber-200">
                <Sparkles className="h-4 w-4 text-amber-400" />
                {campaign.status === "awaiting_replan"
                  ? "Adaptive Follow-Up Steps Proposed — Permission Required"
                  : "Execution Plan Ready — Review Steps & Grant Permission"}
              </div>
              {campaign.planner_summary && (
                <p className="mt-1 text-xs text-amber-100/90">{campaign.planner_summary}</p>
              )}
              <p className="mt-1 text-[11px] text-amber-200/75">
                Review each step below (you can skip or edit any step), request a revision, or approve to launch isolated sandboxed Workers.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setShowRevise((v) => !v)}
                className="rounded-lg border border-amber-600/60 bg-slate-900/80 px-3 py-2 text-xs font-medium text-amber-200 hover:bg-slate-800"
              >
                Revise Plan
              </button>
              <button
                type="button"
                disabled={busy || unvettedPendingInstalls.length > 0}
                title={
                  unvettedPendingInstalls.length > 0
                    ? "Approve or reject third-party GitHub repo clone(s) / unvetted package(s) below first"
                    : undefined
                }
                onClick={() => void handleApprove(pendingInstalls.length > 0)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow hover:bg-emerald-500 disabled:opacity-50"
              >
                <CheckCircle2 className="h-4 w-4" />
                {busy
                  ? pendingInstalls.length > 0
                    ? "Installing & Starting..."
                    : "Starting..."
                  : unvettedPendingInstalls.length > 0
                  ? `Approve ${unvettedPendingInstalls.length} Repo/Package Below First`
                  : pendingInstalls.length > 0
                  ? `Approve ${pendingInstalls.length} Install${pendingInstalls.length === 1 ? "" : "s"} & Execute`
                  : "Approve & Execute"}
              </button>
            </div>
          </div>

          {showRevise && (
            <div className="flex gap-2 border-t border-amber-800/40 pt-3">
              <input
                value={reviseFeedback}
                onChange={(e) => setReviseFeedback(e.target.value)}
                placeholder="Tell the Planner how to adjust the steps (e.g. 'Add a pytest verification step after linting')..."
                className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500"
              />
              <button
                type="button"
                disabled={busy || !reviseFeedback.trim()}
                onClick={() => void handleRevise()}
                className="rounded-lg bg-violet-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-violet-500 disabled:opacity-50"
              >
                Regenerate Plan
              </button>
            </div>
          )}
        </div>
      )}

      {/* Missing Agents / Skills — Install Permission Gate */}
      {install_requests.length > 0 && (
        <div className="space-y-2.5 rounded-xl border border-sky-600/50 bg-sky-950/20 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-bold text-sky-200">
              <PackagePlus className="h-4 w-4 text-sky-400" />
              Required Agents &amp; Skills — Install Permission ({install_requests.length})
            </div>
            <span className="text-[11px] text-sky-300/80">
              Nothing is installed until you explicitly approve it.
            </span>
          </div>

          <div className="space-y-2">
            {install_requests.map((ir) => (
              <div
                key={ir.id}
                className={`rounded-lg border p-3 text-xs ${
                  ir.status === "installed"
                    ? "border-emerald-700/50 bg-emerald-950/20"
                    : ir.status === "rejected"
                    ? "border-slate-800 bg-slate-950/50 opacity-65"
                    : ir.status === "failed"
                    ? "border-rose-700/60 bg-rose-950/25"
                    : "border-sky-800/60 bg-slate-950/80"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-white">{ir.name}</span>
                      <span className="rounded bg-violet-500/15 px-1.5 py-0.5 font-mono text-[10px] text-violet-200">
                        {ir.install_kind === "github_repo"
                          ? "GitHub Repo → Skill/MCP"
                          : ir.kind === "cli-engine"
                          ? "CLI Agent"
                          : ir.kind}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                          ir.status === "installed"
                            ? "border-emerald-600/60 bg-emerald-500/15 text-emerald-200"
                            : ir.status === "failed"
                            ? "border-rose-600/60 bg-rose-500/15 text-rose-200"
                            : ir.status === "rejected"
                            ? "border-slate-700 bg-slate-800 text-slate-400"
                            : "border-amber-500/50 bg-amber-500/15 text-amber-200"
                        }`}
                      >
                        {ir.status === "proposed" ? "awaiting install permission" : ir.status}
                      </span>
                      {ir.used_by_intent_ids.length > 0 && (
                        <span className="text-[10px] text-slate-400">
                          used by {ir.used_by_intent_ids.map((iid) => `#${seqById[iid] ?? "?"}`).join(", ")}
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-slate-300">{ir.reason || ir.description}</p>
                    {ir.command_preview && (
                      <div className="rounded bg-black/40 px-2.5 py-1 font-mono text-[10px] text-sky-200">
                        {ir.command_preview}
                      </div>
                    )}
                    {ir.install_kind === "github_repo" && (ir.status === "proposed" || ir.status === "failed") && (
                      <div className="mt-2 space-y-2 rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                        {ir.candidate_repos && ir.candidate_repos.length > 0 && (
                          <div className="space-y-1.5">
                            <div className="text-[10px] font-semibold text-slate-300">
                              Candidate GitHub Repositories{ir.search_query ? ` for "${ir.search_query}"` : ""}:
                            </div>
                            <div className="grid gap-1.5 sm:grid-cols-2">
                              {ir.candidate_repos.map((cand) => {
                                const activeRepo =
                                  (repoChoiceById[ir.id] ?? ir.source_repo ?? ir.candidate_repos?.[0]?.full_name ?? "") ===
                                  cand.full_name;
                                return (
                                  <button
                                    key={cand.full_name}
                                    type="button"
                                    onClick={() => {
                                      setRepoChoiceById((prev) => ({ ...prev, [ir.id]: cand.full_name }));
                                      if (cand.recommended_wrapper) {
                                        setWrapperChoiceById((prev) => ({ ...prev, [ir.id]: cand.recommended_wrapper! }));
                                      }
                                    }}
                                    className={`rounded-lg border p-2 text-left transition ${
                                      activeRepo
                                        ? "border-sky-500 bg-sky-500/15"
                                        : "border-slate-800 bg-slate-950/70 hover:border-slate-700"
                                    }`}
                                  >
                                    <div className="flex items-center justify-between gap-1.5">
                                      <span className="truncate font-mono text-[11px] font-semibold text-white">
                                        {cand.full_name}
                                      </span>
                                      <span className="shrink-0 font-mono text-[10px] text-amber-300">
                                        ★ {cand.stargazers_count.toLocaleString()}
                                      </span>
                                    </div>
                                    <p className="mt-0.5 line-clamp-2 text-[10px] text-slate-300">
                                      {cand.short_summary}
                                    </p>
                                    <div className="mt-1 flex flex-wrap items-center gap-1">
                                      {cand.already_cloned && (
                                        <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-300">
                                          Already Cloned
                                        </span>
                                      )}
                                      {cand.recommended_wrapper === "mcp" && (
                                        <span className="rounded bg-violet-500/20 px-1.5 py-0.5 text-[9px] font-medium text-violet-200">
                                          MCP Ready
                                        </span>
                                      )}
                                      {cand.language && (
                                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-slate-300">
                                          {cand.language}
                                        </span>
                                      )}
                                      <a
                                        href={cand.html_url}
                                        target="_blank"
                                        rel="noreferrer"
                                        onClick={(ev) => ev.stopPropagation()}
                                        className="ml-auto inline-flex items-center gap-0.5 text-[9px] text-sky-300 hover:underline"
                                      >
                                        GitHub <ExternalLink className="h-2.5 w-2.5" />
                                      </a>
                                    </div>
                                  </button>
                                );
                              })}
                            </div>
                          </div>
                        )}
                        <div className="flex flex-wrap items-center gap-2">
                          <div className="min-w-[180px] flex-1">
                            <label className="mb-0.5 block text-[10px] text-slate-400">
                              Repository to Clone (owner/repo)
                            </label>
                            <input
                              type="text"
                              value={
                                repoChoiceById[ir.id] ??
                                ir.source_repo ??
                                ir.candidate_repos?.[0]?.full_name ??
                                ""
                              }
                              onChange={(e) =>
                                setRepoChoiceById((prev) => ({ ...prev, [ir.id]: e.target.value }))
                              }
                              placeholder="owner/repo"
                              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[11px] text-white"
                            />
                          </div>
                          <div>
                            <label className="mb-0.5 block text-[10px] text-slate-400">
                              Capability Wrapper
                            </label>
                            <select
                              value={wrapperChoiceById[ir.id] ?? ir.wrapper_kind ?? "auto"}
                              onChange={(e) =>
                                setWrapperChoiceById((prev) => ({
                                  ...prev,
                                  [ir.id]: e.target.value as "auto" | "skill" | "mcp",
                                }))
                              }
                              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200"
                            >
                              <option value="auto">Auto-detect Skill or MCP</option>
                              <option value="skill">Build Skill Wrapper</option>
                              <option value="mcp">Build MCP Agent + Skill</option>
                            </select>
                          </div>
                        </div>
                      </div>
                    )}
                    {ir.cloned_repo_path && (
                      <div className="flex flex-wrap items-center gap-2 text-[10px] text-emerald-300">
                        <span>Cloned locally: <code className="font-mono text-emerald-200">{ir.cloned_repo_path}</code></span>
                        {ir.mcp_server_id && (
                          <span className="rounded bg-violet-500/20 px-1.5 py-0.5 font-mono text-violet-200">
                            MCP: {ir.mcp_server_id}
                          </span>
                        )}
                        {typeof ir.trust_score === "number" && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-emerald-200">
                            Trust {ir.trust_score}/100
                          </span>
                        )}
                      </div>
                    )}
                    {ir.network_hosts.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400">
                        <Globe className="h-3 w-3 text-sky-400" />
                        <span>Sandbox allowlist hosts:</span>
                        {ir.network_hosts.map((h) => (
                          <span key={h} className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-slate-200">
                            {h}
                          </span>
                        ))}
                      </div>
                    )}
                    {ir.content_md && (
                      <details className="pt-1">
                        <summary className="cursor-pointer text-[11px] text-sky-400 hover:underline">
                          Inspect proposed Markdown definition
                        </summary>
                        <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap rounded border border-slate-800 bg-slate-950 p-2 font-mono text-[10px] text-slate-300">
                          {ir.content_md}
                        </pre>
                      </details>
                    )}
                    {ir.install_output && (
                      <div className="rounded border border-slate-800 bg-slate-950/80 px-2.5 py-1.5 font-mono text-[10px] text-slate-300">
                        {ir.install_output}
                      </div>
                    )}
                  </div>

                  {ir.status === "proposed" || ir.status === "failed" ? (
                    <div className="flex shrink-0 flex-col items-end gap-1.5">
                      {ir.install_kind === "package_cli" && ir.vetted === false && ir.package_name && (
                        <div className="flex items-center gap-1.5">
                          <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                            Unvetted Package
                          </span>
                          <input
                            value={pkgConfirmById[ir.id] || ""}
                            onChange={(e) =>
                              setPkgConfirmById((prev) => ({ ...prev, [ir.id]: e.target.value }))
                            }
                            placeholder={`Type "${ir.package_name}" to confirm`}
                            className="w-44 rounded border border-amber-600/60 bg-slate-950 px-2 py-1 font-mono text-[10px] text-white placeholder:text-slate-500"
                          />
                        </div>
                      )}
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleRejectInstall(ir.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-rose-700/60 bg-rose-950/40 px-2.5 py-1.5 text-[11px] font-medium text-rose-200 hover:bg-rose-900/50 disabled:opacity-50"
                        >
                          <XCircle className="h-3.5 w-3.5" /> Reject
                        </button>
                        <button
                          type="button"
                          disabled={
                            busy ||
                            (ir.install_kind === "package_cli" &&
                              ir.vetted === false &&
                              (pkgConfirmById[ir.id] || "").trim() !== (ir.package_name || "").trim()) ||
                            (ir.install_kind === "github_repo" &&
                              !(repoChoiceById[ir.id] ?? ir.source_repo ?? ir.candidate_repos?.[0]?.full_name ?? "").trim())
                          }
                          onClick={() => {
                            if (ir.install_kind === "github_repo") {
                              const chosenRepo = (
                                repoChoiceById[ir.id] ??
                                ir.source_repo ??
                                ir.candidate_repos?.[0]?.full_name ??
                                ""
                              ).trim();
                              const chosenWrap = wrapperChoiceById[ir.id] ?? ir.wrapper_kind ?? "auto";
                              void handleApproveInstall(ir.id, {
                                selected_repo: chosenRepo,
                                wrapper_kind: chosenWrap,
                              });
                            } else {
                              void handleApproveInstall(
                                ir.id,
                                ir.install_kind === "package_cli" && ir.vetted === false
                                  ? (pkgConfirmById[ir.id] || "").trim()
                                  : undefined
                              );
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          <PackagePlus className="h-3.5 w-3.5" />{" "}
                          {ir.install_kind === "github_repo" ? "Approve & Clone Repo" : "Approve & Install"}
                        </button>
                      </div>
                    </div>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Sub-Tabs */}
      <div className="flex flex-wrap items-center gap-1 border-b border-slate-800">
        {(
          [
            ["plan", `Plan & Execution (${intents.length})`, Play],
            ["facts", `Knowledge Graph (${facts.length})`, Database],
            ["timeline", `Timeline & Traces (${events.length})`, Activity],
            ["report", `Final Report & Diff${totalChanges ? ` (${totalChanges})` : ""}`, FileText],
          ] as const
        ).map(([id, label, Icon]) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            className={`inline-flex items-center gap-1.5 border-b-2 px-3.5 py-2.5 text-xs font-medium transition ${
              tab === id
                ? "border-violet-400 text-violet-200"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
          </button>
        ))}
      </div>

      {/* Tab 1: Action Graph (Intents) */}
      {tab === "plan" && (
        <div className="space-y-3">
          {(campaign.goal_history?.length > 0 || checkpoints.length > 0) && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                  <History className="h-3.5 w-3.5 text-violet-400" />
                  Saved Goal Phases &amp; Checkpoints ({checkpoints.length} snapshot{checkpoints.length === 1 ? "" : "s"} on disk)
                </div>
                {campaign.snapshot_path && (
                  <span className="font-mono text-[10px] text-slate-500">state.json &amp; execution_plan.md auto-saved</span>
                )}
              </div>
              {campaign.goal_history?.length > 0 && (
                <div className="space-y-1.5">
                  {campaign.goal_history.map((h, idx) => (
                    <div
                      key={`${h.phase}-${idx}`}
                      className="rounded-lg border border-slate-800/80 bg-slate-950/70 px-3 py-2 text-[11px]"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-violet-300">
                          Phase {h.phase} ({h.status}) · {h.intents_completed}/{h.intents_total} steps · {h.facts_count} facts
                        </span>
                        <span className="font-mono text-[10px] text-slate-500">
                          {new Date(h.saved_at).toLocaleString()}
                        </span>
                      </div>
                      <div className="mt-0.5 text-slate-300">{h.goal_prompt}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {intents.map((it) => {
            const isEditable = it.status === "proposed" || it.status === "skipped";
            return (
              <div
                key={it.id}
                className={`rounded-xl border p-4 transition ${
                  it.status === "running"
                    ? "border-violet-500/60 bg-violet-950/20"
                    : it.status === "completed"
                    ? "border-emerald-800/50 bg-slate-900/60"
                    : it.status === "failed"
                    ? "border-rose-800/60 bg-rose-950/15"
                    : it.status === "skipped"
                    ? "border-slate-800/60 bg-slate-950/40 opacity-60"
                    : "border-slate-800 bg-slate-900/60"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] font-bold text-slate-300">
                        #{it.seq}
                      </span>
                      {(campaign.phase || 1) > 1 && (
                        <span className="rounded bg-violet-500/15 px-1.5 py-0.5 font-mono text-[10px] text-violet-300">
                          P{it.phase || 1}
                        </span>
                      )}
                      <span className="text-sm font-semibold text-white">{it.title}</span>
                      <span className="rounded-full border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                        {it.status}
                      </span>
                      {it.verification_status === "verified" && (
                        <span
                          title={it.verification_notes || "Verified by Verifier"}
                          className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300"
                        >
                          verified
                        </span>
                      )}
                      {it.verification_status === "failed" && (
                        <span
                          title={it.verification_notes || "Verification failed"}
                          className="rounded bg-rose-500/20 px-1.5 py-0.5 font-mono text-[10px] text-rose-300"
                        >
                          verification failed
                        </span>
                      )}
                      {it.is_adaptive && (
                        <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                          Adaptive
                        </span>
                      )}
                      <span className="rounded bg-violet-500/15 px-2 py-0.5 text-[10px] font-medium text-violet-200">
                        {it.assigned_asset_name} ({it.run_mode})
                      </span>
                      {it.target_repo_id ? (
                        <span className="inline-flex items-center gap-1 rounded bg-sky-500/15 px-2 py-0.5 text-[10px] text-sky-200">
                          <GitBranch className="h-2.5 w-2.5" /> {it.target_repo_name}
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                          <Box className="h-2.5 w-2.5 text-emerald-300" /> {it.target_repo_name || "Isolated Workspace"}
                        </span>
                      )}
                      <span className="rounded bg-slate-800/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                        anchor:{it.anchor}
                      </span>
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] ${
                          it.allow_edits
                            ? "bg-amber-500/10 text-amber-300"
                            : "bg-emerald-500/10 text-emerald-300"
                        }`}
                      >
                        {it.allow_edits ? "worktree edits" : "read-only"}
                      </span>
                      {it.depends_on.length > 0 && (
                        <span className="text-[10px] text-slate-400">
                          after {it.depends_on.map((d) => `#${seqById[d] ?? "?"}`).join(", ")}
                        </span>
                      )}
                    </div>

                    {editingIntentId === it.id ? (
                      <div className="flex gap-2 pt-1">
                        <input
                          value={editObjective}
                          onChange={(e) => setEditObjective(e.target.value)}
                          className="flex-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-white"
                        />
                        <button
                          onClick={() => void handleSaveObjective(it)}
                          className="rounded bg-emerald-600 px-2.5 py-1 text-xs font-medium text-white"
                        >
                          <Check className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ) : (
                      <p className="text-xs text-slate-300">{it.objective}</p>
                    )}

                    {it.result_summary && (
                      <div className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-1.5 text-[11px] text-slate-300">
                        <strong className="text-emerald-300">Outcome:</strong> {it.result_summary}
                      </div>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    {isEditable && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setEditingIntentId(it.id);
                            setEditObjective(it.objective);
                          }}
                          className="rounded-lg border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleToggleSkip(it)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                        >
                          <SkipForward className="h-3 w-3" />
                          {it.status === "skipped" ? "Include" : "Skip"}
                        </button>
                      </>
                    )}
                    {it.run_id && (
                      <button
                        type="button"
                        onClick={() => onOpenRun(it.run_id!)}
                        className="inline-flex items-center gap-1 rounded-lg border border-sky-600/60 bg-sky-500/15 px-2.5 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/25"
                      >
                        <ExternalLink className="h-3 w-3" />
                        Inspect Run
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Tab 2: Knowledge Graph (Facts grouped by Anchor) */}
      {tab === "facts" && (
        <div className="space-y-3">
          {factsByAnchor.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
              No verified facts committed yet. Facts appear here automatically as Workers complete steps.
            </div>
          ) : (
            factsByAnchor.map(([anchor, list]) => (
              <div key={anchor} className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs font-semibold text-violet-300">{anchor}</span>
                  <span className="text-[11px] text-slate-500">{list.length} fact(s)</span>
                </div>
                <div className="space-y-2">
                  {list.map((f) => (
                    <div
                      key={f.id}
                      className="rounded-lg border border-slate-800/80 bg-slate-950/70 p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                              f.kind === "blocker"
                                ? "bg-rose-500/20 text-rose-300"
                                : f.kind === "finding"
                                ? "bg-amber-500/20 text-amber-300"
                                : f.kind === "artifact"
                                ? "bg-sky-500/20 text-sky-300"
                                : "bg-emerald-500/15 text-emerald-300"
                            }`}
                          >
                            {f.kind}
                          </span>
                          <span className="font-semibold text-white">{f.title}</span>
                          {f.trust === "untrusted" && (
                            <span
                              title="Originated from external web/network content — cannot trigger auto-approved adaptive steps"
                              className="rounded border border-amber-600/50 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300"
                            >
                              untrusted external
                            </span>
                          )}
                          <span className="font-mono text-[10px] text-slate-500">{f.id}</span>
                        </div>
                        {f.source_run_id && (
                          <button
                            onClick={() => onOpenRun(f.source_run_id!)}
                            className="inline-flex items-center gap-1 text-[11px] text-sky-400 hover:underline"
                          >
                            <ExternalLink className="h-3 w-3" /> {f.source_run_id}
                          </button>
                        )}
                      </div>
                      {f.detail && (
                        <p className="mt-1.5 whitespace-pre-wrap text-[11px] text-slate-300">{f.detail}</p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* Tab 3: Timeline & Cross-Worker Trace Search */}
      {tab === "timeline" && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2.5">
            <div className="text-xs font-semibold text-white">Cross-Worker Trace Search</div>
            <div className="flex gap-2">
              <input
                value={traceQuery}
                onChange={(e) => setTraceQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleSearchTraces();
                }}
                placeholder="Search across all Worker execution logs in this campaign..."
                className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500"
              />
              <button
                onClick={() => void handleSearchTraces()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
              >
                <Search className="h-3.5 w-3.5" /> Search Traces
              </button>
            </div>
            {traceResults !== null && (
              <div className="max-h-60 space-y-1.5 overflow-y-auto pt-1">
                {traceResults.length === 0 ? (
                  <div className="text-xs text-slate-500">No trace matches found.</div>
                ) : (
                  traceResults.map((m, idx) => (
                    <div
                      key={`${m.run_id}-${m.line_number}-${idx}`}
                      className="rounded border border-slate-800 bg-slate-950 px-3 py-2 text-[11px]"
                    >
                      <div className="flex items-center justify-between text-slate-400">
                        <span>
                          <strong className="text-slate-200">{m.intent_title}</strong> · L{m.line_number}
                        </span>
                        <button
                          onClick={() => onOpenRun(m.run_id)}
                          className="text-sky-400 hover:underline"
                        >
                          {m.run_id}
                        </button>
                      </div>
                      <div className="mt-1 font-mono text-slate-300">{m.snippet}</div>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>

          <div className="space-y-2">
            {events.map((ev) => (
              <div
                key={ev.id}
                className={`rounded-xl border px-3.5 py-2.5 text-xs ${
                  ev.kind === "failover"
                    ? "border-amber-600/60 bg-amber-950/25"
                    : ev.kind === "error"
                    ? "border-rose-700/60 bg-rose-950/25"
                    : ev.kind === "complete"
                    ? "border-emerald-700/60 bg-emerald-950/25"
                    : "border-slate-800 bg-slate-900/50"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-300">
                      {ev.kind}
                    </span>
                    <span className="font-semibold text-white">{ev.title}</span>
                  </div>
                  <span className="font-mono text-[10px] text-slate-500">
                    {new Date(ev.ts).toLocaleTimeString()}
                  </span>
                </div>
                {ev.detail && <p className="mt-1 text-[11px] text-slate-300">{ev.detail}</p>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Tab 4: Final Synthesis Report & Unified Worktree Diff */}
      {tab === "report" && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-semibold text-white">Synthesized Goal Report</h3>
              {campaign.final_report_md && (
                <div className="flex items-center gap-2">
                  <div className="flex items-center rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setReportMode("formatted")}
                      className={`rounded-md px-2 py-0.5 font-medium transition ${
                        reportMode === "formatted"
                          ? "bg-violet-500/20 text-violet-200"
                          : "text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Formatted
                    </button>
                    <button
                      type="button"
                      onClick={() => setReportMode("raw")}
                      className={`rounded-md px-2 py-0.5 font-medium transition ${
                        reportMode === "raw"
                          ? "bg-violet-500/20 text-violet-200"
                          : "text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Raw .md
                    </button>
                  </div>
                  <button
                    onClick={downloadReport}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-800"
                  >
                    <Download className="h-3.5 w-3.5" /> Download .md
                  </button>
                </div>
              )}
            </div>
            {campaign.final_report_md ? (
              reportMode === "formatted" ? (
                <div className="max-h-[460px] overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-4">
                  <MarkdownReport markdown={campaign.final_report_md} />
                </div>
              ) : (
                <pre className="max-h-[460px] overflow-auto whitespace-pre-wrap rounded-lg border border-slate-800 bg-slate-950 p-4 font-mono text-[11px] leading-relaxed text-slate-200">
                  {campaign.final_report_md}
                </pre>
              )
            ) : (
              <p className="text-xs text-slate-500">
                The Planner will generate the final synthesis report once all approved steps finish.
              </p>
            )}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-xs font-semibold text-white">
                  Unified Campaign Worktree Diff ({totalChanges} modified file(s))
                </h3>
                <p className="text-[11px] text-slate-400">
                  All mutating Workers serialize onto one isolated branch per target repo for clean review.
                </p>
              </div>
              {totalChanges > 0 && (
                <div className="flex gap-2">
                  <button
                    disabled={busy}
                    onClick={() => void handleDiscardWorktrees()}
                    className="rounded-lg border border-rose-700/60 bg-rose-950/40 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-900/50"
                  >
                    Discard Worktrees
                  </button>
                  <button
                    disabled={busy}
                    onClick={() => setPrRepoId(worktree_diffs.find((d) => d.has_changes)?.repo_id || worktree_diffs[0]?.repo_id || "__first__")}
                    className="inline-flex items-center gap-1 rounded-lg border border-sky-600/60 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 hover:bg-sky-500/25"
                  >
                    <GitPullRequest className="h-3.5 w-3.5" /> Create Pull Request
                  </button>
                  <button
                    disabled={busy}
                    onClick={() => void handleApplyWorktrees()}
                    className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                  >
                    Apply to Target Repo
                  </button>
                </div>
              )}
            </div>

            {applyMsg && (
              <div className="rounded-lg border border-emerald-700/60 bg-emerald-950/40 px-3 py-2 text-xs text-emerald-200">
                {applyMsg}
              </div>
            )}

            {worktree_diffs.length === 0 ? (
              <p className="text-xs text-slate-500">No active campaign worktrees.</p>
            ) : (
              worktree_diffs.map((d) => (
                <div key={d.repo_id} className="rounded-lg border border-slate-800 bg-slate-950 p-3 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold text-sky-300">
                      {d.repo_name} ({d.branch || "worktree"})
                    </span>
                    <span className="text-[11px] text-slate-400">
                      {d.has_changes ? `${d.files.length} changed file(s)` : "Clean (no edits)"}
                    </span>
                  </div>
                  {d.has_changes && (
                    <pre className="max-h-80 overflow-auto rounded bg-black/60 p-3 font-mono text-[11px] text-slate-300">
                      {d.diff}
                    </pre>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {prRepoId && (
        <CreatePrModal
          target={{
            kind: "goal",
            campaignId: goalId,
            repoId: prRepoId === "__first__" ? undefined : prRepoId,
          }}
          onClose={() => setPrRepoId(null)}
        />
      )}
    </div>
  );
}
