import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  Square,
  ExternalLink,
  GitBranch,
  FileText,
  Terminal,
  Check,
  Trash2,
  RefreshCw,
  Download,
  Archive,
  AlertTriangle,
  Copy,
  Search,
  Filter,
  ArrowDownToLine,
  Clock,
  Send,
  MessageSquare,
  Wrench,
  ChevronDown,
  ChevronRight,
  Sparkles,
  CheckCircle2,
  User,
  Bot,
  Cpu,
  ShieldCheck,
  ShieldAlert,
  Database,
  GitPullRequest,
} from "lucide-react";
import { api, wsUrl } from "../api";
import { CreatePrModal } from "./CreatePrModal";
import type {
  ArtifactItem,
  DataSharedResponse,
  OsAuditEvent,
  OsAuditResponse,
  RunEvent,
  RunRecord,
  WorktreeDiffInfo,
} from "../types";
const PtyTerminal = lazy(() =>
  import("./PtyTerminal").then((m) => ({ default: m.PtyTerminal }))
);
import { OsAuditPanel } from "./OsAuditPanel";
import { DataSharedPanel } from "./DataSharedPanel";

interface Props {
  runId: string;
  langfuseReachable: boolean;
  onBack: () => void;
  onUpdated: () => void;
}

type LineKind =
  | "error"
  | "tool_start"
  | "tool_ok"
  | "meta"
  | "session"
  | "thinking"
  | "tool_out"
  | "user"
  | "normal";

const ERROR_LINE_RE =
  /(^\[error\]|^\[agent-hub error\]|^\[tool\s+[^\]]*✗\]|[a-z0-9_]*error:|\bfatal:|[a-z0-9_]*exception:|traceback \(most recent call last\)|permission denied|command not found|\binterrupted\b|errno \d+)/i;

function classifyLogLine(line: string): LineKind {
  const trimmed = line.trimStart();
  if (
    trimmed.startsWith("[agent-hub error]") ||
    trimmed.startsWith("[error]") ||
    (trimmed.startsWith("[tool ") && trimmed.includes("✗]"))
  ) {
    return "error";
  }
  if (trimmed.startsWith("[user ")) {
    return "user";
  }
  if (trimmed.startsWith("[agent-hub]") || /^[-=]{20,}$/.test(trimmed)) {
    return "meta";
  }
  if (trimmed.startsWith("[tool ") && trimmed.includes("▶]")) {
    return "tool_start";
  }
  if (trimmed.startsWith("[tool ") && trimmed.includes("✓]")) {
    return "tool_ok";
  }
  if (
    trimmed.startsWith("[session]") ||
    trimmed.startsWith("[result]") ||
    trimmed.startsWith("[usage") ||
    trimmed.startsWith("[step ")
  ) {
    return "session";
  }
  if (trimmed.startsWith("[thinking]")) {
    return "thinking";
  }
  if (line.startsWith("  │ ")) {
    return ERROR_LINE_RE.test(line) ? "error" : "tool_out";
  }
  if (ERROR_LINE_RE.test(trimmed)) {
    return "error";
  }
  return "normal";
}

function lineClassName(kind: LineKind): string {
  switch (kind) {
    case "error":
      return "bg-rose-950/60 text-rose-200 border-l-2 border-rose-500 pl-2 -ml-2";
    case "user":
      return "bg-sky-950/50 text-sky-200 font-semibold border-l-2 border-sky-400 pl-2 -ml-2";
    case "tool_start":
      return "text-amber-300 font-semibold";
    case "tool_ok":
      return "text-emerald-300 font-medium";
    case "meta":
      return "text-sky-400/90";
    case "session":
      return "text-violet-300";
    case "thinking":
      return "text-slate-400 italic";
    case "tool_out":
      return "text-slate-300/90";
    default:
      return "text-slate-200";
  }
}

function describeExitCode(code: number | null): string | null {
  if (code === null || code === 0) return null;
  if (code === 2) return "CLI usage or argument error (exit 2)";
  if (code === 124) return "Timed out (exit 124)";
  if (code === 126) return "Permission denied / not executable (exit 126)";
  if (code === 127) return "Command not found (exit 127)";
  if (code === 130) return "Interrupted by SIGINT (exit 130)";
  if (code === 137) return "Killed by SIGKILL / OOM (exit 137)";
  if (code === 143) return "Terminated by SIGTERM (exit 143)";
  return `Non-zero exit code ${code}`;
}

function formatDuration(startedAt: string, finishedAt: string | null, nowMs: number): string {
  const start = Date.parse(startedAt);
  if (Number.isNaN(start)) return "";
  const end = finishedAt ? Date.parse(finishedAt) : nowMs;
  const secs = Math.max(0, (end - start) / 1000);
  if (secs < 60) return `${secs.toFixed(1)}s`;
  const mins = Math.floor(secs / 60);
  const rem = Math.floor(secs % 60);
  return `${mins}m ${rem}s`;
}

function ToolEventCard({ ev }: { ev: RunEvent }) {
  const isEnd = ev.kind === "tool_end";
  const isError = Boolean(ev.data?.is_error);
  const [expanded, setExpanded] = useState<boolean>(isError);
  const toolName = String(ev.data?.tool_name || "tool");
  const params = ev.data?.parameters as Record<string, unknown> | undefined;
  const output = typeof ev.data?.output === "string" ? ev.data.output : "";
  const errText = typeof ev.data?.error === "string" ? ev.data.error : "";
  const duration =
    typeof ev.data?.duration_seconds === "number"
      ? `${(ev.data.duration_seconds as number).toFixed(2)}s`
      : null;
  const state = typeof ev.data?.state === "string" ? ev.data.state : isEnd ? "DONE" : "RUNNING";
  const hasDetails = Boolean(
    (params && Object.keys(params).length > 0) || output || errText
  );

  return (
    <div
      className={`rounded-lg border text-xs ${
        isError
          ? "border-rose-500/40 bg-rose-950/30"
          : isEnd
          ? "border-emerald-800/40 bg-slate-900/70"
          : "border-amber-700/40 bg-amber-950/15"
      }`}
    >
      <button
        type="button"
        onClick={() => hasDetails && setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left"
      >
        <div className="flex min-w-0 items-center gap-2">
          {hasDetails ? (
            expanded ? (
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            )
          ) : (
            <Wrench className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          )}
          <span
            className={`font-mono font-semibold ${
              isError ? "text-rose-300" : isEnd ? "text-emerald-300" : "text-amber-300"
            }`}
          >
            {toolName}
          </span>
          <span className="truncate font-mono text-[11px] text-slate-400">
            {ev.text}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {duration && <span className="font-mono text-[10px] text-slate-400">{duration}</span>}
          <span
            className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-medium ${
              isError
                ? "bg-rose-500/20 text-rose-200"
                : isEnd
                ? "bg-emerald-500/15 text-emerald-300"
                : "bg-amber-500/15 text-amber-200"
            }`}
          >
            {state}
          </span>
        </div>
      </button>

      {expanded && hasDetails && (
        <div className="space-y-2 border-t border-slate-800/80 px-3 py-2.5 font-mono text-[11px]">
          {params && Object.keys(params).length > 0 && (
            <div>
              <div className="mb-1 text-[10px] uppercase tracking-wide text-slate-500">Parameters</div>
              <pre className="max-h-40 overflow-auto rounded bg-slate-950 p-2 text-sky-300 whitespace-pre-wrap break-words">
                {JSON.stringify(params, null, 2)}
              </pre>
            </div>
          )}
          {errText && (
            <div>
              <div className="mb-1 text-[10px] uppercase tracking-wide text-rose-400">Error</div>
              <pre className="max-h-60 overflow-auto rounded border border-rose-500/30 bg-rose-950/40 p-2 text-rose-200 whitespace-pre-wrap break-words">
                {errText}
              </pre>
            </div>
          )}
          {output && (
            <div>
              <div className="mb-1 text-[10px] uppercase tracking-wide text-slate-500">Output</div>
              <pre className="max-h-72 overflow-auto rounded bg-slate-950 p-2 text-slate-300 whitespace-pre-wrap break-words">
                {output}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function RunDetailView({ runId, langfuseReachable, onBack, onUpdated }: Props) {
  const [run, setRun] = useState<RunRecord | null>(null);
  const [mandate, setMandate] = useState<import("../types").ExecutionMandate | null>(null);
  const [mandateCompliance, setMandateCompliance] = useState<import("../types").MandateComplianceReport | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactItem[]>([]);
  const [selectedArtifact, setSelectedArtifact] = useState<string | null>(null);
  const [artifactContent, setArtifactContent] = useState<string>("");
  const [diffInfo, setDiffInfo] = useState<WorktreeDiffInfo | null>(null);
  const [logText, setLogText] = useState<string>("");
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [osAudit, setOsAudit] = useState<OsAuditResponse | null>(null);
  const [liveOsEvents, setLiveOsEvents] = useState<OsAuditEvent[]>([]);
  const [includeSystemOs, setIncludeSystemOs] = useState<boolean>(false);
  const [showPrModal, setShowPrModal] = useState<boolean>(false);
  const [dataShared, setDataShared] = useState<DataSharedResponse | null>(null);
  const [liveAssistantDraft, setLiveAssistantDraft] = useState<string>("");
  const [streamState, setStreamState] = useState<"idle" | "connecting" | "live" | "closed" | "error">("idle");
  const [streamEpoch, setStreamEpoch] = useState<number>(0);
  const [tab, setTab] = useState<"output" | "os_audit" | "data_shared" | "diff" | "artifacts" | "command">("output");
  const [outputViewMode, setOutputViewMode] = useState<"activity" | "raw" | null>(null);
  const [ptyViewMode, setPtyViewMode] = useState<"terminal" | "raw">("terminal");
  const [logFilter, setLogFilter] = useState<string>("");
  const [errorsOnly, setErrorsOnly] = useState<boolean>(false);
  const [autoScroll, setAutoScroll] = useState<boolean>(true);
  const [copiedLog, setCopiedLog] = useState<boolean>(false);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [notice, setNotice] = useState<string | null>(null);

  // Interactive multi-turn user input state
  const [replyText, setReplyText] = useState<string>("");
  const [replyAutoApprove, setReplyAutoApprove] = useState<boolean>(false);
  const [sendingReply, setSendingReply] = useState<boolean>(false);
  const [replyError, setReplyError] = useState<string | null>(null);
  const [finishingSession, setFinishingSession] = useState<boolean>(false);

  const logEndRef = useRef<HTMLDivElement | null>(null);
  const activityEndRef = useRef<HTMLDivElement | null>(null);
  const onUpdatedRef = useRef(onUpdated);
  onUpdatedRef.current = onUpdated;

  const fetchSnapshots = useCallback(async () => {
    try {
      const [txt, evs, aud, shared] = await Promise.all([
        api.runLog(runId),
        api.runEvents(runId),
        api.runOsAudit(runId, { include_system: includeSystemOs }),
        api.runDataShared(runId),
      ]);
      setLogText(txt);
      setEvents(evs);
      setOsAudit(aud);
      setDataShared(shared);
    } catch {
      // ignore
    }
  }, [runId, includeSystemOs]);

  const refreshDetail = useCallback(async () => {
    try {
      const detail = await api.runDetail(runId);
      setRun(detail.run);
      setMandate(detail.mandate || null);
      setMandateCompliance(detail.mandate_compliance || null);
      setArtifacts(detail.artifacts);
      setReplyAutoApprove((prev) => prev || Boolean(detail.run.inputs?.auto_approve));
      if (detail.run.isolation_mode === "worktree" && detail.run.worktree_path) {
        const d = await api.runDiff(runId);
        setDiffInfo(d);
      } else {
        setDiffInfo(null);
      }
      if (detail.run.status !== "running" && detail.run.status !== "queued") {
        void fetchSnapshots();
      }
    } catch {
      // ignore
    }
  }, [runId, fetchSnapshots]);

  useEffect(() => {
    void refreshDetail();
    void fetchSnapshots();
  }, [refreshDetail, fetchSnapshots]);

  const isRunning = run?.status === "running" || run?.status === "queued";
  const isAwaitingInput = run?.status === "awaiting_input";
  const isCodingCli = run?.adapter === "coding-cli" || run?.adapter === "cli-agent";

  // Default coding-cli stream runs to Activity & Chat; cli-engine runs to Raw Log
  const effectiveOutputMode: "activity" | "raw" =
    outputViewMode ?? (isCodingCli ? "activity" : "raw");

  // Tick live duration clock while running
  useEffect(() => {
    if (!isRunning) return;
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [isRunning]);

  // Connect structured log + events WebSocket when exec_mode === "stream" and run is active
  useEffect(() => {
    if (!run || run.exec_mode !== "stream") return;
    if (run.status !== "running" && run.status !== "queued") {
      setStreamState("closed");
      void fetchSnapshots();
      return;
    }

    setStreamState("connecting");
    const ws = new WebSocket(wsUrl(`/api/runs/${runId}/stream`));
    let exitedCleanly = false;

    ws.onopen = () => {
      setStreamState("live");
    };

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data) as {
          type: string;
          data?: string;
          events?: RunEvent[];
          event?: RunEvent;
          status?: RunRecord["status"];
          exit_code?: number | null;
          session_id?: string | null;
        };
        if (msg.type === "replay" && typeof msg.data === "string") {
          setLogText(msg.data);
        } else if (msg.type === "replay_events" && Array.isArray(msg.events)) {
          setEvents(msg.events);
        } else if (msg.type === "output" && msg.data) {
          setLogText((prev) => prev + msg.data);
        } else if (msg.type === "assistant_delta" && msg.data) {
          setLiveAssistantDraft((prev) => prev + msg.data);
        } else if (msg.type === "event" && msg.event) {
          const incoming = msg.event;
          if (incoming.kind === "assistant") {
            setLiveAssistantDraft("");
          }
          setEvents((prev) => {
            if (prev.some((e) => e.seq === incoming.seq)) return prev;
            return [...prev, incoming];
          });
        } else if ((msg.type === "os_event" || msg.type === "security_alert") && msg.event) {
          const incomingOs = msg.event as unknown as OsAuditEvent;
          setLiveOsEvents((prev) => {
            if (prev.some((e) => e.seq === incomingOs.seq)) return prev;
            return [...prev, incomingOs];
          });
        } else if (msg.type === "meta" && msg.session_id) {
          setRun((prev) => (prev ? { ...prev, session_id: msg.session_id! } : prev));
        } else if (msg.type === "status" && msg.status) {
          setRun((prev) => (prev ? { ...prev, status: msg.status! } : prev));
        } else if (msg.type === "exit") {
          exitedCleanly = true;
          setLiveAssistantDraft("");
          setStreamState("closed");
          void refreshDetail();
          void fetchSnapshots();
          onUpdatedRef.current();
        }
      } catch {
        // ignore
      }
    };

    ws.onerror = () => {
      setStreamState("error");
      void fetchSnapshots();
    };

    ws.onclose = () => {
      if (!exitedCleanly) {
        setStreamState("closed");
        void fetchSnapshots();
        void refreshDetail();
      }
    };

    return () => ws.close();
  }, [run?.id, run?.exec_mode, run?.status, runId, streamEpoch, refreshDetail, fetchSnapshots]);

  useEffect(() => {
    if (!autoScroll) return;
    if (effectiveOutputMode === "raw") {
      logEndRef.current?.scrollIntoView({ behavior: "smooth" });
    } else {
      activityEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [logText, events.length, autoScroll, effectiveOutputMode]);

  const parsedLines = useMemo(() => {
    if (!logText) return [] as Array<{ num: number; text: string; kind: LineKind }>;
    const raw = logText.replace(/\r\n/g, "\n").split("\n");
    if (raw.length > 0 && raw[raw.length - 1] === "") {
      raw.pop();
    }
    return raw.map((text, idx) => ({
      num: idx + 1,
      text,
      kind: classifyLogLine(text),
    }));
  }, [logText]);

  const errorLines = useMemo(
    () => parsedLines.filter((l) => l.kind === "error"),
    [parsedLines]
  );

  const visibleLines = useMemo(() => {
    const q = logFilter.trim().toLowerCase();
    return parsedLines.filter((l) => {
      if (errorsOnly && l.kind !== "error") return false;
      if (q && !l.text.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [parsedLines, errorsOnly, logFilter]);

  const visibleEvents = useMemo(() => {
    const q = logFilter.trim().toLowerCase();
    return events.filter((ev) => {
      if (errorsOnly && ev.kind !== "error" && !ev.data?.is_error) return false;
      if (q) {
        const hay = `${ev.kind} ${ev.text} ${JSON.stringify(ev.data || {})}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [events, errorsOnly, logFilter]);

  const handleSendReply = async () => {
    const msg = replyText.trim();
    if (!msg) return;
    setSendingReply(true);
    setReplyError(null);
    try {
      const updated = await api.sendRunInput(runId, {
        message: msg,
        auto_approve: replyAutoApprove,
      });
      setRun(updated);
      setReplyText("");
      setStreamEpoch((n) => n + 1);
      onUpdatedRef.current();
    } catch (e) {
      setReplyError(e instanceof Error ? e.message : String(e));
    } finally {
      setSendingReply(false);
    }
  };

  const handleFinishSession = async () => {
    setFinishingSession(true);
    setReplyError(null);
    try {
      const updated = await api.finishRunSession(runId);
      setRun(updated);
      void fetchSnapshots();
      onUpdatedRef.current();
    } catch (e) {
      setReplyError(e instanceof Error ? e.message : String(e));
    } finally {
      setFinishingSession(false);
    }
  };

  const handleCopyLog = async () => {
    try {
      await navigator.clipboard.writeText(logText);
      setCopiedLog(true);
      window.setTimeout(() => setCopiedLog(false), 1800);
    } catch {
      // ignore
    }
  };

  const handleOpenArtifact = useCallback(async (relpath: string) => {
    setSelectedArtifact(relpath);
    try {
      const txt = await api.readArtifact(runId, relpath);
      setArtifactContent(txt);
    } catch (e) {
      setArtifactContent(`Failed to load artifact: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [runId]);

  useEffect(() => {
    if (tab === "artifacts" && !selectedArtifact && artifacts.length > 0) {
      void handleOpenArtifact(artifacts[0].relpath);
    }
  }, [tab, selectedArtifact, artifacts, handleOpenArtifact]);

  const handleCancel = async () => {
    await api.cancelRun(runId);
    void refreshDetail();
    void fetchSnapshots();
    onUpdated();
  };

  const handleApplyWorktree = async () => {
    const res = await api.applyWorktree(runId);
    setNotice(`Applied ${res.applied.length} change(s) to target repository.`);
    void refreshDetail();
    onUpdated();
  };

  const handleDiscardWorktree = async () => {
    await api.discardWorktree(runId);
    setNotice("Worktree discarded and cleaned up.");
    void refreshDetail();
    onUpdated();
  };

  if (!run) {
    return <div className="p-6 text-sm text-slate-400">Loading run...</div>;
  }

  const durationText = formatDuration(run.started_at, run.finished_at, nowMs);
  const exitHint = describeExitCode(run.exit_code);
  const recentErrors = errorLines.slice(-3);

  const statusColor =
    run.status === "succeeded"
      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
      : run.status === "awaiting_input"
      ? "bg-violet-500/20 text-violet-200 border-violet-400/50"
      : run.status === "failed"
      ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
      : run.status === "cancelled"
      ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
      : "bg-sky-500/15 text-sky-300 border-sky-500/30";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="flex items-center gap-3">
          <button
            onClick={onBack}
            className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
          >
            <ArrowLeft className="h-4 w-4" />
          </button>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-white">{run.asset_name}</h2>
              <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${statusColor}`}>
                {run.status === "awaiting_input" ? "awaiting input" : run.status}
              </span>
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                {run.exec_mode}
              </span>
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-violet-300">
                {run.isolation_mode}
              </span>
              {run.runner_cli && (
                <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-sky-300">
                  {run.runner_cli}
                </span>
              )}
              {run.brain_id && (
                <span className="rounded border border-violet-500/30 bg-violet-500/10 px-2 py-0.5 font-mono text-[11px] text-violet-300">
                  brain:{run.brain_id}
                </span>
              )}
              {run.run_mode === "agent" && (
                <span className="rounded bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                  CLI-as-Agent
                </span>
              )}
              {isCodingCli && (
                <span className="rounded bg-slate-800/90 px-2 py-0.5 font-mono text-[11px] text-amber-300">
                  Turn {run.turn_count}
                </span>
              )}
              {run.session_id && (
                <span
                  title={`Native CLI session context: ${run.session_id}`}
                  className="rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300"
                >
                  ctx:{run.session_id.slice(0, 8)}
                </span>
              )}
              {run.total_tokens !== null && (
                <span className="rounded bg-slate-800/80 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                  {run.total_tokens.toLocaleString()} tok
                  {run.total_cost_usd !== null ? ` · $${run.total_cost_usd.toFixed(4)}` : ""}
                </span>
              )}
              {durationText && (
                <span className="flex items-center gap-1 rounded bg-slate-800/80 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                  <Clock className="h-3 w-3 text-slate-400" />
                  {durationText}
                </span>
              )}
              <button
                type="button"
                onClick={() => setTab("os_audit")}
                title="View OS Interactions & Security Audit"
                className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium transition ${
                  (run.security_alerts_count || 0) > 0 || (run.blocked_actions_count || 0) > 0
                    ? "border-rose-500/40 bg-rose-500/15 text-rose-200 hover:bg-rose-500/25"
                    : run.security_profile === "unrestricted"
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
                    : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                }`}
              >
                {(run.security_alerts_count || 0) > 0 || (run.blocked_actions_count || 0) > 0 ? (
                  <>
                    <ShieldAlert className="h-3 w-3" />
                    {run.security_profile.replace("_", " ")} · {run.security_alerts_count} alert
                    {run.security_alerts_count === 1 ? "" : "s"}
                    {run.blocked_actions_count > 0 ? ` / ${run.blocked_actions_count} blocked` : ""}
                  </>
                ) : (
                  <>
                    <ShieldCheck className="h-3 w-3" />
                    {run.security_profile.replace("_", " ")}
                    {run.sandbox_backend && run.sandbox_backend !== "none" ? ` (${run.sandbox_backend})` : ""}
                  </>
                )}
              </button>
            </div>
            <p className="mt-0.5 font-mono text-xs text-slate-400">
              {run.id} · Target: {run.target_path}
              {run.exit_code !== null && ` · Exit ${run.exit_code}`}
              {run.env_profile && ` · Env: ${run.env_profile}`}
            </p>
            {(() => {
              const entries = Object.entries(run.inputs || {}).filter(
                ([, v]) => v !== "" && v !== null && v !== undefined && v !== false
              );
              if (entries.length === 0) return null;
              return (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {entries.map(([k, v]) => {
                    const str = String(v);
                    const display = str.length > 90 ? `${str.slice(0, 87)}...` : str;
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
              );
            })()}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {isAwaitingInput && (
            <button
              onClick={() => void handleFinishSession()}
              disabled={finishingSession}
              className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              Mark Complete
            </button>
          )}
          <a
            href={`/api/runs/${runId}/audit-bundle?download=1`}
            download={`${runId}-audit-bundle.json`}
            title="Download tamper-evident Ed25519-signed Audit Bundle (.json)"
            className="flex items-center gap-1.5 rounded-lg border border-emerald-700/60 bg-emerald-950/30 px-3 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-900/40"
          >
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            Signed Audit
          </a>
          {run.langfuse_url && (
            <a
              href={run.langfuse_url}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
              title={langfuseReachable ? "Local Langfuse reachable" : "Local Langfuse not running"}
            >
              <ExternalLink className="h-3.5 w-3.5 text-sky-400" />
              Langfuse Trace
            </a>
          )}
          <button
            onClick={() => {
              void refreshDetail();
              void fetchSnapshots();
            }}
            className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
            title="Refresh run details, events & log"
          >
            <RefreshCw className="h-4 w-4" />
          </button>
          {isRunning && (
            <button
              onClick={handleCancel}
              className="flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-500"
            >
              <Square className="h-3 w-3" /> Cancel
            </button>
          )}
        </div>
      </div>

      {notice && (
        <div className="rounded-lg border border-emerald-800 bg-emerald-950/50 px-4 py-2 text-xs text-emerald-200">
          {notice}
        </div>
      )}

      {/* Awaiting User Input Banner */}
      {isAwaitingInput && (
        <div className="rounded-xl border border-violet-500/40 bg-violet-950/30 p-4 text-xs text-violet-100">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-2.5 min-w-0 flex-1">
              <MessageSquare className="mt-0.5 h-4 w-4 shrink-0 text-violet-300" />
              <div className="min-w-0 flex-1 space-y-1">
                <div className="font-semibold text-violet-100">
                  Agent is ready for your input (Turn {run.turn_count} complete · Context preserved)
                </div>
                {run.awaiting_input_prompt && (
                  <p className="text-slate-200 whitespace-pre-wrap break-words line-clamp-4">
                    {run.awaiting_input_prompt}
                  </p>
                )}
              </div>
            </div>
            <button
              onClick={() => void handleFinishSession()}
              disabled={finishingSession}
              className="shrink-0 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/25"
            >
              Mark Session Done
            </button>
          </div>
        </div>
      )}

      {/* Immutable Execution Mandate & Compliance Banner */}
      {mandate && (
        <div
          className={`rounded-xl border px-4 py-2.5 text-xs ${
            mandateCompliance && !mandateCompliance.compliant
              ? "border-rose-600/60 bg-rose-950/35 text-rose-100"
              : "border-violet-700/40 bg-violet-950/20 text-violet-100"
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold">
                {mandateCompliance && !mandateCompliance.compliant
                  ? "✕ IMMUTABLE MANDATE VIOLATION"
                  : "✓ Immutable Mandate Enforced"}
              </span>
              <span className="rounded bg-slate-900/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                {mandate.mandate_id} · sha256:{mandate.mandate_hash.slice(0, 12)}
              </span>
              {!mandate.allow_edits && (
                <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] text-sky-200">
                  Kernel Read-Only (--ro-bind)
                </span>
              )}
              {mandate.allowed_write_globs.length > 0 && (
                <span className="font-mono text-[10px] text-slate-300">
                  allow: {mandate.allowed_write_globs.join(", ")}
                </span>
              )}
              {mandate.denied_write_globs.length > 0 && (
                <span className="font-mono text-[10px] text-amber-200">
                  deny: {mandate.denied_write_globs.join(", ")}
                </span>
              )}
            </div>
            {mandateCompliance && (
              <span
                className={`font-mono text-[10px] font-semibold ${
                  mandateCompliance.compliant ? "text-emerald-300" : "text-rose-200"
                }`}
              >
                {mandateCompliance.compliant
                  ? "Compliant ✓"
                  : `${mandateCompliance.violations.length} violation(s) — Apply Blocked`}
              </span>
            )}
          </div>
          {mandateCompliance && !mandateCompliance.compliant && (
            <div className="mt-1.5 space-y-1 font-mono text-[10px] text-rose-200">
              {mandateCompliance.violations.map((v, idx) => (
                <div key={idx}>
                  [{v.kind}] {v.detail}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Failure / Cancellation diagnostic banner */}
      {(run.status === "failed" || run.status === "cancelled") && (
        <div
          className={`rounded-xl border p-4 text-xs ${
            run.status === "failed"
              ? "border-rose-500/40 bg-rose-950/35 text-rose-100"
              : "border-amber-500/40 bg-amber-950/35 text-amber-100"
          }`}
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-2.5 min-w-0 flex-1">
              <AlertTriangle
                className={`mt-0.5 h-4 w-4 shrink-0 ${
                  run.status === "failed" ? "text-rose-400" : "text-amber-400"
                }`}
              />
              <div className="min-w-0 flex-1 space-y-1">
                <div className="font-semibold">
                  {run.status === "failed" ? "Run Failed" : "Run Cancelled"}
                  {run.exit_code !== null && ` (exit code ${run.exit_code})`}
                  {exitHint ? ` — ${exitHint}` : ""}
                </div>
                {recentErrors.length > 0 ? (
                  <div className="mt-1.5 space-y-1 rounded-lg border border-rose-500/20 bg-slate-950/70 p-2.5 font-mono text-[11px] text-rose-200">
                    {recentErrors.map((errLine) => (
                      <div key={errLine.num} className="truncate" title={errLine.text}>
                        <span className="mr-2 text-slate-500">L{errLine.num}</span>
                        {errLine.text}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-slate-300">
                    No explicit error lines were captured in stdout/stderr. Check the full output below or inspect Command &amp; Inputs.
                  </p>
                )}
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {errorLines.length > 0 && (
                <button
                  onClick={() => {
                    setTab("output");
                    setOutputViewMode("raw");
                    setPtyViewMode("raw");
                    setErrorsOnly((v) => !v);
                  }}
                  className="rounded-lg border border-rose-400/40 bg-rose-500/20 px-2.5 py-1.5 text-[11px] font-medium text-rose-100 hover:bg-rose-500/30"
                >
                  {errorsOnly ? "Show Full Output" : `Filter Errors (${errorLines.length})`}
                </button>
              )}
              <button
                onClick={() => setTab("command")}
                className="rounded-lg border border-slate-700 bg-slate-900/70 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
              >
                Command &amp; Inputs
              </button>
              <a
                href={`/api/runs/${runId}/log?download=1`}
                download={`${runId}.log`}
                className="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900/70 px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
              >
                <Download className="h-3 w-3" /> Log
              </a>
            </div>
          </div>
        </div>
      )}

      {/* Tabs */}
      <div className="flex flex-wrap gap-1 border-b border-slate-800">
        {[
          { id: "output", label: run.exec_mode === "pty" ? "Interactive Terminal (PTY)" : "Live Output", icon: Terminal },
          {
            id: "os_audit",
            label: `OS Interactions${osAudit?.summary?.total_events ? ` (${osAudit.summary.total_events})` : ""}`,
            icon: (run.security_alerts_count || 0) > 0 ? ShieldAlert : ShieldCheck,
          },
          { id: "data_shared", label: "Data Shared", icon: Database },
          { id: "diff", label: `Git Diff${diffInfo?.files.length ? ` (${diffInfo.files.length})` : ""}`, icon: GitBranch },
          { id: "artifacts", label: `Artifacts (${artifacts.length})`, icon: FileText },
          { id: "command", label: "Command & Inputs", icon: FileText },
        ].map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              onClick={() => setTab(t.id as typeof tab)}
              className={`flex items-center gap-1.5 border-b-2 px-4 py-2 text-xs font-medium transition ${
                tab === t.id
                  ? "border-sky-500 text-sky-300"
                  : "border-transparent text-slate-400 hover:text-slate-200"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {t.label}
            </button>
          );
        })}
      </div>

      {tab === "output" && (
        <div className="space-y-3">
          {run.exec_mode === "pty" && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2 text-xs">
              <div className="flex items-center gap-1.5">
                <button
                  onClick={() => setPtyViewMode("terminal")}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-medium ${
                    ptyViewMode === "terminal"
                      ? "bg-sky-500/20 text-sky-200 border border-sky-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Interactive Terminal
                </button>
                <button
                  onClick={() => {
                    setPtyViewMode("raw");
                    void fetchSnapshots();
                  }}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-medium ${
                    ptyViewMode === "raw"
                      ? "bg-sky-500/20 text-sky-200 border border-sky-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Raw Log ({parsedLines.length} lines)
                </button>
              </div>
              <a
                href={`/api/runs/${runId}/log?download=1`}
                download={`${runId}.log`}
                className="flex items-center gap-1 rounded-md border border-slate-700 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
              >
                <Download className="h-3 w-3" /> Download Log
              </a>
            </div>
          )}

          {run.exec_mode === "pty" && ptyViewMode === "terminal" ? (
            <Suspense
              fallback={
                <div className="rounded-xl border border-slate-800 bg-slate-950 p-6 text-xs text-slate-400">
                  Loading interactive terminal...
                </div>
              }
            >
              <PtyTerminal
                runId={run.id}
                onExit={() => {
                  void refreshDetail();
                  void fetchSnapshots();
                  onUpdated();
                }}
              />
            </Suspense>
          ) : (
            <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-950">
              {/* Live Output diagnostic toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/80 px-3 py-2 text-[11px]">
                <div className="flex flex-wrap items-center gap-2">
                  {/* View mode switch (Activity & Chat vs Raw Log) */}
                  {run.exec_mode === "stream" && (
                    <div className="flex items-center rounded-md border border-slate-700 bg-slate-950 p-0.5">
                      <button
                        type="button"
                        onClick={() => setOutputViewMode("activity")}
                        className={`flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition ${
                          effectiveOutputMode === "activity"
                            ? "bg-sky-500/20 text-sky-200"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        <MessageSquare className="h-3 w-3" />
                        Activity ({events.length})
                      </button>
                      <button
                        type="button"
                        onClick={() => setOutputViewMode("raw")}
                        className={`flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition ${
                          effectiveOutputMode === "raw"
                            ? "bg-sky-500/20 text-sky-200"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        <Terminal className="h-3 w-3" />
                        Raw Log ({parsedLines.length})
                      </button>
                    </div>
                  )}

                  {isRunning ? (
                    <span className="flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-emerald-300">
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
                      {streamState === "live" ? "Streaming live" : "Connecting..."}
                    </span>
                  ) : isAwaitingInput ? (
                    <span className="flex items-center gap-1.5 rounded-full border border-violet-500/40 bg-violet-500/15 px-2 py-0.5 text-violet-200">
                      <span className="h-1.5 w-1.5 rounded-full bg-violet-400" />
                      Awaiting input
                    </span>
                  ) : (
                    <span className="rounded-full border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-slate-300">
                      {run.status === "succeeded"
                        ? "Completed"
                        : run.status === "failed"
                        ? `Failed (exit ${run.exit_code ?? "?"})`
                        : "Cancelled"}
                    </span>
                  )}
                  {errorLines.length > 0 && (
                    <button
                      onClick={() => setErrorsOnly((v) => !v)}
                      className={`flex items-center gap-1 rounded-full border px-2 py-0.5 font-medium transition ${
                        errorsOnly
                          ? "border-rose-400 bg-rose-500/30 text-rose-100"
                          : "border-rose-500/40 bg-rose-500/10 text-rose-300 hover:bg-rose-500/20"
                      }`}
                    >
                      <Filter className="h-3 w-3" />
                      {errorLines.length} error{errorLines.length === 1 ? "" : "s"}
                    </button>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <div className="relative">
                    <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-slate-500" />
                    <input
                      value={logFilter}
                      onChange={(e) => setLogFilter(e.target.value)}
                      placeholder="Filter output..."
                      className="w-40 rounded-md border border-slate-700 bg-slate-950 py-1 pl-6 pr-2 text-[11px] text-slate-200 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
                    />
                  </div>
                  <button
                    onClick={() => setAutoScroll((v) => !v)}
                    className={`flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] ${
                      autoScroll
                        ? "border-sky-500/40 bg-sky-500/15 text-sky-200"
                        : "border-slate-700 text-slate-400 hover:text-slate-200"
                    }`}
                    title="Auto-scroll to latest output"
                  >
                    <ArrowDownToLine className="h-3 w-3" /> Follow
                  </button>
                  <button
                    onClick={() => void handleCopyLog()}
                    disabled={!logText}
                    className="flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-40"
                    title="Copy full log to clipboard"
                  >
                    {copiedLog ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-400" /> Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" /> Copy
                      </>
                    )}
                  </button>
                  <a
                    href={`/api/runs/${runId}/log?download=1`}
                    download={`${runId}.log`}
                    className="flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                    title="Download full run log"
                  >
                    <Download className="h-3 w-3" /> .log
                  </a>
                </div>
              </div>

              {/* Viewport: Activity & Chat OR Raw Log */}
              {effectiveOutputMode === "activity" && run.exec_mode === "stream" ? (
                <div className="h-[460px] space-y-2.5 overflow-auto p-4 text-xs">
                  {visibleEvents.length > 0 ? (
                    visibleEvents.map((ev) => {
                      if (ev.kind === "user") {
                        return (
                          <div
                            key={ev.seq}
                            className="rounded-xl border border-sky-500/30 bg-sky-950/35 p-3"
                          >
                            <div className="mb-1 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-sky-300">
                              <User className="h-3 w-3" />
                              You · Turn #{ev.turn}
                            </div>
                            <div className="whitespace-pre-wrap break-words text-slate-100">
                              {ev.text}
                            </div>
                          </div>
                        );
                      }
                      if (ev.kind === "assistant") {
                        return (
                          <div
                            key={ev.seq}
                            className="rounded-xl border border-slate-700/80 bg-slate-900/90 p-3.5"
                          >
                            <div className="mb-1.5 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-emerald-300">
                              <Bot className="h-3 w-3" />
                              {run.runner_cli || "Agent"} · Turn #{ev.turn}
                            </div>
                            <div className="whitespace-pre-wrap break-words leading-relaxed text-slate-100">
                              {ev.text}
                            </div>
                          </div>
                        );
                      }
                      if (ev.kind === "tool_start" || ev.kind === "tool_end") {
                        return <ToolEventCard key={ev.seq} ev={ev} />;
                      }
                      if (ev.kind === "error") {
                        return (
                          <div
                            key={ev.seq}
                            className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/45 px-3 py-2 font-mono text-[11px] text-rose-200"
                          >
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                            <pre className="min-w-0 flex-1 whitespace-pre-wrap break-words">
                              {ev.text}
                            </pre>
                          </div>
                        );
                      }
                      if (ev.kind === "thinking") {
                        return (
                          <div
                            key={ev.seq}
                            className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-[11px] italic text-slate-400"
                          >
                            <span className="mr-1.5 not-italic text-violet-400">[thinking]</span>
                            {ev.text}
                          </div>
                        );
                      }
                      if (ev.kind === "session" || ev.kind === "result" || ev.kind === "usage") {
                        return (
                          <div
                            key={ev.seq}
                            className="flex items-center gap-2 rounded-lg border border-violet-900/40 bg-violet-950/20 px-3 py-1.5 font-mono text-[11px] text-violet-300"
                          >
                            <Sparkles className="h-3 w-3 shrink-0 text-violet-400" />
                            <span className="break-all">
                              [{ev.kind}] {ev.text}
                            </span>
                          </div>
                        );
                      }
                      return (
                        <div
                          key={ev.seq}
                          className="flex items-center gap-2 px-1 font-mono text-[11px] text-slate-400"
                        >
                          <Cpu className="h-3 w-3 shrink-0 text-slate-500" />
                          <span className="break-all">{ev.text}</span>
                        </div>
                      );
                    })
                  ) : logText ? (
                    <div className="space-y-2">
                      <p className="text-[11px] text-slate-400">
                        Structured events were not recorded for this run. Showing raw log output:
                      </p>
                      <pre className="whitespace-pre-wrap break-words font-mono text-xs text-slate-200">
                        {logText}
                      </pre>
                    </div>
                  ) : isRunning ? (
                    <div className="text-slate-400">
                      Waiting for agent activity... (session info, tool calls, responses, and errors stream here live)
                    </div>
                  ) : (
                    <div className="text-slate-500">(No activity recorded)</div>
                  )}
                  {liveAssistantDraft && (
                    <div className="rounded-xl border border-emerald-500/40 bg-slate-900/90 p-3.5">
                      <div className="mb-1.5 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-emerald-300">
                        <Bot className="h-3 w-3 animate-pulse" />
                        {run.runner_cli || "Agent"} · streaming...
                      </div>
                      <div className="whitespace-pre-wrap break-words leading-relaxed text-slate-100">
                        {liveAssistantDraft}
                      </div>
                    </div>
                  )}
                  <div ref={activityEndRef} />
                </div>
              ) : (
                <div className="h-[480px] overflow-auto p-4 font-mono text-xs leading-relaxed text-slate-200">
                  <pre className="whitespace-pre-wrap break-words">
                    {visibleLines.length > 0 ? (
                      visibleLines.map((line) => (
                        <div key={line.num} className={`flex gap-3 ${lineClassName(line.kind)}`}>
                          <span className="w-8 shrink-0 select-none text-right text-[10px] text-slate-600">
                            {line.num}
                          </span>
                          <span className="min-w-0 flex-1">{line.text || " "}</span>
                        </div>
                      ))
                    ) : logText ? (
                      <span className="text-slate-500">
                        No log lines match the current filter.
                      </span>
                    ) : isRunning ? (
                      <span className="text-slate-400">
                        Waiting for output... (streaming startup metadata, tool calls, stdout, and stderr)
                      </span>
                    ) : (
                      <span className="text-slate-500">(No output recorded)</span>
                    )}
                  </pre>
                  <div ref={logEndRef} />
                </div>
              )}
            </div>
          )}

          {/* Persistent Multi-Turn User Input Composer (for Coding CLI runs) */}
          {isCodingCli && run.exec_mode === "stream" && (
            <div
              className={`rounded-xl border p-3.5 ${
                isAwaitingInput
                  ? "border-violet-500/50 bg-violet-950/20"
                  : "border-slate-800 bg-slate-900/70"
              }`}
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <div className="flex items-center gap-2 font-medium text-slate-200">
                  <MessageSquare className="h-3.5 w-3.5 text-sky-400" />
                  <span>
                    {isRunning
                      ? `Agent is working on Turn ${run.turn_count}...`
                      : isAwaitingInput
                      ? "Reply to Agent (Turn continues with full context)"
                      : "Send Follow-up Input (Resumes session with context)"}
                  </span>
                </div>
                <span
                  className={`rounded-full px-2 py-0.5 font-mono text-[10px] ${
                    run.session_id
                      ? "border border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                      : "border border-slate-700 bg-slate-800 text-slate-400"
                  }`}
                >
                  {run.session_id
                    ? `Native session: ${run.session_id.slice(0, 12)}`
                    : "Context carry: transcript"}
                </span>
              </div>

              <div className="flex flex-col gap-2 sm:flex-row">
                <textarea
                  rows={2}
                  value={replyText}
                  disabled={isRunning || sendingReply}
                  onChange={(e) => setReplyText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                      e.preventDefault();
                      void handleSendReply();
                    }
                  }}
                  placeholder={
                    isRunning
                      ? "Wait for the current turn to pause or finish before replying..."
                      : "Answer the agent's question, provide missing inputs, or give next instructions... (Ctrl+Enter to send)"
                  }
                  className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-500 focus:border-sky-500 focus:outline-none disabled:opacity-50"
                />
                <div className="flex flex-col justify-between gap-1.5 sm:w-44">
                  <button
                    type="button"
                    onClick={() => void handleSendReply()}
                    disabled={isRunning || sendingReply || !replyText.trim()}
                    className="flex items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-40"
                  >
                    <Send className="h-3.5 w-3.5" />
                    {sendingReply ? "Sending..." : "Send Input"}
                  </button>
                  <label className="flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={replyAutoApprove}
                      onChange={(e) => setReplyAutoApprove(e.target.checked)}
                    />
                    <span>Auto-approve tools</span>
                  </label>
                </div>
              </div>

              {replyError && (
                <div className="mt-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-1.5 text-xs text-rose-200">
                  {replyError}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {tab === "os_audit" && (
        <OsAuditPanel
          runId={run.id}
          audit={osAudit}
          liveEvents={liveOsEvents}
          includeSystem={includeSystemOs}
          onToggleSystem={(v) => setIncludeSystemOs(v)}
          onRefresh={() => void fetchSnapshots()}
        />
      )}

      {tab === "data_shared" && <DataSharedPanel runId={run.id} data={dataShared} />}

      {tab === "diff" && (
        <div className="space-y-3">
          {run.worktree_path ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-4 py-2.5 text-xs">
                <span className="font-mono text-slate-400">
                  Worktree: {run.worktree_path} ({run.worktree_branch})
                </span>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => setShowPrModal(true)}
                    disabled={!diffInfo?.has_changes}
                    className="flex items-center gap-1 rounded-lg border border-sky-600/60 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 hover:bg-sky-500/25 disabled:opacity-40"
                  >
                    <GitPullRequest className="h-3.5 w-3.5" /> Create Pull Request
                  </button>
                  <button
                    onClick={handleApplyWorktree}
                    disabled={!diffInfo?.has_changes}
                    className="flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                  >
                    <Check className="h-3.5 w-3.5" /> Apply to Target Repo
                  </button>
                  <button
                    onClick={handleDiscardWorktree}
                    className="flex items-center gap-1 rounded-lg border border-rose-800 bg-rose-950/40 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-950"
                  >
                    <Trash2 className="h-3.5 w-3.5" /> Discard Worktree
                  </button>
                </div>
              </div>
              <div className="max-h-[440px] overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-4 font-mono text-xs">
                {diffInfo?.diff ? (
                  diffInfo.diff.split("\n").map((line, i) => (
                    <div
                      key={i}
                      className={
                        line.startsWith("+") && !line.startsWith("+++")
                          ? "bg-emerald-950/60 text-emerald-300"
                          : line.startsWith("-") && !line.startsWith("---")
                          ? "bg-rose-950/60 text-rose-300"
                          : line.startsWith("@@")
                          ? "text-sky-400"
                          : "text-slate-300"
                      }
                    >
                      {line || " "}
                    </div>
                  ))
                ) : (
                  <p className="text-slate-500">No file changes detected in worktree.</p>
                )}
              </div>
            </>
          ) : (
            <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-xs text-slate-400">
              This run used <span className="font-mono text-slate-200">{run.isolation_mode}</span> mode
              (or its worktree was already discarded).
            </div>
          )}
        </div>
      )}

      {tab === "artifacts" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="space-y-1 rounded-xl border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-slate-300">Generated Files</span>
              {artifacts.length > 0 && (
                <a
                  href={`/api/runs/${runId}/artifacts-zip`}
                  download={`${runId}-artifacts.zip`}
                  className="flex items-center gap-1 rounded-md border border-sky-600/60 bg-sky-500/10 px-2 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/20"
                >
                  <Archive className="h-3 w-3" /> Download All (.zip)
                </a>
              )}
            </div>
            {artifacts.map((art) => (
              <div
                key={art.relpath}
                className={`flex items-center justify-between gap-1 rounded-lg px-2 py-1.5 text-xs ${
                  selectedArtifact === art.relpath
                    ? "bg-sky-500/15 text-sky-200"
                    : "text-slate-300 hover:bg-slate-800"
                }`}
              >
                <button
                  onClick={() => void handleOpenArtifact(art.relpath)}
                  className="flex min-w-0 flex-1 items-center justify-between text-left"
                >
                  <span className="truncate font-mono">{art.relpath}</span>
                  <span className="ml-2 shrink-0 text-[10px] text-slate-500">
                    {(art.size_bytes / 1024).toFixed(1)} KB
                  </span>
                </button>
                <a
                  href={`/api/runs/${runId}/artifacts/${encodeURI(art.relpath)}?download=1`}
                  download={art.relpath.split("/").pop()}
                  title={`Download ${art.relpath}`}
                  className="ml-1 shrink-0 rounded p-1 text-slate-400 hover:bg-slate-700/60 hover:text-white"
                >
                  <Download className="h-3.5 w-3.5" />
                </a>
              </div>
            ))}
            {artifacts.length === 0 && (
              <p className="text-xs text-slate-500">No artifacts saved in this run&apos;s artifact directory.</p>
            )}
          </div>
          <div className="lg:col-span-2 flex flex-col rounded-xl border border-slate-800 bg-slate-950 max-h-[440px] overflow-hidden">
            {selectedArtifact ? (
              <>
                <div className="flex items-center justify-between border-b border-slate-800 bg-slate-900/60 px-4 py-2 text-xs">
                  <span className="truncate font-mono text-slate-300">{selectedArtifact}</span>
                  <a
                    href={`/api/runs/${runId}/artifacts/${encodeURI(selectedArtifact)}?download=1`}
                    download={selectedArtifact.split("/").pop()}
                    className="flex shrink-0 items-center gap-1 rounded-md border border-slate-700 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-800"
                  >
                    <Download className="h-3 w-3" /> Download
                  </a>
                </div>
                <pre className="flex-1 overflow-auto p-4 font-mono text-xs text-slate-200 whitespace-pre-wrap break-words">
                  {artifactContent}
                </pre>
              </>
            ) : (
              <p className="p-4 font-mono text-xs text-slate-500">
                Select an artifact on the left to inspect or download its contents.
              </p>
            )}
          </div>
        </div>
      )}

      {tab === "command" && (
        <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs">
          {run.session_id && (
            <div>
              <div className="mb-1 font-semibold text-slate-300">Native Session Context ID</div>
              <pre className="overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-emerald-300">
                {run.session_id}
              </pre>
            </div>
          )}
          <div>
            <div className="mb-1 font-semibold text-slate-300">Resolved argv (latest turn)</div>
            <pre className="overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-sky-300">
              {JSON.stringify(run.command_argv, null, 2)}
            </pre>
          </div>
          <div>
            <div className="mb-1 font-semibold text-slate-300">Inputs</div>
            <pre className="overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-slate-300">
              {JSON.stringify(run.inputs, null, 2)}
            </pre>
          </div>
        </div>
      )}

      {showPrModal && (
        <CreatePrModal
          target={{ kind: "run", runId }}
          onClose={() => setShowPrModal(false)}
        />
      )}
    </div>
  );
}
