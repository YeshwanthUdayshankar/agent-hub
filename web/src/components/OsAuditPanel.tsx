import { useMemo, useState } from "react";
import {
  ShieldAlert,
  ShieldCheck,
  Terminal,
  FileText,
  Globe,
  Ban,
  Search,
  Download,
  RefreshCw,
} from "lucide-react";
import type { OsAuditEvent, OsAuditResponse } from "../types";

interface Props {
  runId: string;
  audit: OsAuditResponse | null;
  liveEvents: OsAuditEvent[];
  includeSystem: boolean;
  onToggleSystem: (val: boolean) => void;
  onRefresh: () => void;
}

export function OsAuditPanel({
  runId,
  audit,
  liveEvents,
  includeSystem,
  onToggleSystem,
  onRefresh,
}: Props) {
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [search, setSearch] = useState<string>("");

  const mergedEvents = useMemo(() => {
    const base = audit?.events || [];
    const seen = new Set(base.map((e) => e.seq));
    const combined = [...base];
    for (const ev of liveEvents) {
      if (!seen.has(ev.seq)) {
        seen.add(ev.seq);
        combined.push(ev);
      }
    }
    return combined.sort((a, b) => a.seq - b.seq);
  }, [audit?.events, liveEvents]);

  const alerts = useMemo(
    () => mergedEvents.filter((e) => e.severity === "high" || e.severity === "warning"),
    [mergedEvents]
  );

  const visibleEvents = useMemo(() => {
    const q = search.trim().toLowerCase();
    return mergedEvents.filter((e) => {
      if (!includeSystem && e.is_system_noise && e.severity === "info") return false;
      if (categoryFilter === "alerts") {
        if (e.severity !== "warning" && e.severity !== "high") return false;
      } else if (categoryFilter === "file_write") {
        if (e.category !== "file_write" && e.category !== "file_delete" && e.category !== "permission") {
          return false;
        }
      } else if (categoryFilter !== "all" && e.category !== categoryFilter) {
        return false;
      }
      if (q) {
        const hay = `${e.category} ${e.action} ${e.target} ${e.detail} ${e.alert_reason || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [mergedEvents, includeSystem, categoryFilter, search]);

  const summary = audit?.summary;

  return (
    <div className="space-y-4">
      {/* Top KPI strip */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
            <Terminal className="h-3.5 w-3.5 text-sky-400" /> Processes
          </div>
          <div className="mt-1 text-lg font-bold text-white">
            {summary?.processes_spawned ?? mergedEvents.filter((e) => e.category === "process").length}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
            <FileText className="h-3.5 w-3.5 text-emerald-400" /> Files Read
          </div>
          <div className="mt-1 text-lg font-bold text-white">
            {summary ? `${summary.files_read_workspace}` : "0"}
            {summary && summary.files_read_outside > 0 && (
              <span className="ml-1.5 text-xs font-medium text-amber-300">
                (+{summary.files_read_outside} outside)
              </span>
            )}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
            <FileText className="h-3.5 w-3.5 text-violet-400" /> Writes / Deletes
          </div>
          <div className="mt-1 text-lg font-bold text-white">{summary?.files_written ?? 0}</div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
            <Globe className="h-3.5 w-3.5 text-cyan-400" /> Network
          </div>
          <div className="mt-1 text-lg font-bold text-white">
            {summary?.network_allowed ?? 0}
            {summary && summary.network_blocked > 0 && (
              <span className="ml-1.5 text-xs font-medium text-rose-300">
                ({summary.network_blocked} blocked)
              </span>
            )}
          </div>
        </div>
        <div
          className={`rounded-xl border p-3 ${
            (summary?.alerts_total ?? alerts.length) > 0
              ? "border-rose-500/40 bg-rose-950/30"
              : "border-emerald-800/40 bg-emerald-950/20"
          }`}
        >
          <div className="flex items-center gap-1.5 text-[11px] text-slate-300">
            {(summary?.alerts_total ?? alerts.length) > 0 ? (
              <ShieldAlert className="h-3.5 w-3.5 text-rose-400" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            )}
            Alerts / Blocked
          </div>
          <div className="mt-1 text-lg font-bold text-white">
            {summary?.alerts_total ?? alerts.length}
            <span className="ml-1.5 text-xs font-normal text-slate-400">
              / {summary?.blocked_total ?? 0} blocked
            </span>
          </div>
        </div>
      </div>

      {/* Security Alerts callout */}
      {alerts.length > 0 && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/25 p-3.5 text-xs">
          <div className="mb-2 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-semibold text-rose-200">
              <ShieldAlert className="h-4 w-4 text-rose-400" />
              Security Alerts &amp; Blocked OS Actions ({alerts.length})
            </div>
            <button
              type="button"
              onClick={() => setCategoryFilter(categoryFilter === "alerts" ? "all" : "alerts")}
              className="rounded border border-rose-400/40 bg-rose-500/20 px-2 py-0.5 text-[11px] text-rose-100 hover:bg-rose-500/30"
            >
              {categoryFilter === "alerts" ? "Show All Events" : "Focus Alerts"}
            </button>
          </div>
          <div className="max-h-40 space-y-1.5 overflow-y-auto">
            {alerts.slice(0, 12).map((a) => (
              <div
                key={a.seq}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-500/20 bg-slate-950/70 px-2.5 py-1.5 font-mono text-[11px]"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <span
                    className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                      a.verdict === "blocked"
                        ? "bg-rose-500/30 text-rose-100"
                        : a.severity === "high"
                        ? "bg-rose-500/20 text-rose-200"
                        : "bg-amber-500/20 text-amber-200"
                    }`}
                  >
                    {a.verdict === "blocked" ? "BLOCKED" : a.severity}
                  </span>
                  <span className="truncate text-rose-100" title={a.alert_reason || a.target}>
                    {a.alert_reason || `${a.action} ${a.target}`}
                  </span>
                </div>
                <span className="shrink-0 text-[10px] text-slate-400">{a.scope}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Toolbar & Filters */}
      <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-950">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/80 px-3 py-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-1">
            {[
              { id: "all", label: "All" },
              { id: "alerts", label: `Alerts (${alerts.length})` },
              { id: "process", label: "Processes" },
              { id: "file_read", label: "File Reads" },
              { id: "file_write", label: "File Writes" },
              { id: "network", label: "Network" },
              { id: "blocked", label: "Blocked" },
            ].map((f) => (
              <button
                key={f.id}
                type="button"
                onClick={() => setCategoryFilter(f.id)}
                className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
                  categoryFilter === f.id
                    ? "bg-sky-500/20 text-sky-200 border border-sky-500/40"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-slate-500" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search paths, hosts, cmds..."
                className="w-44 rounded-md border border-slate-700 bg-slate-950 py-1 pl-6 pr-2 text-[11px] text-slate-200 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
              />
            </div>
            <label className="flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer">
              <input
                type="checkbox"
                checked={includeSystem}
                onChange={(e) => onToggleSystem(e.target.checked)}
              />
              <span>System/lib calls</span>
            </label>
            <button
              type="button"
              onClick={onRefresh}
              className="rounded-md border border-slate-700 p-1 text-slate-300 hover:bg-slate-800"
              title="Refresh OS audit"
            >
              <RefreshCw className="h-3 w-3" />
            </button>
            <a
              href={`/api/runs/${runId}/os-audit?download=1`}
              download={`${runId}-os-audit.json`}
              className="flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
            >
              <Download className="h-3 w-3" /> JSON
            </a>
          </div>
        </div>

        <div className="max-h-[460px] overflow-auto">
          {visibleEvents.length > 0 ? (
            <table className="w-full text-left font-mono text-[11px]">
              <thead className="sticky top-0 bg-slate-900/95 text-[10px] uppercase text-slate-400">
                <tr>
                  <th className="px-3 py-2">Category</th>
                  <th className="px-3 py-2">Action</th>
                  <th className="px-3 py-2">Target / Path / Host</th>
                  <th className="px-3 py-2">Scope</th>
                  <th className="px-3 py-2">Verdict</th>
                  <th className="px-3 py-2">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {visibleEvents.map((ev) => (
                  <tr
                    key={ev.seq}
                    className={
                      ev.verdict === "blocked" || ev.severity === "high"
                        ? "bg-rose-950/35 text-rose-100"
                        : ev.severity === "warning"
                        ? "bg-amber-950/20 text-amber-100"
                        : "text-slate-300 hover:bg-slate-900/60"
                    }
                  >
                    <td className="whitespace-nowrap px-3 py-1.5">
                      <span
                        className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          ev.category === "blocked"
                            ? "bg-rose-500/25 text-rose-200"
                            : ev.category === "network"
                            ? "bg-cyan-500/15 text-cyan-300"
                            : ev.category === "process"
                            ? "bg-sky-500/15 text-sky-300"
                            : ev.category === "file_write" || ev.category === "file_delete"
                            ? "bg-violet-500/15 text-violet-300"
                            : "bg-slate-800 text-slate-300"
                        }`}
                      >
                        {ev.category === "blocked" && <Ban className="h-2.5 w-2.5" />}
                        {ev.category}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-3 py-1.5 text-slate-300">{ev.action}</td>
                    <td className="max-w-sm truncate px-3 py-1.5 text-slate-100" title={ev.target}>
                      {ev.target}
                    </td>
                    <td className="whitespace-nowrap px-3 py-1.5 text-slate-400">{ev.scope}</td>
                    <td className="whitespace-nowrap px-3 py-1.5">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                          ev.verdict === "blocked"
                            ? "bg-rose-500/30 text-rose-100"
                            : ev.verdict === "error"
                            ? "bg-amber-500/20 text-amber-200"
                            : "bg-emerald-500/15 text-emerald-300"
                        }`}
                      >
                        {ev.verdict}
                      </span>
                    </td>
                    <td className="max-w-xs truncate px-3 py-1.5 text-slate-400" title={ev.alert_reason || ev.detail}>
                      {ev.alert_reason || ev.detail || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="p-8 text-center text-xs text-slate-500">
              {audit?.security_profile === "unrestricted"
                ? "OS interaction tracing was disabled because this run used the Unrestricted profile."
                : "No OS interactions recorded matching the current filter."}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
