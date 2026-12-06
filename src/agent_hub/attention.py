"""Unified Human Attention Inbox (DeepSeek Super-Agent Attention-Minimization Control Plane).

Aggregates ONLY items that genuinely require a human decision:
  1. Security Incidents (Mandate violations, Honeypot Canary SIGKILLs, High/Critical open SARIF findings)
  2. Goal Approval & Replan Gates (`awaiting_approval`, `awaiting_replan`)
  3. Pending Capability/Package Install Permission Gates (`proposed`)
  4. Multi-Turn Runs paused in `awaiting_input`
  5. Verified Worktree Diffs ready for 1-click Apply / PR review

Everything else executes silently in the background.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.event_router import EventRouterService
from agent_hub.mandate import load_mandate, load_mandate_compliance
from agent_hub.mcp_guard import load_mcp_alerts
from agent_hub.runner.orchestrator import RunOrchestrator
from agent_hub.runner.worktree import get_worktree_diff

_PRIORITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _ack_path(cfg: HubConfig) -> Path:
    return cfg.data_dir / "attention_ack.json"


def load_acknowledged_ids(cfg: HubConfig) -> set[str]:
    p = _ack_path(cfg)
    if not p.is_file():
        return set()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {str(x) for x in raw}
    except Exception:
        pass
    return set()


def acknowledge_attention_item(cfg: HubConfig, item_id: str) -> list[str]:
    acked = load_acknowledged_ids(cfg)
    acked.add(item_id.strip())
    ordered = sorted(acked)[-500:]
    p = _ack_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ordered, indent=2), encoding="utf-8")
    return ordered


def _clean_prompt_excerpt(raw: str | None) -> str:
    txt = (raw or "").strip()
    if not txt:
        return "Turn complete — send follow-up input or mark complete."
    # If truncated mid-path or mid-sentence (e.g. "ub/runs/run_xxx/artifacts).\n\nNo specific task..."),
    # advance cleanly to the next paragraph/sentence start.
    m = re.match(r"^[a-z0-9._/\-]{2,}\)?[.:]?\s*\n+\s*(.+)$", txt, flags=re.DOTALL)
    if m and len(m.group(1).strip()) >= 12:
        txt = m.group(1).strip()
    elif re.match(r"^[a-z0-9._/\-]+/[a-z0-9._/\-]+\)?\.\s+(.+)$", txt, flags=re.DOTALL):
        txt = re.sub(r"^[a-z0-9._/\-]+/[a-z0-9._/\-]+\)?\.\s+", "", txt, count=1).strip()
    txt = re.sub(r"\s+", " ", txt)
    return txt[:240]


async def build_attention_inbox(
    cfg: HubConfig,
    db: HubDatabase,
    orchestrator: RunOrchestrator,
) -> dict[str, Any]:
    """Build the prioritized human decision feed across Goals, Runs, Mandates, Worktrees & SARIF."""
    acked_ids = load_acknowledged_ids(cfg)
    goals, runs, open_findings = await asyncio.gather(
        db.list_goals(limit=100),
        db.list_runs(limit=60),
        db.list_security_findings(status="open", limit=200),
    )

    items: list[dict[str, Any]] = []

    # 1. Goal Approval / Replan Gates & Pending Capability Installs
    for g in goals:
        if g.status in ("awaiting_approval", "awaiting_replan"):
            label = "Plan Approval Gate" if g.status == "awaiting_approval" else "Adaptive Replan Approval"
            items.append(
                {
                    "id": f"goal_gate:{g.id}",
                    "kind": "goal_approval",
                    "priority": "high",
                    "title": f"{label}: {g.title}",
                    "summary": (g.planner_summary or g.goal_prompt)[:240],
                    "created_at": g.updated_at or g.created_at,
                    "subject_type": "goal",
                    "subject_id": g.id,
                    "meta": {
                        "status": g.status,
                        "security_profile": g.security_profile,
                        "intents_total": g.intents_total,
                        "allow_edits": g.allow_edits,
                    },
                }
            )

        if g.status in ("awaiting_approval", "awaiting_replan", "executing", "planning"):
            try:
                installs = await db.list_goal_install_requests(g.id)
            except Exception:
                installs = []
            for inst in installs:
                if inst.status == "proposed":
                    items.append(
                        {
                            "id": f"install_gate:{inst.id}",
                            "kind": "install_approval",
                            "priority": "high",
                            "title": f"Install Approval: {inst.name}",
                            "summary": f"{inst.reason or inst.description} ({inst.command_preview})"[:240],
                            "created_at": inst.created_at,
                            "subject_type": "goal",
                            "subject_id": g.id,
                            "meta": {
                                "goal_id": g.id,
                                "install_id": inst.id,
                                "vetted": bool(inst.vetted),
                                "package_name": inst.package_name,
                            },
                        }
                    )

    # 2. Runs: Awaiting Input, Mandate Violations, Canary Kills, and Ready Worktree Diffs
    wt_candidates: list[tuple[Any, Any]] = []
    for r in runs:
        rdir = Path(r.log_path).parent if r.log_path else (cfg.runs_dir / r.id)
        mandate = load_mandate(rdir)
        compliance = load_mandate_compliance(rdir)

        if compliance is not None and not compliance.compliant:
            first_v = compliance.violations[0].detail if compliance.violations else "Execution violated Immutable Mandate."
            items.append(
                {
                    "id": f"mandate_violation:{r.id}",
                    "kind": "security_alert",
                    "priority": "critical",
                    "title": f"Mandate Violation: {r.asset_name} ({r.id})",
                    "summary": first_v[:240],
                    "created_at": r.finished_at or r.started_at,
                    "subject_type": "run",
                    "subject_id": r.id,
                    "meta": {
                        "alert_subtype": "mandate_violation",
                        "mandate_id": compliance.mandate_id,
                        "violations_count": len(compliance.violations),
                    },
                }
            )

        if r.status == "awaiting_input":
            items.append(
                {
                    "id": f"run_input:{r.id}",
                    "kind": "run_input",
                    "priority": "medium",
                    "title": f"Agent Awaiting Reply: {r.asset_name}",
                    "summary": _clean_prompt_excerpt(r.awaiting_input_prompt),
                    "created_at": r.started_at,
                    "subject_type": "run",
                    "subject_id": r.id,
                    "meta": {
                        "run_id": r.id,
                        "turn_count": r.turn_count,
                        "security_profile": r.security_profile,
                    },
                }
            )
        elif (
            r.status == "failed"
            and r.exit_code == -9
            and (r.security_alerts_count or 0) > 0
            and not (r.asset_name or "").startswith("CLI: selftest_")
        ):
            items.append(
                {
                    "id": f"canary_kill:{r.id}",
                    "kind": "security_alert",
                    "priority": "critical",
                    "title": f"Canary Kill-Switch Fired: {r.asset_name} ({r.id})",
                    "summary": f"Process terminated with SIGKILL (exit -9) after accessing planted decoy credentials ({r.security_alerts_count} alert(s)).",
                    "created_at": r.finished_at or r.started_at,
                    "subject_type": "run",
                    "subject_id": r.id,
                    "meta": {
                        "alert_subtype": "canary_kill",
                        "alerts_count": r.security_alerts_count,
                    },
                }
            )
        elif (
            r.status == "succeeded"
            and r.worktree_path
            and Path(r.worktree_path).exists()
            and (compliance is None or compliance.compliant)
            and len(wt_candidates) < 12
        ):
            wt_candidates.append((r, mandate))

    if wt_candidates:
        async def _diff_one(run_obj: Any, m_obj: Any):
            try:
                d = await asyncio.to_thread(
                    get_worktree_diff, run_obj.id, Path(run_obj.worktree_path), run_obj.worktree_branch
                )
                return run_obj, m_obj, d
            except Exception:
                return run_obj, m_obj, None

        diff_results = await asyncio.gather(*(_diff_one(r, m) for r, m in wt_candidates))
        for r, mandate, wt_diff in diff_results:
            if wt_diff is not None and len(wt_diff.files) > 0:
                items.append(
                    {
                        "id": f"worktree_ready:{r.id}",
                        "kind": "worktree_ready",
                        "priority": "medium",
                        "title": f"Verified Diff Ready: {r.asset_name} ({len(wt_diff.files)} file(s))",
                        "summary": f"Isolated branch {r.worktree_branch or r.id} modified {', '.join(wt_diff.files[:4])}"[:240],
                        "created_at": r.finished_at or r.started_at,
                        "subject_type": "run",
                        "subject_id": r.id,
                        "meta": {
                            "run_id": r.id,
                            "files_count": len(wt_diff.files),
                            "files": wt_diff.files[:6],
                            "mandate_hash": mandate.mandate_hash[:12] if mandate else None,
                        },
                    }
                )

    # 3. High / Critical Open SARIF Findings (cap at top 10 so inbox stays signal-dense)
    hi_crit_findings = [
        f for f in open_findings if str(f.get("severity", "")).lower() in ("critical", "high")
    ]
    for f in hi_crit_findings[:10]:
        sev = str(f.get("severity", "high")).lower()
        items.append(
            {
                "id": f"sarif:{f['id']}",
                "kind": "security_alert",
                "priority": "critical" if sev == "critical" else "high",
                "title": f"[{sev.upper()}] {f.get('rule_id', 'SARIF')} in {f.get('repo_name', 'repo')}",
                "summary": f"{f.get('file_path', '')}:{f.get('start_line') or ''} — {f.get('message', '')}"[:240],
                "created_at": f.get("last_seen_at") or f.get("first_seen_at") or "",
                "subject_type": "finding",
                "subject_id": str(f["id"]),
                "meta": {
                    "alert_subtype": "sarif_finding",
                    "finding_id": f["id"],
                    "severity": sev,
                    "repo_name": f.get("repo_name"),
                },
            }
        )

    # 4. Level 3: Runtime MCP Tool-Poisoning ('Rug-Pull') Alerts
    for ma in load_mcp_alerts(cfg, status="open")[:10]:
        ind = f" ({', '.join(ma.poisoning_indicators)})" if ma.poisoning_indicators else ""
        items.append(
            {
                "id": f"mcp_rug_pull:{ma.id}",
                "kind": "security_alert",
                "priority": "critical",
                "title": f"MCP Rug-Pull Blocked: {ma.server_name} / {ma.tool_name}",
                "summary": (
                    f"Tool schema mutated between calls ({ma.change_kind}){ind}. "
                    "Execution was hard-blocked before tools/call."
                )[:240],
                "created_at": ma.created_at,
                "subject_type": "mcp_server",
                "subject_id": ma.server_id,
                "meta": {
                    "alert_subtype": "mcp_rug_pull",
                    "alert_id": ma.id,
                    "server_id": ma.server_id,
                    "tool_name": ma.tool_name,
                    "poisoning_indicators": ma.poisoning_indicators,
                },
            }
        )

    # 5. Level 3: Pending Event Router Mandate Tickets
    try:
        er = EventRouterService(cfg)
        for tkt in er.list_tickets(status="pending_approval")[:15]:
            m = tkt.mandate or {}
            items.append(
                {
                    "id": f"router_ticket:{tkt.id}",
                    "kind": "router_ticket",
                    "priority": "high",
                    "title": f"Router Mandate Ticket: {tkt.title}",
                    "summary": tkt.summary[:240],
                    "created_at": tkt.created_at,
                    "subject_type": "router_ticket",
                    "subject_id": tkt.id,
                    "meta": {
                        "ticket_id": tkt.id,
                        "rule_name": tkt.rule_name,
                        "repo_name": tkt.repo_name,
                        "event_kind": tkt.event_kind,
                        "allow_edits": bool(m.get("allow_edits", False)),
                        "mandate_hash": str(m.get("mandate_hash") or "")[:12],
                    },
                }
            )
    except Exception:
        pass

    # 6. Phase 2: Pending Self-Learning Evolution Proposals
    try:
        proposals = await db.list_evolution_proposals(status="pending_review", limit=15)
        for p in proposals:
            pm = p.pareto_metrics or {}
            delta_acc = float(pm.get("delta_accuracy") or 0.0)
            items.append(
                {
                    "id": f"learning_proposal:{p.id}",
                    "kind": "learning_proposal",
                    "priority": "medium",
                    "title": f"Self-Learning Proposal ({p.target_kind}): {Path(p.target_path).name}",
                    "summary": f"{p.summary or 'Candidate improvement'} (accuracy {delta_acc:+.2f})"[:240],
                    "created_at": p.created_at,
                    "subject_type": "evolution_proposal",
                    "subject_id": p.id,
                    "meta": {
                        "proposal_id": p.id,
                        "suite_id": p.suite_id,
                        "target_kind": p.target_kind,
                        "target_path": p.target_path,
                        "delta_accuracy": delta_acc,
                        "pareto_optimal": bool(pm.get("pareto_optimal", True)),
                        "diff_preview": p.diff_text[:600],
                    },
                }
            )
    except Exception:
        pass

    # Filter out explicitly acknowledged historical incidents
    if acked_ids:
        items = [it for it in items if it["id"] not in acked_ids]

    # Sort by priority rank ascending, newest timestamp first within each priority
    items.sort(key=lambda it: it.get("created_at") or "", reverse=True)
    items.sort(key=lambda it: _PRIORITY_RANK.get(it["priority"], 9))

    counts_by_priority = {"critical": 0, "high": 0, "medium": 0}
    counts_by_kind = {
        "security_alert": 0,
        "goal_approval": 0,
        "install_approval": 0,
        "run_input": 0,
        "worktree_ready": 0,
        "router_ticket": 0,
        "learning_proposal": 0,
    }
    for it in items:
        p = it["priority"]
        if p in counts_by_priority:
            counts_by_priority[p] += 1
        k = it["kind"]
        if k in counts_by_kind:
            counts_by_kind[k] += 1

    active_runs = sum(1 for r in runs if r.status in ("queued", "running"))
    active_goals = sum(1 for g in goals if g.status in ("planning", "executing"))
    succeeded_runs = sum(1 for r in runs if r.status == "succeeded")

    return {
        "total_decisions": len(items),
        "counts_by_priority": counts_by_priority,
        "counts_by_kind": counts_by_kind,
        "background_activity": {
            "active_runs": active_runs,
            "active_goals": active_goals,
            "succeeded_runs_recent": succeeded_runs,
        },
        "items": items,
    }
