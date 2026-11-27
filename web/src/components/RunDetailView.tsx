import { useCallback, useEffect, useRef, useState } from "react";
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
} from "lucide-react";
import { api, wsUrl } from "../api";
import type { ArtifactItem, RunRecord, WorktreeDiffInfo } from "../types";
import { PtyTerminal } from "./PtyTerminal";

interface Props {
  runId: string;
  langfuseReachable: boolean;
  onBack: () => void;
  onUpdated: () => void;
}

export function RunDetailView({ runId, langfuseReachable, onBack, onUpdated }: Props) {
  const [run, setRun] = useState<RunRecord | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactItem[]>([]);
  const [selectedArtifact, setSelectedArtifact] = useState<string | null>(null);
  const [artifactContent, setArtifactContent] = useState<string>("");
  const [diffInfo, setDiffInfo] = useState<WorktreeDiffInfo | null>(null);
  const [logText, setLogText] = useState<string>("");
  const [tab, setTab] = useState<"output" | "diff" | "artifacts" | "command">("output");
  const [notice, setNotice] = useState<string | null>(null);
  const logEndRef = useRef<HTMLDivElement | null>(null);
  const onUpdatedRef = useRef(onUpdated);
  onUpdatedRef.current = onUpdated;

  const refreshDetail = useCallback(async () => {
    try {
      const detail = await api.runDetail(runId);
      setRun(detail.run);
      setArtifacts(detail.artifacts);
      if (detail.run.isolation_mode === "worktree" && detail.run.worktree_path) {
        const d = await api.runDiff(runId);
        setDiffInfo(d);
      } else {
        setDiffInfo(null);
      }
    } catch {
      // ignore
    }
  }, [runId]);

  useEffect(() => {
    void refreshDetail();
  }, [refreshDetail]);

  // Connect structured log WebSocket when exec_mode === "stream"
  useEffect(() => {
    if (!run || run.exec_mode !== "stream") return;
    setLogText("");
    const ws = new WebSocket(wsUrl(`/api/runs/${runId}/stream`));
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data) as {
          type: string;
          data?: string;
          status?: RunRecord["status"];
          exit_code?: number | null;
        };
        if (msg.type === "replay" && msg.data) {
          setLogText(msg.data);
        } else if (msg.type === "output" && msg.data) {
          setLogText((prev) => prev + msg.data);
        } else if (msg.type === "status" && msg.status) {
          setRun((prev) => (prev ? { ...prev, status: msg.status! } : prev));
        } else if (msg.type === "exit") {
          void refreshDetail();
          onUpdatedRef.current();
        }
      } catch {
        // ignore
      }
    };
    return () => ws.close();
  }, [run?.id, run?.exec_mode, runId, refreshDetail]);

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logText]);

  const handleOpenArtifact = async (relpath: string) => {
    setSelectedArtifact(relpath);
    try {
      const txt = await api.readArtifact(runId, relpath);
      setArtifactContent(txt);
    } catch (e) {
      setArtifactContent(`Failed to load artifact: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleCancel = async () => {
    await api.cancelRun(runId);
    void refreshDetail();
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

  const isRunning = run.status === "running" || run.status === "queued";
  const statusColor =
    run.status === "succeeded"
      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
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
            <div className="flex items-center gap-2">
              <h2 className="text-base font-semibold text-white">{run.asset_name}</h2>
              <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${statusColor}`}>
                {run.status}
              </span>
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                {run.exec_mode}
              </span>
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-violet-300">
                {run.isolation_mode}
              </span>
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
            onClick={() => void refreshDetail()}
            className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800"
            title="Refresh run details"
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

      {/* Tabs */}
      <div className="flex gap-1 border-b border-slate-800">
        {[
          { id: "output", label: run.exec_mode === "pty" ? "Interactive Terminal (PTY)" : "Live Output", icon: Terminal },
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
        <div>
          {run.exec_mode === "pty" ? (
            <PtyTerminal
              runId={run.id}
              onExit={() => {
                void refreshDetail();
                onUpdated();
              }}
            />
          ) : (
            <div className="h-[480px] overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-200">
              <pre className="whitespace-pre-wrap break-words">
                {logText || (isRunning ? "Waiting for output..." : "(No output recorded)")}
              </pre>
              <div ref={logEndRef} />
            </div>
          )}
        </div>
      )}

      {tab === "diff" && (
        <div className="space-y-3">
          {run.worktree_path ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-4 py-2.5 text-xs">
                <span className="font-mono text-slate-400">
                  Worktree: {run.worktree_path} ({run.worktree_branch})
                </span>
                <div className="flex gap-2">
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
          <div>
            <div className="mb-1 font-semibold text-slate-300">Resolved argv</div>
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
    </div>
  );
}
