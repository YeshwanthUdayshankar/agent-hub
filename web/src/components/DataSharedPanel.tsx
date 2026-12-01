import { useState } from "react";
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  ChevronDown,
  ChevronRight,
  Download,
  FileText,
  FolderOpen,
  Globe,
  KeyRound,
  Shield,
  AlertTriangle,
} from "lucide-react";
import type { DataSharedResponse } from "../types";

interface Props {
  runId: string;
  data: DataSharedResponse | null;
}

export function DataSharedPanel({ runId, data }: Props) {
  const [expandedPrompts, setExpandedPrompts] = useState<Record<number, boolean>>({ 1: true });

  if (!data) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-xs text-slate-400">
        Loading data-sharing provenance ledger...
      </div>
    );
  }

  const { inbound, outbound } = data;
  const togglePrompt = (turn: number) =>
    setExpandedPrompts((prev) => ({ ...prev, [turn]: !prev[turn] }));

  return (
    <div className="space-y-4 text-xs">
      {/* Top provenance summary & export bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-1.5 font-semibold text-white">
            <Shield className="h-4 w-4 text-sky-400" />
            Data-Sharing Provenance Ledger
          </div>
          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-sky-300">
            profile={data.security_profile || "monitored"}
          </span>
          {data.sandbox_backend && (
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
              backend={data.sandbox_backend}
            </span>
          )}
          {data.network_policy && (
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-violet-300">
              net={data.network_policy}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <a
            href={`/api/runs/${runId}/audit-report?format=md&download=1`}
            download={`${runId}-audit-report.md`}
            className="flex items-center gap-1 rounded-lg border border-sky-600/60 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/20"
          >
            <Download className="h-3 w-3" /> Audit Report (.md)
          </a>
          <a
            href={`/api/runs/${runId}/data-shared?download=1`}
            download={`${runId}-data-shared.json`}
            className="flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
          >
            <Download className="h-3 w-3" /> Ledger (.json)
          </a>
        </div>
      </div>

      {/* INBOUND: Shared WITH the Agent */}
      <div className="space-y-3 rounded-xl border border-sky-900/50 bg-slate-900/50 p-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-sky-200">
          <ArrowDownToLine className="h-4 w-4 text-sky-400" />
          Shared WITH Agent (Inbound Context &amp; Access)
        </div>

        {/* 1. Prompts sent */}
        <div className="space-y-2">
          <div className="text-xs font-semibold text-slate-300">
            Composed Prompts &amp; Instructions Sent ({inbound.prompts.length})
          </div>
          {inbound.prompts.length > 0 ? (
            inbound.prompts.map((p) => {
              const isOpen = Boolean(expandedPrompts[p.turn]);
              return (
                <div key={p.turn} className="rounded-lg border border-slate-800 bg-slate-950">
                  <button
                    type="button"
                    onClick={() => togglePrompt(p.turn)}
                    className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left"
                  >
                    <div className="flex items-center gap-2">
                      {isOpen ? (
                        <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                      )}
                      <span className="font-semibold text-sky-300">Turn #{p.turn}</span>
                      <span className="font-mono text-[11px] text-slate-400">
                        {p.chars.toLocaleString()} chars · ~{p.est_tokens.toLocaleString()} tokens · sha:{p.sha256}
                      </span>
                    </div>
                  </button>
                  {isOpen && (
                    <pre className="max-h-60 overflow-auto border-t border-slate-800 p-3 font-mono text-[11px] text-slate-200 whitespace-pre-wrap break-words">
                      {p.full_prompt}
                    </pre>
                  )}
                </div>
              );
            })
          ) : (
            <p className="text-slate-500">CLI engine run (see typed inputs &amp; argv below).</p>
          )}
        </div>

        {/* 2. Directories Exposed (Mounts) */}
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
            <FolderOpen className="h-3.5 w-3.5 text-amber-400" />
            Filesystem Mounts Exposed ({inbound.mounts.length})
          </div>
          <div className="max-h-40 space-y-1 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-2 font-mono text-[11px]">
            {inbound.mounts.map((m, idx) => (
              <div key={`${m.path}-${idx}`} className="flex items-center justify-between gap-2 px-1 py-0.5">
                <div className="flex min-w-0 items-center gap-2">
                  <span
                    className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                      m.mode === "rw"
                        ? "bg-amber-500/20 text-amber-200"
                        : "bg-emerald-500/15 text-emerald-300"
                    }`}
                  >
                    {m.mode}
                  </span>
                  <span className="truncate text-slate-200" title={m.path}>
                    {m.path}
                  </span>
                </div>
                <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                  {m.role}
                </span>
              </div>
            ))}
          </div>
        </div>

        {/* 3. Environment Variables Exposed vs Withheld */}
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
              <KeyRound className="h-3.5 w-3.5 text-emerald-400" />
              Environment Keys Exposed ({inbound.env_keys_exposed.length})
            </span>
            <span
              className={`rounded-full px-2.5 py-0.5 font-mono text-[10px] font-medium ${
                inbound.env_vars_withheld_count > 0
                  ? "border border-emerald-500/30 bg-emerald-500/15 text-emerald-200"
                  : "border border-amber-500/30 bg-amber-500/10 text-amber-200"
              }`}
            >
              {inbound.env_vars_withheld_count > 0
                ? `${inbound.env_vars_withheld_count} host env vars scrubbed / withheld`
                : "Host shell env inherited (values redacted in logs)"}
            </span>
          </div>
          <div className="flex max-h-28 flex-wrap gap-1.5 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
            {inbound.env_keys_exposed.map((e) => (
              <span
                key={e.key}
                title={`Source: ${e.source}`}
                className="rounded border border-slate-800 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-300"
              >
                {e.key}
                <span className="ml-1 text-slate-500">({e.source})</span>
              </span>
            ))}
          </div>
        </div>

        {/* 4. Files Read by Agent */}
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
            <FileText className="h-3.5 w-3.5 text-sky-400" />
            Files Read by Agent ({inbound.files_read.length})
          </div>
          {inbound.files_read.length > 0 ? (
            <div className="max-h-48 space-y-1 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-2 font-mono text-[11px]">
              {inbound.files_read.map((f) => (
                <div
                  key={f.path}
                  className={`flex items-center justify-between gap-2 rounded px-2 py-1 ${
                    f.sensitive_warning
                      ? "bg-rose-950/40 text-rose-200 border border-rose-500/30"
                      : "text-slate-300"
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    {f.sensitive_warning && (
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-rose-400" />
                    )}
                    <span className="truncate" title={f.path}>
                      {f.path}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2 text-[10px] text-slate-400">
                    <span>{f.scope}</span>
                    {f.size_bytes > 0 && <span>{(f.size_bytes / 1024).toFixed(1)} KB</span>}
                    {f.source && <span className="text-slate-500">{f.source}</span>}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-slate-500">No workspace or external file reads captured yet.</p>
          )}
        </div>
      </div>

      {/* OUTBOUND: Produced BY the Agent */}
      <div className="space-y-3 rounded-xl border border-violet-900/50 bg-slate-900/50 p-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-violet-200">
          <ArrowUpFromLine className="h-4 w-4 text-violet-400" />
          Produced BY Agent (Outputs, Mutations &amp; Network Egress)
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
            <div className="text-[11px] text-slate-400">Assistant Responses</div>
            <div className="mt-1 text-base font-bold text-white">
              {outbound.assistant_turns.length} turn{outbound.assistant_turns.length === 1 ? "" : "s"}
            </div>
            {outbound.total_tokens !== null && outbound.total_tokens !== undefined && (
              <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                {outbound.total_tokens.toLocaleString()} total tokens
                {outbound.total_cost_usd ? ` · $${outbound.total_cost_usd.toFixed(4)}` : ""}
              </div>
            )}
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
            <div className="text-[11px] text-slate-400">Worktree Files Mutated</div>
            <div className="mt-1 text-base font-bold text-white">
              {(outbound.files_mutated || []).length}
            </div>
            {(outbound.files_mutated || []).length > 0 && (
              <div className="mt-0.5 truncate font-mono text-[10px] text-emerald-300">
                {(outbound.files_mutated || []).slice(0, 3).join(", ")}
              </div>
            )}
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
            <div className="text-[11px] text-slate-400">Artifacts Generated</div>
            <div className="mt-1 text-base font-bold text-white">
              {(outbound.artifacts || []).length}
            </div>
            {(outbound.artifacts || []).length > 0 && (
              <div className="mt-0.5 truncate font-mono text-[10px] text-sky-300">
                {(outbound.artifacts || []).map((a) => a.relpath).slice(0, 3).join(", ")}
              </div>
            )}
          </div>
        </div>

        {/* Network Egress Summary */}
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
            <Globe className="h-3.5 w-3.5 text-cyan-400" />
            Outbound Network Destinations ({outbound.network_hosts.length})
          </div>
          {outbound.network_hosts.length > 0 ? (
            <div className="space-y-1 rounded-lg border border-slate-800 bg-slate-950 p-2 font-mono text-[11px]">
              {outbound.network_hosts.map((h) => (
                <div
                  key={`${h.host}:${h.port}`}
                  className={`flex flex-wrap items-center justify-between gap-2 rounded px-2 py-1 ${
                    h.blocked_count > 0 ? "bg-rose-950/40 text-rose-200" : "text-slate-200"
                  }`}
                >
                  <span>
                    {h.host}:{h.port}
                  </span>
                  <div className="flex items-center gap-3 text-[10px]">
                    <span className="text-emerald-300">allowed={h.allowed_count}</span>
                    {h.blocked_count > 0 && (
                      <span className="font-semibold text-rose-300">blocked={h.blocked_count}</span>
                    )}
                    <span className="text-slate-400">
                      sent={h.bytes_sent.toLocaleString()}B · recv={h.bytes_received.toLocaleString()}B
                    </span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-slate-500">Zero outbound HTTP/HTTPS network requests recorded.</p>
          )}
        </div>
      </div>
    </div>
  );
}
