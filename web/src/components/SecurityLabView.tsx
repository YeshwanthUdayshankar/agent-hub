import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  PackagePlus,
  RefreshCw,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wrench,
} from "lucide-react";
import { api } from "../api";
import type {
  AgentTrialRecord,
  QuarantineFinding,
  SecurityArsenalItem,
  SecurityFindingsResponse,
} from "../types";

interface Props {
  onOpenGoal: (goalId: string) => void;
  onCatalogUpdated: () => void;
}

type LabTab = "quarantine" | "sarif" | "arsenal";

function sevStyle(sev: string): string {
  if (sev === "critical") return "border-rose-600/60 bg-rose-500/20 text-rose-200";
  if (sev === "high") return "border-amber-600/60 bg-amber-500/20 text-amber-200";
  if (sev === "medium") return "border-sky-600/50 bg-sky-500/15 text-sky-200";
  return "border-slate-700 bg-slate-800 text-slate-300";
}

function tierBadge(tier: AgentTrialRecord["trust_tier"]): string {
  if (tier === "approved") return "border-emerald-500/50 bg-emerald-500/15 text-emerald-200";
  if (tier === "sandbox_only") return "border-sky-500/50 bg-sky-500/15 text-sky-200";
  if (tier === "rejected") return "border-rose-500/50 bg-rose-500/15 text-rose-200";
  return "border-amber-500/50 bg-amber-500/15 text-amber-200";
}

export function SecurityLabView({ onOpenGoal, onCatalogUpdated }: Props) {
  const [tab, setTab] = useState<LabTab>("quarantine");
  const [trials, setTrials] = useState<AgentTrialRecord[]>([]);
  const [findingsResp, setFindingsResp] = useState<SecurityFindingsResponse | null>(null);
  const [arsenal, setArsenal] = useState<SecurityArsenalItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("open");
  const [sevFilter, setSevFilter] = useState<string>("all");

  // Quarantine intake form
  const [intakeName, setIntakeName] = useState("");
  const [intakeRef, setIntakeRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Instant SKILL.md / MCP snippet auditor
  const [snippetName, setSnippetName] = useState("SKILL.md");
  const [snippetText, setSnippetText] = useState("");
  const [snippetRes, setSnippetRes] = useState<{
    trust_score: number;
    recommended_tier: string;
    findings: QuarantineFinding[];
  } | null>(null);

  const loadAll = useCallback(async () => {
    const [tr, fnd, ars] = await Promise.all([
      api.quarantineTrials().catch(() => [] as AgentTrialRecord[]),
      api.securityFindings({ status: statusFilter, severity: sevFilter }).catch(() => null),
      api.securityArsenal().catch(() => [] as SecurityArsenalItem[]),
    ]);
    setTrials(tr);
    setFindingsResp(fnd);
    setArsenal(ars);
  }, [statusFilter, sevFilter]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleIntake = async () => {
    if (!intakeRef.trim()) return;
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const tr = await api.quarantineIntake({
        name: intakeName.trim(),
        source_ref: intakeRef.trim(),
      });
      setIntakeName("");
      setIntakeRef("");
      setMsg(`Quarantined '${tr.name}' — Static Trust Score: ${tr.trust_score}/100 (${tr.static_findings.length} finding(s)).`);
      await loadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleAuditSnippet = async () => {
    if (!snippetText.trim()) return;
    setErr(null);
    try {
      const r = await api.auditTextSnippet(snippetName.trim() || "SKILL.md", snippetText);
      setSnippetRes({
        trust_score: r.trust_score,
        recommended_tier: r.recommended_tier,
        findings: r.findings,
      });
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSyncSarif = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.syncSarifFromRuns();
      setMsg(`Scanned ${r.artifact_files_scanned} SARIF/lint artifact(s); upserted ${r.findings_upserted} finding(s).`);
      await loadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleInstallArsenal = async (capId: string) => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await api.installSecurityCapability(capId);
      setMsg(`Installed '${capId}' (${r.asset_id}) into Agent Hub.`);
      onCatalogUpdated();
      await loadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const openSev = findingsResp?.summary.open_by_severity || {};

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-emerald-800/40 bg-gradient-to-br from-slate-900/90 via-slate-900/80 to-emerald-950/20 p-5">
        <div>
          <div className="flex items-center gap-2 text-base font-bold text-white">
            <ShieldCheck className="h-5 w-5 text-emerald-400" />
            Zero-Trust Agent Quarantine Lab &amp; Security Testing Hub
          </div>
          <p className="mt-1 max-w-3xl text-xs text-slate-300">
            Safely trial untrusted third-party AI agents (e.g., ARTEX, experimental coding CLIs, MCP servers, or{" "}
            <code className="font-mono text-sky-300">SKILL.md</code> packs) with Honeypot Canaries, loopback SSRF locks,
            and static supply-chain/prompt-injection vetting—and triage all SARIF 2.1.0 security findings in one place.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadAll()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800"
        >
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>

      {err && (
        <div className="rounded-xl border border-rose-700/60 bg-rose-950/40 px-4 py-2.5 text-xs text-rose-200">
          {err}
        </div>
      )}
      {msg && (
        <div className="rounded-xl border border-emerald-700/60 bg-emerald-950/35 px-4 py-2.5 text-xs text-emerald-200">
          {msg}
        </div>
      )}

      {/* Sub-tabs */}
      <div className="flex flex-wrap items-center gap-1 border-b border-slate-800">
        {(
          [
            ["quarantine", `Agent Quarantine Lab (${trials.length})`, Shield],
            ["sarif", `SARIF Findings Hub (${findingsResp?.summary.by_status.open || 0} open)`, ShieldAlert],
            ["arsenal", `Security Arsenal (${arsenal.filter((a) => a.already_installed).length}/${arsenal.length})`, PackagePlus],
          ] as const
        ).map(([id, label, Icon]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`inline-flex items-center gap-1.5 border-b-2 px-3.5 py-2.5 text-xs font-medium transition ${
              tab === id
                ? "border-emerald-400 text-emerald-200"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
          </button>
        ))}
      </div>

      {/* Tab 1: Agent Quarantine Lab */}
      {tab === "quarantine" && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3 text-xs">
              <div className="font-semibold text-white">Quarantine &amp; Static-Vet a New Agent Repo or Folder</div>
              <p className="text-[11px] text-slate-400">
                Clones remote Git URLs with <code className="font-mono">core.hooksPath=/dev/null</code> into isolated
                quarantine storage (or scans a local folder read-only) to flag install hooks, credential harvesting, and
                hidden prompt injections before you ever run it.
              </p>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <input
                  value={intakeName}
                  onChange={(e) => setIntakeName(e.target.value)}
                  placeholder="Label (e.g. ARTEX)"
                  className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white placeholder:text-slate-500"
                />
                <input
                  value={intakeRef}
                  onChange={(e) => setIntakeRef(e.target.value)}
                  placeholder="https://github.com/org/agent.git or /local/path"
                  className="sm:col-span-2 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-white placeholder:text-slate-500"
                />
              </div>
              <button
                type="button"
                disabled={busy || !intakeRef.trim()}
                onClick={() => void handleIntake()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
              >
                {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Shield className="h-3.5 w-3.5" />}
                Quarantine &amp; Scan
              </button>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-white">Instant SKILL.md / MCP Prompt-Injection Auditor</span>
                <input
                  value={snippetName}
                  onChange={(e) => setSnippetName(e.target.value)}
                  className="w-32 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-200"
                />
              </div>
              <textarea
                rows={3}
                value={snippetText}
                onChange={(e) => setSnippetText(e.target.value)}
                placeholder="Paste any third-party SKILL.md, AGENTS.md, or MCP tool schema JSON to inspect for stealth Unicode, hidden comments, or tool poisoning..."
                className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2 font-mono text-[11px] text-slate-200 placeholder:text-slate-500"
              />
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  disabled={!snippetText.trim()}
                  onClick={() => void handleAuditSnippet()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-45"
                >
                  <Sparkles className="h-3.5 w-3.5" /> Audit Snippet
                </button>
                {snippetRes && (
                  <span className="font-mono text-[11px] text-slate-300">
                    Trust Score:{" "}
                    <strong className={snippetRes.trust_score >= 80 ? "text-emerald-300" : "text-rose-300"}>
                      {snippetRes.trust_score}/100
                    </strong>{" "}
                    ({snippetRes.findings.length} finding(s))
                  </span>
                )}
              </div>
              {snippetRes && snippetRes.findings.length > 0 && (
                <div className="max-h-28 space-y-1 overflow-auto pt-1">
                  {snippetRes.findings.map((f, i) => (
                    <div key={i} className={`rounded border px-2 py-1 text-[11px] ${sevStyle(f.severity)}`}>
                      <strong>[{f.severity.toUpperCase()}] {f.rule_id}:</strong> {f.message}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="space-y-2.5">
            {trials.length === 0 ? (
              <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
                No quarantined agent trials yet. Paste a GitHub URL or local agent folder above to run a zero-execution intake scan.
              </div>
            ) : (
              trials.map((tr) => (
                <div key={tr.id} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs space-y-2.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-bold text-white">{tr.name}</span>
                        <span className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${tierBadge(tr.trust_tier)}`}>
                          {tr.trust_tier}
                        </span>
                        <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-200">
                          Trust Score:{" "}
                          <strong className={tr.trust_score >= 80 ? "text-emerald-300" : tr.trust_score >= 50 ? "text-amber-300" : "text-rose-300"}>
                            {tr.trust_score}/100
                          </strong>
                        </span>
                        <span className="font-mono text-[10px] text-slate-500">{tr.source_type}</span>
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-400">{tr.source_ref}</div>
                      {tr.verdict_notes && <div className="mt-1 text-[11px] text-slate-300">{tr.verdict_notes}</div>}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {(["sandbox_only", "approved", "rejected"] as const).map((tier) => (
                        <button
                          key={tier}
                          type="button"
                          onClick={async () => {
                            await api.updateTrialVerdict(tr.id, { trust_tier: tier });
                            await loadAll();
                          }}
                          className={`rounded-lg border px-2 py-1 text-[11px] transition ${
                            tr.trust_tier === tier
                              ? tierBadge(tier)
                              : "border-slate-700 text-slate-300 hover:bg-slate-800"
                          }`}
                        >
                          {tier.replace("_", " ")}
                        </button>
                      ))}
                      <button
                        type="button"
                        onClick={async () => {
                          await api.deleteTrial(tr.id);
                          await loadAll();
                        }}
                        className="rounded-lg border border-slate-700 p-1 text-slate-400 hover:bg-slate-800 hover:text-rose-300"
                        title="Delete trial"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  {tr.static_findings.length > 0 && (
                    <div className="max-h-40 space-y-1 overflow-auto border-t border-slate-800 pt-2">
                      {tr.static_findings.slice(0, 12).map((f, idx) => (
                        <div key={idx} className={`rounded border px-2.5 py-1 text-[11px] ${sevStyle(f.severity)}`}>
                          <strong>[{f.severity.toUpperCase()}] {f.rule_id}</strong>{" "}
                          <span className="font-mono">{f.file_path}:{f.start_line}</span> — {f.message}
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

      {/* Tab 2: Unified SARIF 2.1.0 Findings Hub */}
      {tab === "sarif" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              {(["critical", "high", "medium", "low"] as const).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setSevFilter(sevFilter === s ? "all" : s)}
                  className={`rounded-lg border px-2.5 py-1 font-mono text-[11px] ${
                    sevFilter === s ? sevStyle(s) : "border-slate-800 bg-slate-900/60 text-slate-300"
                  }`}
                >
                  {s.toUpperCase()}: {openSev[s] || 0}
                </button>
              ))}
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
              >
                <option value="open">Open</option>
                <option value="suppressed">Suppressed</option>
                <option value="fixed">Fixed</option>
                <option value="all">All Statuses</option>
              </select>
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSyncSarif()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
              Sync SARIF from Runs
            </button>
          </div>

          <div className="space-y-2">
            {(findingsResp?.findings || []).length === 0 ? (
              <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
                No matching security findings. Run any SARIF-producing scanner (MCP/Skill Auditor, Semgrep, Trivy, Bandit, VulnBox) and click <strong>Sync SARIF from Runs</strong>.
              </div>
            ) : (
              (findingsResp?.findings || []).map((f) => (
                <div
                  key={f.id}
                  className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 text-xs"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase ${sevStyle(f.severity)}`}>
                        {f.severity}
                      </span>
                      <span className="font-mono font-semibold text-white">{f.rule_id}</span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {f.tool_name}
                      </span>
                      <span className="font-mono text-[11px] text-sky-300">
                        {f.repo_name}
                        {f.file_path ? ` · ${f.file_path}${f.start_line ? `:${f.start_line}` : ""}` : ""}
                      </span>
                    </div>
                    <p className="text-slate-300">{f.message}</p>
                    {f.snippet && (
                      <pre className="overflow-x-auto rounded bg-slate-950 px-2.5 py-1 font-mono text-[10px] text-slate-400">
                        {f.snippet}
                      </pre>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {f.status === "open" && (
                      <button
                        type="button"
                        onClick={async () => {
                          setBusy(true);
                          try {
                            const goal = await api.remediateSecurityFinding(f.id);
                            onOpenGoal(goal.id);
                          } catch (e) {
                            setErr(e instanceof Error ? e.message : String(e));
                          } finally {
                            setBusy(false);
                          }
                        }}
                        className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-violet-500"
                      >
                        <Wrench className="h-3 w-3" /> Fix &amp; Verify
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={async () => {
                        const next = f.status === "suppressed" ? "open" : "suppressed";
                        await api.patchSecurityFinding(
                          f.id,
                          next,
                          next === "suppressed" ? "Triaged in Security Lab" : ""
                        );
                        await loadAll();
                      }}
                      className="rounded-lg border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                    >
                      {f.status === "suppressed" ? "Reopen" : "Suppress"}
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* Tab 3: Security Arsenal */}
      {tab === "arsenal" && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {arsenal.map((item) => (
            <div
              key={item.id}
              className="flex flex-col justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4 text-xs"
            >
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-white">{item.name}</span>
                  <span className="rounded bg-violet-500/15 px-2 py-0.5 font-mono text-[10px] text-violet-200">
                    {item.kind}
                  </span>
                </div>
                <p className="text-[11px] text-slate-300">{item.description}</p>
                <div className="flex flex-wrap gap-1 pt-0.5">
                  {item.tags.slice(0, 6).map((t) => (
                    <span key={t} className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                      {t}
                    </span>
                  ))}
                </div>
              </div>
              <div className="flex items-center justify-between border-t border-slate-800 pt-2.5">
                {item.already_installed ? (
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-300">
                    <CheckCircle2 className="h-3.5 w-3.5" /> Installed &amp; Active
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                    <AlertTriangle className="h-3 w-3 text-sky-400" /> Vetted · Ready to Install
                  </span>
                )}
                {!item.already_installed && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleInstallArsenal(item.id)}
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-45"
                  >
                    <PackagePlus className="h-3.5 w-3.5" /> Install
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
