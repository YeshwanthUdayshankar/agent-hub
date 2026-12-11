"""Unified Human Attention Inbox (DeepSeek Super-Agent Attention-Minimization Control Plane).

Aggregates ONLY items that genuinely require a human decision and consolidates them by
owning Goal Campaign or Repo/Workspace Category so one noisy task never floods the inbox:
  1. Security Incidents (Mandate violations, Honeypot Canary SIGKILLs, High/Critical open SARIF findings, MCP Rug-Pulls)
  2. Goal Approval & Replan Gates (`awaiting_approval`, `awaiting_replan`) + Router Mandate Tickets
  3. Pending Capability/Package Install Permission Gates (`proposed`)
  4. Multi-Turn Runs paused in `awaiting_input` & Verified Worktree Diffs ready for 1-click Apply / PR review
  5. Self-Learning Evolution Proposals (`pending_review`)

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

_CATEGORY_LABELS = {
    "security": "Security Alerts",
    "approvals": "Approvals & Mandates",
    "agent_output": "Replies & Ready Diffs",
    "learning": "Evolution Proposals",
}

_KIND_SHORT_LABELS = {
    "security_alert": ("security alert", "security alerts"),
    "goal_approval": ("goal gate", "goal gates"),
    "install_approval": ("install gate", "install gates"),
    "router_ticket": ("Mandate ticket", "Mandate tickets"),
    "run_input": ("reply needed", "replies needed"),
    "worktree_ready": ("ready diff", "ready diffs"),
    "learning_proposal": ("learning proposal", "learning proposals"),
    "control_plane_upgrade": ("app upgrade", "app upgrades"),
}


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


def acknowledge_attention_items(cfg: HubConfig, item_ids: list[str]) -> list[str]:
    acked = load_acknowledged_ids(cfg)
    for item_id in item_ids:
        cleaned = str(item_id or "").strip()
        if cleaned:
            acked.add(cleaned)
    ordered = sorted(acked)[-500:]
    p = _ack_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ordered, indent=2), encoding="utf-8")
    return ordered


def acknowledge_attention_item(cfg: HubConfig, item_id: str) -> list[str]:
    return acknowledge_attention_items(cfg, [item_id])


def _clean_prompt_excerpt(raw: str | None) -> str:
    txt = (raw or "").strip()
    if not txt:
        return "Turn complete — send follow-up input or mark complete."
    m = re.match(r"^[a-z0-9._/\-]{2,}\)?[.:]?\s*\n+\s*(.+)$", txt, flags=re.DOTALL)
    if m and len(m.group(1).strip()) >= 12:
        txt = m.group(1).strip()
    elif re.match(r"^[a-z0-9._/\-]+/[a-z0-9._/\-]+\)?\.\s+(.+)$", txt, flags=re.DOTALL):
        txt = re.sub(r"^[a-z0-9._/\-]+/[a-z0-9._/\-]+\)?\.\s+", "", txt, count=1).strip()
    txt = re.sub(r"\s+", " ", txt)
    return txt[:240]


def _attach_grouping(
    item: dict[str, Any],
    *,
    category: str,
    goal_id: str | None,
    goals_by_id: dict[str, Any],
    repo_name: str | None,
    repos_by_id: dict[str, str],
) -> dict[str, Any]:
    goal_obj = goals_by_id.get(goal_id) if goal_id else None
    resolved_repo = (repo_name or "").strip() or None
    if not resolved_repo and goal_obj is not None and getattr(goal_obj, "target_repo_ids", None):
        for rid in goal_obj.target_repo_ids:
            if rid in repos_by_id:
                resolved_repo = repos_by_id[rid]
                break

    if goal_id:
        group_key = f"goal:{goal_id}"
        group_kind = "goal"
        goal_title = goal_obj.title if goal_obj is not None else f"Goal {goal_id}"
        group_title = f"Goal: {goal_title}"
    elif resolved_repo:
        group_key = f"repo:{resolved_repo}:{category}"
        group_kind = "repo"
        goal_title = None
        group_title = f"{resolved_repo} · {_CATEGORY_LABELS.get(category, category)}"
    else:
        group_key = f"system:{category}"
        group_kind = "system"
        goal_title = None
        group_title = f"Workspace · {_CATEGORY_LABELS.get(category, category)}"

    item["category"] = category
    item["group_key"] = group_key
    item["group_kind"] = group_kind
    item["group_title"] = group_title
    item["goal_id"] = goal_id
    item["goal_title"] = goal_title
    item["repo_name"] = resolved_repo
    return item


def _build_group_subtitle(g_items: list[dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    coalesced_extra = 0
    for it in g_items:
        k = it["kind"]
        counts[k] = counts.get(k, 0) + 1
        occ = int(it.get("meta", {}).get("occurrence_count") or 1)
        if occ > 1:
            coalesced_extra += occ - 1
    parts: list[str] = []
    for k, cnt in counts.items():
        singular, plural = _KIND_SHORT_LABELS.get(k, (k, f"{k}s"))
        parts.append(f"{cnt} {singular if cnt == 1 else plural}")
    if coalesced_extra > 0:
        parts.append(f"+{coalesced_extra} coalesced event(s)")
    return " · ".join(parts)


async def build_attention_inbox(
    cfg: HubConfig,
    db: HubDatabase,
    orchestrator: RunOrchestrator,
) -> dict[str, Any]:
    """Build the prioritized human decision feed consolidated by Goal Campaign and Category."""
    acked_ids = load_acknowledged_ids(cfg)
    goals, runs, open_findings, repos, run_to_goal = await asyncio.gather(
        db.list_goals(limit=100),
        db.list_runs(limit=60),
        db.list_security_findings(status="open", limit=200),
        db.list_repos(),
        db.map_runs_to_goals(),
    )

    goals_by_id = {g.id: g for g in goals}
    repos_by_id = {r.id: r.name for r in repos}

    # Load pending Event Router Mandate Tickets up front so SARIF findings already
    # covered by a pending Mandate Ticket do not double-render as two separate inbox cards.
    pending_tickets: list[Any] = []
    covered_finding_ids: set[str] = set()
    try:
        er = EventRouterService(cfg)
        pending_tickets = er.list_tickets(status="pending_approval")[:25]
        for tkt in pending_tickets:
            for fid in getattr(tkt, "finding_ids", []) or []:
                if fid:
                    covered_finding_ids.add(str(fid))
    except Exception:
        pending_tickets = []

    items: list[dict[str, Any]] = []

    # 1. Goal Approval / Replan Gates & Pending Capability Installs
    for g in goals:
        g_repo = None
        for rid in g.target_repo_ids:
            if rid in repos_by_id:
                g_repo = repos_by_id[rid]
                break

        if g.status in ("awaiting_approval", "awaiting_replan"):
            label = "Plan Approval Gate" if g.status == "awaiting_approval" else "Adaptive Replan Approval"
            items.append(
                _attach_grouping(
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
                    },
                    category="approvals",
                    goal_id=g.id,
                    goals_by_id=goals_by_id,
                    repo_name=g_repo,
                    repos_by_id=repos_by_id,
                )
            )

        if g.status in ("awaiting_approval", "awaiting_replan", "executing", "planning"):
            try:
                installs = await db.list_goal_install_requests(g.id)
            except Exception:
                installs = []
            for inst in installs:
                if inst.status == "proposed":
                    items.append(
                        _attach_grouping(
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
                            },
                            category="approvals",
                            goal_id=g.id,
                            goals_by_id=goals_by_id,
                            repo_name=g_repo,
                            repos_by_id=repos_by_id,
                        )
                    )

    # 2. Runs: Awaiting Input, Mandate Violations, Canary Kills, and Ready Worktree Diffs
    wt_candidates: list[tuple[Any, Any]] = []
    for r in runs:
        rdir = Path(r.log_path).parent if r.log_path else (cfg.runs_dir / r.id)
        mandate = load_mandate(rdir)
        compliance = load_mandate_compliance(rdir)
        r_goal_id = run_to_goal.get(r.id)
        r_repo = repos_by_id.get(r.target_repo_id) if r.target_repo_id else None

        if compliance is not None and not compliance.compliant:
            first_v = compliance.violations[0].detail if compliance.violations else "Execution violated Immutable Mandate."
            items.append(
                _attach_grouping(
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
                    },
                    category="security",
                    goal_id=r_goal_id,
                    goals_by_id=goals_by_id,
                    repo_name=r_repo,
                    repos_by_id=repos_by_id,
                )
            )

        if r.status == "awaiting_input":
            items.append(
                _attach_grouping(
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
                    },
                    category="agent_output",
                    goal_id=r_goal_id,
                    goals_by_id=goals_by_id,
                    repo_name=r_repo,
                    repos_by_id=repos_by_id,
                )
            )
        elif (
            r.status == "failed"
            and r.exit_code == -9
            and (r.security_alerts_count or 0) > 0
            and not (r.asset_name or "").startswith("CLI: selftest_")
        ):
            items.append(
                _attach_grouping(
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
                    },
                    category="security",
                    goal_id=r_goal_id,
                    goals_by_id=goals_by_id,
                    repo_name=r_repo,
                    repos_by_id=repos_by_id,
                )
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
                r_goal_id = run_to_goal.get(r.id)
                r_repo = repos_by_id.get(r.target_repo_id) if r.target_repo_id else None
                items.append(
                    _attach_grouping(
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
                        },
                        category="agent_output",
                        goal_id=r_goal_id,
                        goals_by_id=goals_by_id,
                        repo_name=r_repo,
                        repos_by_id=repos_by_id,
                    )
                )

    # 3. High / Critical Open SARIF Findings (deduped against pending Mandate Tickets; grouped by Goal or Repo)
    hi_crit_findings = [
        f
        for f in open_findings
        if str(f.get("severity", "")).lower() in ("critical", "high")
        and str(f.get("id", "")) not in covered_finding_ids
    ]
    for f in hi_crit_findings[:30]:
        sev = str(f.get("severity", "high")).lower()
        src_run = str(f.get("source_run_id") or "")
        f_goal_id = run_to_goal.get(src_run) if src_run else None
        f_repo = str(f.get("repo_name") or "").strip() or None
        items.append(
            _attach_grouping(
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
                        "source_run_id": src_run or None,
                    },
                },
                category="security",
                goal_id=f_goal_id,
                goals_by_id=goals_by_id,
                repo_name=f_repo,
                repos_by_id=repos_by_id,
            )
        )

    # 4. Level 3: Runtime MCP Tool-Poisoning ('Rug-Pull') Alerts
    for ma in load_mcp_alerts(cfg, status="open")[:15]:
        ind = f" ({', '.join(ma.poisoning_indicators)})" if ma.poisoning_indicators else ""
        items.append(
            _attach_grouping(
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
                        "server_name": ma.server_name,
                        "tool_name": ma.tool_name,
                        "poisoning_indicators": ma.poisoning_indicators,
                        "before_description": (ma.before_description or "")[:400],
                        "after_description": (ma.after_description or "")[:400],
                    },
                },
                category="security",
                goal_id=None,
                goals_by_id=goals_by_id,
                repo_name=None,
                repos_by_id=repos_by_id,
            )
        )

    # 5. Level 3: Pending Event Router Mandate Tickets (coalesced bursts roll up here)
    for tkt in pending_tickets:
        m = tkt.mandate or {}
        occ = max(1, int(getattr(tkt, "occurrence_count", 1) or 1))
        title_suffix = f" (x{occ} events)" if occ > 1 else ""
        items.append(
            _attach_grouping(
                {
                    "id": f"router_ticket:{tkt.id}",
                    "kind": "router_ticket",
                    "priority": "high",
                    "title": f"Router Mandate Ticket: {tkt.title}{title_suffix}",
                    "summary": tkt.summary[:240],
                    "created_at": tkt.updated_at or tkt.created_at,
                    "subject_type": "router_ticket",
                    "subject_id": tkt.id,
                    "meta": {
                        "ticket_id": tkt.id,
                        "rule_name": tkt.rule_name,
                        "repo_name": tkt.repo_name,
                        "event_kind": tkt.event_kind,
                        "occurrence_count": occ,
                        "finding_ids": list(getattr(tkt, "finding_ids", []) or []),
                        "recent_occurrences": list(getattr(tkt, "recent_occurrences", []) or [])[:8],
                        "allow_edits": bool(m.get("allow_edits", False)),
                        "mandate_hash": str(m.get("mandate_hash") or "")[:12],
                    },
                },
                category="approvals",
                goal_id=getattr(tkt, "goal_id", None),
                goals_by_id=goals_by_id,
                repo_name=tkt.repo_name or None,
                repos_by_id=repos_by_id,
            )
        )

    # 6. Phase 2: Pending Self-Learning Evolution Proposals
    try:
        proposals = await db.list_evolution_proposals(status="pending_review", limit=15)
        for p in proposals:
            pm = p.pareto_metrics or {}
            delta_acc = float(pm.get("delta_accuracy") or 0.0)
            items.append(
                _attach_grouping(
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
                    },
                    category="learning",
                    goal_id=None,
                    goals_by_id=goals_by_id,
                    repo_name=None,
                    repos_by_id=repos_by_id,
                )
            )
    except Exception:
        pass

    # 7. Always-On Control Plane: Pending App Upgrade Proposals awaiting human review
    try:
        cp_upgrades = await db.list_control_plane_actions(
            limit=15, action_kind="upgrade_proposal", status="pending_approval"
        )
        for up in cp_upgrades:
            reasoning = (up.metadata or {}).get("reasoning") or {}
            items.append(
                _attach_grouping(
                    {
                        "id": f"cp_upgrade:{up.id}",
                        "kind": "control_plane_upgrade",
                        "priority": "high",
                        "title": f"App Upgrade Proposal: {up.title}",
                        "summary": (up.detail or "Isolated worktree upgrade proposal ready for human approval.")[:240],
                        "created_at": up.created_at,
                        "subject_type": "control_plane_action",
                        "subject_id": up.id,
                        "meta": {
                            "action_id": up.id,
                            "campaign_id": up.campaign_id,
                            "worktree_branch": up.worktree_branch,
                            "verification_status": up.verification_status,
                            "reasoning_score": reasoning.get("total_score"),
                            "recommended_layer": reasoning.get("recommended_layer"),
                        },
                    },
                    category="approvals",
                    goal_id=up.campaign_id,
                    goals_by_id=goals_by_id,
                    repo_name=None,
                    repos_by_id=repos_by_id,
                )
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
    counts_by_category = {
        "security": 0,
        "approvals": 0,
        "agent_output": 0,
        "learning": 0,
    }
    counts_by_kind = {
        "security_alert": 0,
        "goal_approval": 0,
        "install_approval": 0,
        "run_input": 0,
        "worktree_ready": 0,
        "router_ticket": 0,
        "learning_proposal": 0,
        "control_plane_upgrade": 0,
    }
    grouped_buckets: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        p = it["priority"]
        if p in counts_by_priority:
            counts_by_priority[p] += 1
        cat = it.get("category", "approvals")
        if cat in counts_by_category:
            counts_by_category[cat] += 1
        k = it["kind"]
        if k in counts_by_kind:
            counts_by_kind[k] += 1
        gkey = it["group_key"]
        grouped_buckets.setdefault(gkey, []).append(it)

    groups: list[dict[str, Any]] = []
    for gkey, g_items in grouped_buckets.items():
        first = g_items[0]
        highest_prio = min(
            (it["priority"] for it in g_items),
            key=lambda pr: _PRIORITY_RANK.get(pr, 9),
        )
        latest_at = max((it.get("created_at") or "" for it in g_items), default="")
        g_counts_kind: dict[str, int] = {}
        g_categories: list[str] = []
        for it in g_items:
            g_counts_kind[it["kind"]] = g_counts_kind.get(it["kind"], 0) + 1
            cat = it.get("category", "approvals")
            if cat not in g_categories:
                g_categories.append(cat)
        groups.append(
            {
                "group_key": gkey,
                "group_kind": first["group_kind"],
                "category": first.get("category", "approvals"),
                "categories": g_categories,
                "title": first["group_title"],
                "subtitle": _build_group_subtitle(g_items),
                "goal_id": first.get("goal_id"),
                "goal_title": first.get("goal_title"),
                "repo_name": first.get("repo_name"),
                "highest_priority": highest_prio,
                "latest_at": latest_at,
                "item_count": len(g_items),
                "total_occurrences": sum(
                    max(1, int(it.get("meta", {}).get("occurrence_count") or 1))
                    for it in g_items
                ),
                "counts_by_kind": g_counts_kind,
                "items": g_items,
            }
        )

    groups.sort(key=lambda g: g.get("latest_at") or "", reverse=True)
    groups.sort(key=lambda g: _PRIORITY_RANK.get(g["highest_priority"], 9))

    active_runs = sum(1 for r in runs if r.status in ("queued", "running"))
    active_goals = sum(1 for g in goals if g.status in ("planning", "executing"))
    succeeded_runs = sum(1 for r in runs if r.status == "succeeded")

    return {
        "total_decisions": len(items),
        "total_groups": len(groups),
        "counts_by_priority": counts_by_priority,
        "counts_by_category": counts_by_category,
        "counts_by_kind": counts_by_kind,
        "background_activity": {
            "active_runs": active_runs,
            "active_goals": active_goals,
            "succeeded_runs_recent": succeeded_runs,
        },
        "groups": groups,
        "items": items,
    }
