"""Phase 4 ARTEX Graph-Change Event Bridge connecting Shared Graph state to EventRouterService."""

from __future__ import annotations

from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.event_router import EventRouterService, RouterEventIngestRequest
from agent_hub.policy import load_policy


async def evaluate_graph_triggers(
    cfg: HubConfig,
    db: HubDatabase,
    event_router: EventRouterService,
    *,
    repo_name: str,
    repo_id: str | None = None,
    failure_threshold: int = 3,
) -> dict[str, Any]:
    """Inspect Shared Graph state for failure spikes or uncovered critical SARIF findings and emit router events."""
    policy = load_policy(cfg)
    if policy.enabled and not policy.learning.enabled:
        return {"events_emitted": 0, "tickets_issued": 0, "events": [], "skipped": "learning_disabled_by_policy"}

    emitted: list[dict[str, Any]] = []
    tickets_issued = 0

    # 1. Recent Failure-Spike Trigger
    episodes = await db.list_learning_episodes(repo_id=repo_id, limit=30)
    failed_eps = [
        ep
        for ep in episodes
        if ep.outcome_status == "failed" or ep.human_verdict in ("discarded", "arena_loser")
    ]
    if len(failed_eps) >= max(1, failure_threshold):
        res = await event_router.ingest_event(
            RouterEventIngestRequest(
                kind="failure_spike",
                repo_name=repo_name,
                title=f"Failure spike detected in {repo_name} ({len(failed_eps)} recent failures)",
                body="\n".join(
                    f"- {ep.task_signature} (outcome={ep.outcome_status}, verdict={ep.human_verdict})"
                    for ep in failed_eps[:5]
                ),
                severity="high",
            ),
            db=db,
        )
        emitted.append(res["event"])
        if res.get("ticket"):
            tickets_issued += 1

    # 2. Uncovered Critical SARIF Finding Trigger (max 3 per sweep)
    open_crit = await db.list_security_findings(
        status="open", severity="critical", repo_name=repo_name, limit=10
    )
    dispatched_crit = 0
    for finding in open_crit:
        if dispatched_crit >= 3:
            break
        fp = str(finding.get("fingerprint") or finding.get("id") or "")
        anchor = f"finding:{fp}"
        cov = await db.list_coverage_records(
            anchor_id=anchor, repo_id=repo_id, include_expired=False, limit=1
        )
        leases = await db.list_work_leases(active_only=True, anchor_id=anchor)
        if cov or leases:
            continue
        loc = f"{finding.get('file_path') or ''}:{finding.get('start_line') or ''}".strip(":")
        res = await event_router.ingest_event(
            RouterEventIngestRequest(
                kind="graph_finding",
                repo_name=repo_name,
                title=f"Uncovered critical SARIF finding: {finding.get('rule_id')} ({loc or repo_name})",
                body=f"Anchor: {anchor}\nMessage: {finding.get('message')}",
                severity="critical",
            ),
            db=db,
        )
        emitted.append(res["event"])
        if res.get("ticket"):
            tickets_issued += 1
        dispatched_crit += 1

    return {
        "events_emitted": len(emitted),
        "tickets_issued": tickets_issued,
        "events": emitted,
    }
