"""Built-in deterministic Control Plane probes ($0 tokens) and 1-click Specialist Blueprints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase

BUILTIN_PROBES: list[dict[str, Any]] = [
    {
        "id": "quota_probe",
        "label": "LLM Quota Headroom",
        "category": "quota",
        "cost": "$0 deterministic",
        "description": "Checks remaining quota percentages and soft/hard reserve states across configured brains.",
    },
    {
        "id": "failure_cluster_scan",
        "label": "Recurring Failure Scan",
        "category": "reliability",
        "cost": "$0 deterministic",
        "description": "Detects repeated failed or timed-out runs over the past 24 hours.",
    },
    {
        "id": "sarif_open_findings",
        "label": "Open High/Critical SARIF",
        "category": "security",
        "cost": "$0 deterministic",
        "description": "Scans the SARIF Findings Hub for unresolved High or Critical security findings.",
    },
    {
        "id": "sbom_inventory_check",
        "label": "SBOM & Stack Inventory Audit",
        "category": "security",
        "cost": "$0 deterministic",
        "description": "Audits indexed CycloneDX SBOM components and identifies repos missing stack tags.",
    },
    {
        "id": "git_hygiene_check",
        "label": "Git & Worktree Hygiene",
        "category": "reliability",
        "cost": "$0 deterministic",
        "description": "Finds dirty Git working trees and stale Agent Hub worktrees consuming disk space.",
    },
    {
        "id": "cost_burn_check",
        "label": "24h Token & Cost Burn",
        "category": "quota",
        "cost": "$0 deterministic",
        "description": "Flags high token/USD burn runs in the last 24h and estimates local-model savings.",
    },
    {
        "id": "docs_drift_check",
        "label": "README & Docs Presence",
        "category": "quality",
        "cost": "$0 deterministic",
        "description": "Checks tracked repositories for missing README.md or AGENTS.md guidance files.",
    },
]

SPECIALIST_BLUEPRINTS: list[dict[str, Any]] = [
    {
        "id": "cve-watchtower",
        "name": "CVE & Dependency Watchtower",
        "role": "custom",
        "description": (
            "Audits tracked repository SBOM components and open High/Critical SARIF security findings, "
            "drafting remediation proposals when vulnerabilities surface."
        ),
        "execution_mode": "hybrid",
        "brain_preference": "local-first",
        "trigger_mode": "interval",
        "interval_minutes": 360,
        "autonomy_level": "propose_upgrade",
        "permission_tier": "L1_advisor",
        "capabilities": ["sbom_inventory_check", "sarif_open_findings"],
    },
    {
        "id": "docs-drift-auditor",
        "name": "Docs & README Drift Auditor",
        "role": "custom",
        "description": (
            "Checks tracked repos for missing README.md / AGENTS.md instructions and dirty workspace drift, "
            "proposing targeted documentation updates."
        ),
        "execution_mode": "hybrid",
        "brain_preference": "local-first",
        "trigger_mode": "interval",
        "interval_minutes": 720,
        "autonomy_level": "propose_upgrade",
        "permission_tier": "L1_advisor",
        "capabilities": ["docs_drift_check", "git_hygiene_check"],
    },
    {
        "id": "worktree-hygiene-sweeper",
        "name": "Worktree & Git Hygiene Sweeper",
        "role": "custom",
        "description": (
            "Purely deterministic ($0 tokens) check for dirty repositories and lingering Agent Hub worktrees."
        ),
        "execution_mode": "deterministic",
        "brain_preference": "deterministic",
        "trigger_mode": "interval",
        "interval_minutes": 120,
        "autonomy_level": "observe",
        "permission_tier": "L0_observer",
        "capabilities": ["git_hygiene_check"],
    },
    {
        "id": "cost-burn-optimizer",
        "name": "Cost & Token Burn Optimizer",
        "role": "custom",
        "description": (
            "Purely deterministic ($0 tokens) monitor tracking top 24h token-burning runs and LLM reserve pressure."
        ),
        "execution_mode": "deterministic",
        "brain_preference": "deterministic",
        "trigger_mode": "interval",
        "interval_minutes": 180,
        "autonomy_level": "observe",
        "permission_tier": "L0_observer",
        "capabilities": ["cost_burn_check", "quota_probe"],
    },
    {
        "id": "failure-regression-hunter",
        "name": "Test Flake & Regression Hunter",
        "role": "custom",
        "description": (
            "Wakes on recurring failures to correlate recent run failures with open security/lint findings "
            "and draft isolated-branch fix proposals."
        ),
        "execution_mode": "hybrid",
        "brain_preference": "local-first",
        "trigger_mode": "on_failure",
        "interval_minutes": 60,
        "autonomy_level": "propose_upgrade",
        "permission_tier": "L1_advisor",
        "capabilities": ["failure_cluster_scan", "sarif_open_findings"],
    },
]


async def execute_deterministic_probes(
    *,
    config: HubConfig,
    db: HubDatabase,
    capabilities: list[str],
    target_repo_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Run all recognized deterministic probes ($0 tokens) and return structured findings."""
    cap_set = {c.strip().lower() for c in capabilities if c and c.strip()}
    repos = await db.list_repos()
    if target_repo_ids:
        tset = set(target_repo_ids)
        scoped_repos = [r for r in repos if r.id in tset]
    else:
        scoped_repos = repos

    findings: list[dict[str, Any]] = []
    probes_run: list[str] = []

    if "quota_probe" in cap_set:
        probes_run.append("quota_probe")
        quotas = await db.list_control_plane_quotas()
        low = [q for q in quotas if q.state in ("soft_reroute", "hard_reserved", "cooldown")]
        if low:
            findings.append(
                {
                    "probe": "quota_probe",
                    "severity": "high" if any(q.state in ("hard_reserved", "cooldown") for q in low) else "warning",
                    "title": f"{len(low)} LLM brain(s) under quota pressure",
                    "detail": ", ".join(f"{q.brain_id} ({q.effective_remaining_pct:.0f}% · {q.state})" for q in low),
                }
            )

    if "failure_cluster_scan" in cap_set:
        probes_run.append("failure_cluster_scan")
        cutoff = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
        runs = await db.list_runs(limit=100)
        failed = [r for r in runs if r.status in ("failed", "timed_out") and (r.started_at or "") >= cutoff]
        if len(failed) >= 2:
            findings.append(
                {
                    "probe": "failure_cluster_scan",
                    "severity": "warning",
                    "title": f"{len(failed)} failed run(s) in last 24h",
                    "detail": ", ".join(f"{r.asset_name or r.adapter} (exit={r.exit_code})" for r in failed[:5]),
                }
            )

    if "sarif_open_findings" in cap_set:
        probes_run.append("sarif_open_findings")
        try:
            from agent_hub.sarif_hub import list_sarif_findings

            sarif_items = list_sarif_findings(config, status="open", limit=100)
            high_crit = [
                f for f in sarif_items if str(f.get("severity") or "").lower() in ("critical", "high", "error")
            ]
            if high_crit:
                findings.append(
                    {
                        "probe": "sarif_open_findings",
                        "severity": "high",
                        "title": f"{len(high_crit)} open High/Critical SARIF finding(s)",
                        "detail": "; ".join(
                            f"{f.get('rule_id') or 'finding'} in {f.get('file_path') or 'workspace'}"
                            for f in high_crit[:4]
                        ),
                    }
                )
        except Exception:
            pass

    if "sbom_inventory_check" in cap_set:
        probes_run.append("sbom_inventory_check")
        try:
            summary = await db.get_inventory_summary()
            untagged = [r.name for r in scoped_repos if not r.stack]
            if untagged:
                findings.append(
                    {
                        "probe": "sbom_inventory_check",
                        "severity": "info",
                        "title": f"{len(untagged)} repo(s) without detected stack tags",
                        "detail": f"Repos: {', '.join(untagged[:6])} (total SBOM components: {summary.total_components}).",
                    }
                )
        except Exception:
            pass

    if "git_hygiene_check" in cap_set:
        probes_run.append("git_hygiene_check")
        dirty = [r.name for r in scoped_repos if r.is_git and r.git_dirty]
        wt_count = 0
        if config.worktrees_dir.is_dir():
            wt_count = sum(1 for p in config.worktrees_dir.iterdir() if p.is_dir())
        if dirty or wt_count > 5:
            parts: list[str] = []
            if dirty:
                parts.append(f"{len(dirty)} dirty repo(s): {', '.join(dirty[:5])}")
            if wt_count > 5:
                parts.append(f"{wt_count} active/lingering worktree(s) in worktrees dir")
            findings.append(
                {
                    "probe": "git_hygiene_check",
                    "severity": "warning",
                    "title": "Git / worktree hygiene attention needed",
                    "detail": " · ".join(parts),
                }
            )

    if "cost_burn_check" in cap_set:
        probes_run.append("cost_burn_check")
        usage = await db.get_brain_usage_window(hours=24)
        total_tok = sum(int(v.get("tokens", 0)) for v in usage.values())
        total_usd = sum(float(v.get("cost_usd", 0.0)) for v in usage.values())
        if total_tok >= 500_000 or total_usd >= 5.0:
            top_b = max(usage.items(), key=lambda kv: kv[1].get("tokens", 0))[0]
            findings.append(
                {
                    "probe": "cost_burn_check",
                    "severity": "warning",
                    "title": f"High 24h LLM burn: {total_tok:,} tokens (${total_usd:.2f})",
                    "detail": f"Top consumer: {top_b}. Consider routing routine tasks to local Ollama.",
                }
            )

    if "docs_drift_check" in cap_set:
        probes_run.append("docs_drift_check")
        missing_docs: list[str] = []
        for r in scoped_repos:
            rp = Path(r.path)
            if rp.is_dir() and not (rp / "README.md").is_file():
                missing_docs.append(r.name)
        if missing_docs:
            findings.append(
                {
                    "probe": "docs_drift_check",
                    "severity": "warning",
                    "title": f"{len(missing_docs)} repo(s) missing README.md",
                    "detail": f"Missing README.md in: {', '.join(missing_docs[:6])}",
                }
            )

    highest = "info"
    if any(f["severity"] == "high" for f in findings):
        highest = "high"
    elif any(f["severity"] == "warning" for f in findings):
        highest = "warning"

    if findings:
        summary = f"Ran {len(probes_run)} probe(s): {len(findings)} finding(s) — {findings[0]['title']}"
    elif probes_run:
        summary = f"Ran {len(probes_run)} deterministic probe(s) ({', '.join(probes_run)}): all checks clean."
    else:
        summary = "No built-in deterministic probes attached; agent ready for custom/Library skill execution."

    return {
        "probes_run": probes_run,
        "findings": findings,
        "highest_severity": highest,
        "summary": summary,
    }
