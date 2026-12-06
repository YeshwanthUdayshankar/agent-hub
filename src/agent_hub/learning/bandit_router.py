"""Phase 3 Adaptive Contextual Bandit Router & Negative-Lift Pruning for Agent Hub."""

from __future__ import annotations

import math
from typing import Any

from agent_hub.db import HubDatabase
from agent_hub.models import RoutingStatRecord

_CLUSTER_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "security_audit",
        (
            "security",
            "audit",
            "cve",
            "sarif",
            "semgrep",
            "trivy",
            "gitleaks",
            "bandit",
            "vuln",
            "sqli",
            "xss",
            "injection",
            "pentest",
            "gauntlet",
        ),
    ),
    (
        "test_lint",
        ("test", "pytest", "lint", "ruff", "eslint", "mypy", "typecheck", "coverage"),
    ),
    (
        "bug_fix",
        ("fix", "bug", "error", "traceback", "crash", "failing", "broken", "debug"),
    ),
    (
        "refactor",
        ("refactor", "cleanup", "simplify", "extract", "rename", "migrate"),
    ),
    (
        "infra_deploy",
        ("docker", "k8s", "kubernetes", "helm", "terraform", "deploy", "ci", "workflow"),
    ),
    (
        "docs",
        ("doc", "readme", "markdown", "architecture", "changelog", "guide"),
    ),
]


def classify_task_cluster(task_text: str) -> str:
    """Deterministically bucket a task prompt into a coarse routing cluster."""
    lower = (task_text or "").lower()
    for cluster, words in _CLUSTER_KEYWORDS:
        if any(w in lower for w in words):
            return cluster
    return "general"


def is_local_brain(brain_id: str) -> bool:
    """Return True if *brain_id* refers to a local $0 inference backend."""
    low = (brain_id or "").lower()
    return any(tok in low for tok in ("ollama", "local", "lmstudio", "vllm"))


def score_routing_stat(
    stat: RoutingStatRecord,
    total_trials: int,
    *,
    exploration_c: float = 0.35,
) -> dict[str, Any]:
    """Compute UCB1 + quality/security/cost/latency composite bandit score."""
    trials = max(1, stat.trials)
    success_rate = stat.successes / trials
    human_total = stat.human_accepts + stat.human_rejects
    if human_total > 0:
        human_rate = stat.human_accepts / human_total
        quality = (0.65 * success_rate) + (0.35 * human_rate)
    else:
        quality = success_rate

    security_penalty = 0.5 * min(2, stat.security_incidents)
    cost_bonus = 0.15 if stat.avg_cost_usd <= 0.001 else (0.05 if stat.avg_cost_usd <= 0.02 else 0.0)
    latency_bonus = 0.05 if 0 < stat.avg_latency_s <= 15.0 else 0.0
    ucb_bonus = exploration_c * math.sqrt(math.log(max(2, total_trials + 1)) / trials)
    bandit_score = round(quality - security_penalty + cost_bonus + latency_bonus + ucb_bonus, 6)

    return {
        "brain_id": stat.brain_id,
        "trials": stat.trials,
        "success_rate": round(success_rate, 4),
        "quality": round(quality, 4),
        "human_accepts": stat.human_accepts,
        "human_rejects": stat.human_rejects,
        "security_incidents": stat.security_incidents,
        "avg_cost_usd": stat.avg_cost_usd,
        "avg_latency_s": stat.avg_latency_s,
        "bandit_score": bandit_score,
    }


async def record_routing_outcome(
    db: HubDatabase,
    *,
    task_text: str,
    brain_id: str,
    succeeded: bool,
    repo_id: str | None = None,
    asset_id: str | None = None,
    human_verdict: str | None = None,
    security_incidents: int = 0,
    cost_usd: float = 0.0,
    latency_s: float = 0.0,
) -> RoutingStatRecord:
    """Record execution outcome + human verdict into `routing_stats` with global cluster rollup."""
    cluster = classify_task_cluster(task_text)
    h_accept = human_verdict in ("applied", "arena_winner")
    h_reject = human_verdict in ("discarded", "arena_loser")
    r_scope = (repo_id or "*").strip() or "*"
    a_scope = (asset_id or "*").strip() or "*"

    exact = await db.record_routing_stat_outcome(
        task_cluster=cluster,
        brain_id=brain_id,
        repo_id=r_scope,
        asset_id=a_scope,
        succeeded=succeeded,
        human_accept=h_accept,
        human_reject=h_reject,
        security_incidents=security_incidents,
        cost_usd=cost_usd,
        latency_s=latency_s,
    )
    if r_scope != "*" or a_scope != "*":
        await db.record_routing_stat_outcome(
            task_cluster=cluster,
            brain_id=brain_id,
            repo_id="*",
            asset_id="*",
            succeeded=succeeded,
            human_accept=h_accept,
            human_reject=h_reject,
            security_incidents=security_incidents,
            cost_usd=cost_usd,
            latency_s=latency_s,
        )
    return exact


async def recommend_brains(
    db: HubDatabase,
    *,
    task_text: str,
    candidate_brain_ids: list[str],
    repo_id: str | None = None,
    asset_id: str | None = None,
    local_parity_threshold: float = 0.85,
    local_brain_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Rank candidate brains using contextual bandit stats and promote $0 local parity winners."""
    cluster = classify_task_cluster(task_text)
    if not candidate_brain_ids:
        return {
            "task_cluster": cluster,
            "recommended_brain_id": None,
            "local_parity_promoted": False,
            "has_observations": False,
            "rankings": [],
        }

    cluster_stats = await db.list_routing_stats(task_cluster=cluster, limit=500)
    by_ctx: dict[tuple[str, str, str], RoutingStatRecord] = {
        (s.repo_id, s.asset_id, s.brain_id): s for s in cluster_stats
    }

    r_scope = (repo_id or "*").strip() or "*"
    a_scope = (asset_id or "*").strip() or "*"

    resolved_rows: dict[str, RoutingStatRecord] = {}
    for bid in candidate_brain_ids:
        for ctx_key in (
            (r_scope, a_scope, bid),
            (r_scope, "*", bid),
            ("*", a_scope, bid),
            ("*", "*", bid),
        ):
            hit = by_ctx.get(ctx_key)
            if hit is not None:
                resolved_rows[bid] = hit
                break

    total_trials = sum(r.trials for r in resolved_rows.values())
    has_observations = total_trials > 0
    local_ids = local_brain_ids or set()

    rankings: list[dict[str, Any]] = []
    for idx, bid in enumerate(candidate_brain_ids):
        row = resolved_rows.get(bid)
        if row is not None and row.trials > 0:
            entry = score_routing_stat(row, total_trials)
            entry["source_scope"] = f"{row.repo_id}:{row.asset_id}"
        else:
            entry = {
                "brain_id": bid,
                "trials": 0,
                "success_rate": None,
                "quality": None,
                "human_accepts": 0,
                "human_rejects": 0,
                "security_incidents": 0,
                "avg_cost_usd": 0.0,
                "avg_latency_s": 0.0,
                "bandit_score": 0.5,
                "source_scope": "cold_start",
            }
        entry["original_index"] = idx
        entry["is_local"] = is_local_brain(bid) or (bid in local_ids)
        entry["local_parity_promoted"] = False
        rankings.append(entry)

    # Sort descending by bandit_score, breaking ties by original pool order
    rankings.sort(key=lambda r: (-float(r["bandit_score"]), int(r["original_index"])))

    # Local-model parity promotion: if a $0 local model proves high success with 0 security issues,
    # promote the best such local candidate directly to #1.
    parity_winner: dict[str, Any] | None = None
    for entry in rankings:
        sr = entry["success_rate"]
        if (
            entry["is_local"]
            and int(entry["trials"]) >= 3
            and int(entry["security_incidents"]) == 0
            and sr is not None
            and float(sr) >= local_parity_threshold
        ):
            parity_winner = entry
            break

    local_parity_promoted = False
    if parity_winner is not None and rankings[0]["brain_id"] != parity_winner["brain_id"]:
        rankings = [parity_winner] + [
            r for r in rankings if r["brain_id"] != parity_winner["brain_id"]
        ]
        parity_winner["local_parity_promoted"] = True
        local_parity_promoted = True
    elif parity_winner is not None:
        parity_winner["local_parity_promoted"] = True
        local_parity_promoted = True

    return {
        "task_cluster": cluster,
        "recommended_brain_id": rankings[0]["brain_id"] if rankings else None,
        "local_parity_promoted": local_parity_promoted,
        "has_observations": has_observations,
        "rankings": rankings,
    }


async def find_negative_lift_candidates(
    db: HubDatabase,
    *,
    min_votes: int = 2,
    max_net_score: int = -1,
) -> dict[str, Any]:
    """Identify negatively rated trusted memories and consistently failing routing paths."""
    trusted_mems = await db.list_learning_memories(trust_status="trusted", limit=500)
    negative_mems = []
    for m in trusted_mems:
        total_votes = m.helpful_count + m.harmful_count
        net = m.helpful_count - m.harmful_count
        if total_votes >= min_votes and net <= max_net_score:
            item = m.model_dump()
            item["net_score"] = net
            negative_mems.append(item)

    all_stats = await db.list_routing_stats(limit=500)
    bad_routes = []
    for s in all_stats:
        if s.trials >= 3:
            sr = s.successes / s.trials
            if sr < 0.35 or s.security_incidents > 0:
                bad_routes.append(
                    {
                        **s.model_dump(),
                        "success_rate": round(sr, 4),
                    }
                )

    return {
        "negative_lift_memories": negative_mems,
        "underperforming_routes": bad_routes,
    }


async def retire_negative_lift_memories(
    db: HubDatabase, memory_ids: list[str]
) -> list[str]:
    """Mark negative-lift memories as `retired` so Context Packs stop injecting them."""
    retired: list[str] = []
    for mid in memory_ids:
        updated = await db.set_learning_memory_status(mid, "retired")
        if updated is not None:
            retired.append(mid)
    return retired
