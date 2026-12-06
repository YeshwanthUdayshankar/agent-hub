"""Phase 1 Self-Learning Memories, Context Packs, Coverage & Multi-Agent Lease API Router."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from agent_hub.event_router import EventRouterService
from agent_hub.learning import (
    approve_proposal,
    build_context_pack,
    evaluate_graph_triggers,
    export_scope_playbook_md,
    find_negative_lift_candidates,
    list_synthesized_gauntlet_probes,
    mine_recurring_patterns,
    recommend_brains,
    record_memory,
    record_routing_outcome,
    record_security_hardening,
    reject_proposal,
    retire_negative_lift_memories,
    rollback_proposal,
    synthesize_skill_candidate,
)
from agent_hub.models import (
    ContextPackRequest,
    CoverageCreateRequest,
    CoverageRecord,
    EvalSuiteCreateRequest,
    EvalSuiteRecord,
    GraphTriggerEvaluateRequest,
    LearningMemoryCreateRequest,
    LeaseClaimRequest,
    MemoryStatusRequest,
    MemoryVoteRequest,
    ProposalResolveRequest,
    RetireMemoriesRequest,
    RoutingOutcomeRequest,
    RoutingRecommendRequest,
    SecurityIncidentRequest,
    SkillSynthesizeRequest,
)
from agent_hub.policy import PolicyViolationError, load_policy

router = APIRouter(tags=["learning"])


@router.get("/api/learning/memories")
async def list_memories(
    request: Request,
    scope_type: str | None = Query(default=None),
    scope_id: str | None = Query(default=None),
    kind: str | None = Query(default=None),
    trust_status: str | None = Query(default=None),
    anchor_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_learning_memories(
        scope_type=scope_type,
        scope_id=scope_id,
        kind=kind,
        trust_status=trust_status,
        anchor_id=anchor_id,
        query=q,
        limit=limit,
    )
    return [r.model_dump() for r in rows]


@router.post("/api/learning/memories")
async def create_memory(
    request: Request, req: LearningMemoryCreateRequest
) -> dict[str, Any]:
    db = request.app.state.db
    data_dir = request.app.state.config.data_dir
    mem, safety = await record_memory(
        db,
        scope_type=req.scope_type,
        scope_id=req.scope_id,
        kind=req.kind,
        title=req.title,
        rule_text=req.rule_text,
        anchor_id=req.anchor_id,
        tags=req.tags,
        source_run_id=req.source_run_id,
        requested_trust=req.trust_status,
        source_run_trusted=True,
        data_dir=data_dir,
    )
    return {"memory": mem.model_dump(), "safety": safety}


@router.post("/api/learning/memories/{memory_id}/vote")
async def vote_memory(
    request: Request, memory_id: str, req: MemoryVoteRequest
) -> dict[str, Any]:
    updated = await request.app.state.db.vote_learning_memory(memory_id, req.vote)
    if updated is None:
        raise HTTPException(status_code=404, detail="Learning memory not found")
    return updated.model_dump()


@router.post("/api/learning/memories/{memory_id}/status")
async def update_memory_status(
    request: Request, memory_id: str, req: MemoryStatusRequest
) -> dict[str, Any]:
    db = request.app.state.db
    updated = await db.set_learning_memory_status(memory_id, req.trust_status)
    if updated is None:
        raise HTTPException(status_code=404, detail="Learning memory not found")
    if updated.trust_status == "trusted":
        await export_scope_playbook_md(
            db, request.app.state.config.data_dir, updated.scope_type, updated.scope_id
        )
    return updated.model_dump()


@router.get("/api/learning/episodes")
async def list_episodes(
    request: Request,
    repo_id: str | None = Query(default=None),
    campaign_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_learning_episodes(
        repo_id=repo_id, campaign_id=campaign_id, run_id=run_id, limit=limit
    )
    return [r.model_dump() for r in rows]


@router.post("/api/learning/context-pack")
async def compile_context_pack(
    request: Request, req: ContextPackRequest
) -> dict[str, Any]:
    return await build_context_pack(
        request.app.state.db,
        task=req.task,
        repo_id=req.repo_id,
        anchor=req.anchor,
        campaign_id=req.campaign_id,
        token_budget=req.token_budget,
        include_untrusted=req.include_untrusted,
    )


@router.get("/api/learning/coverage")
async def list_coverage(
    request: Request,
    anchor_id: str | None = Query(default=None),
    repo_id: str | None = Query(default=None),
    tool_or_agent: str | None = Query(default=None),
    include_expired: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_coverage_records(
        anchor_id=anchor_id,
        repo_id=repo_id,
        tool_or_agent=tool_or_agent,
        include_expired=include_expired,
        limit=limit,
    )
    return [r.model_dump() for r in rows]


@router.post("/api/learning/coverage")
async def upsert_coverage(
    request: Request, req: CoverageCreateRequest
) -> dict[str, Any]:
    now = datetime.now(UTC)
    exp = (now + timedelta(hours=req.ttl_hours)).isoformat()
    rec = CoverageRecord(
        id=f"cov_{uuid.uuid4().hex[:12]}",
        anchor_id=req.anchor_id,
        repo_id=req.repo_id,
        tool_or_agent=req.tool_or_agent,
        ruleset=req.ruleset,
        git_sha=req.git_sha,
        status=req.status,
        evidence_run_id=req.evidence_run_id,
        expires_at=exp,
        created_at=now.isoformat(),
        updated_at=now.isoformat(),
    )
    saved = await request.app.state.db.upsert_coverage_record(rec)
    return saved.model_dump()


@router.get("/api/learning/leases")
async def list_leases(
    request: Request,
    anchor_id: str | None = Query(default=None),
    active_only: bool = Query(default=True),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_work_leases(
        active_only=active_only, anchor_id=anchor_id
    )
    return [r.model_dump() for r in rows]


@router.post("/api/learning/leases/claim")
async def claim_lease(request: Request, req: LeaseClaimRequest) -> dict[str, Any]:
    lease = await request.app.state.db.claim_work_lease(
        anchor_id=req.anchor_id,
        owner_agent=req.owner_agent,
        campaign_id=req.campaign_id,
        ttl_seconds=req.ttl_seconds,
    )
    if lease is None:
        raise HTTPException(
            status_code=409,
            detail=f"Anchor {req.anchor_id!r} already has an active lease held by another agent.",
        )
    return lease.model_dump()


@router.delete("/api/learning/leases/{lease_id}")
async def release_lease(request: Request, lease_id: str) -> dict[str, Any]:
    released = await request.app.state.db.release_work_lease(lease_id)
    if not released:
        raise HTTPException(status_code=404, detail="Lease not found")
    return {"released": True, "lease_id": lease_id}


# ---------------------------------------------------------------------------
# Phase 2: Eval Suites, Eval Runs & Evolution Proposals
# ---------------------------------------------------------------------------


@router.get("/api/learning/evals")
async def list_eval_suites(
    request: Request,
    scope_type: str | None = Query(default=None),
    scope_id: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_eval_suites(
        scope_type=scope_type, scope_id=scope_id
    )
    return [r.model_dump() for r in rows]


@router.post("/api/learning/evals")
async def create_eval_suite(
    request: Request, req: EvalSuiteCreateRequest
) -> dict[str, Any]:
    now_iso = datetime.now(UTC).isoformat()
    rec = EvalSuiteRecord(
        id=f"suite_{uuid.uuid4().hex[:12]}",
        name=req.name,
        scope_type=req.scope_type,
        scope_id=req.scope_id,
        cases=req.cases,
        created_at=now_iso,
        updated_at=now_iso,
    )
    saved = await request.app.state.db.upsert_eval_suite(rec)
    return saved.model_dump()


@router.get("/api/learning/evals/{suite_id}/runs")
async def list_eval_runs(
    request: Request,
    suite_id: str,
    limit: int = Query(default=50, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_eval_runs(suite_id, limit=limit)
    return [r.model_dump() for r in rows]


@router.get("/api/learning/proposals")
async def list_proposals(
    request: Request,
    status: str | None = Query(default=None),
    suite_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_evolution_proposals(
        status=status, suite_id=suite_id, limit=limit
    )
    return [r.model_dump() for r in rows]


@router.post("/api/learning/proposals/{proposal_id}/approve")
async def approve_evolution_proposal(
    request: Request,
    proposal_id: str,
    req: ProposalResolveRequest | None = None,
) -> dict[str, Any]:
    body = req or ProposalResolveRequest()
    try:
        return await approve_proposal(
            request.app.state.config,
            request.app.state.db,
            proposal_id,
            force=body.force,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/learning/proposals/{proposal_id}/reject")
async def reject_evolution_proposal(
    request: Request,
    proposal_id: str,
    req: ProposalResolveRequest | None = None,
) -> dict[str, Any]:
    body = req or ProposalResolveRequest()
    try:
        updated = await reject_proposal(
            request.app.state.config,
            request.app.state.db,
            proposal_id,
            feedback=body.feedback,
        )
        return updated.model_dump()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/learning/proposals/{proposal_id}/rollback")
async def rollback_evolution_proposal(
    request: Request, proposal_id: str
) -> dict[str, Any]:
    try:
        return await rollback_proposal(
            request.app.state.config, request.app.state.db, proposal_id
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/learning/proposals/{proposal_id}/audit-bundle")
async def get_proposal_audit_bundle(
    request: Request, proposal_id: str
) -> dict[str, Any]:
    prop = await request.app.state.db.get_evolution_proposal(proposal_id)
    if prop is None:
        raise HTTPException(status_code=404, detail="Evolution proposal not found")
    if not prop.audit_bundle_path or not Path(prop.audit_bundle_path).is_file():
        raise HTTPException(status_code=404, detail="Audit bundle not generated yet")
    return json.loads(Path(prop.audit_bundle_path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Phase 3: Adaptive Contextual Bandit Routing & Negative-Lift Pruning
# ---------------------------------------------------------------------------


@router.get("/api/learning/routing/stats")
async def get_routing_stats(
    request: Request,
    task_cluster: str | None = Query(default=None),
    repo_id: str | None = Query(default=None),
    asset_id: str | None = Query(default=None),
    brain_id: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[dict[str, Any]]:
    rows = await request.app.state.db.list_routing_stats(
        task_cluster=task_cluster,
        repo_id=repo_id,
        asset_id=asset_id,
        brain_id=brain_id,
        limit=limit,
    )
    return [r.model_dump() for r in rows]


@router.post("/api/learning/routing/outcome")
async def post_routing_outcome(
    request: Request, req: RoutingOutcomeRequest
) -> dict[str, Any]:
    rec = await record_routing_outcome(
        request.app.state.db,
        task_text=req.task_text,
        brain_id=req.brain_id,
        succeeded=req.succeeded,
        repo_id=req.repo_id,
        asset_id=req.asset_id,
        human_verdict=req.human_verdict,
        security_incidents=req.security_incidents,
        cost_usd=req.cost_usd,
        latency_s=req.latency_s,
    )
    return rec.model_dump()


@router.post("/api/learning/routing/recommend")
async def post_routing_recommend(
    request: Request, req: RoutingRecommendRequest
) -> dict[str, Any]:
    return await recommend_brains(
        request.app.state.db,
        task_text=req.task_text,
        candidate_brain_ids=req.candidate_brain_ids,
        repo_id=req.repo_id,
        asset_id=req.asset_id,
        local_parity_threshold=req.local_parity_threshold,
    )


@router.get("/api/learning/pruning/candidates")
async def get_negative_lift_candidates(
    request: Request,
    min_votes: int = Query(default=2, ge=1, le=50),
    max_net_score: int = Query(default=-1, ge=-100, le=0),
) -> dict[str, Any]:
    return await find_negative_lift_candidates(
        request.app.state.db, min_votes=min_votes, max_net_score=max_net_score
    )


@router.post("/api/learning/pruning/retire")
async def post_retire_memories(
    request: Request, req: RetireMemoriesRequest
) -> dict[str, Any]:
    retired = await retire_negative_lift_memories(request.app.state.db, req.memory_ids)
    return {"retired_ids": retired, "count": len(retired)}


# ---------------------------------------------------------------------------
# Phase 4: Auto-Skill Synthesis, Security Hardening & Graph Event Triggers
# ---------------------------------------------------------------------------


@router.get("/api/learning/policy")
async def get_learning_policy(request: Request) -> dict[str, Any]:
    pol = load_policy(request.app.state.config)
    return pol.learning.model_dump()


@router.get("/api/learning/skills/patterns")
async def get_skill_patterns(
    request: Request,
    min_occurrences: int = Query(default=2, ge=1, le=20),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[dict[str, Any]]:
    return await mine_recurring_patterns(
        request.app.state.db, min_occurrences=min_occurrences, limit=limit
    )


@router.post("/api/learning/skills/synthesize")
async def post_synthesize_skill(
    request: Request, req: SkillSynthesizeRequest
) -> dict[str, Any]:
    try:
        return await synthesize_skill_candidate(
            request.app.state.config,
            request.app.state.db,
            name=req.name,
            task_cluster=req.task_cluster,
            description=req.description,
            steps=req.steps,
            repo_id=req.repo_id,
            target_path=req.target_path,
            guardrails=req.guardrails,
        )
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/learning/security/harden")
async def post_security_harden(
    request: Request, req: SecurityIncidentRequest
) -> dict[str, Any]:
    return await record_security_hardening(
        request.app.state.config,
        request.app.state.db,
        incident_kind=req.incident_kind,
        title=req.title,
        detail=req.detail,
        repo_id=req.repo_id,
        run_id=req.run_id,
        target_host=req.target_host,
        file_path=req.file_path,
    )


@router.get("/api/learning/security/probes")
async def get_security_probes(request: Request) -> list[dict[str, Any]]:
    return list_synthesized_gauntlet_probes(request.app.state.config)


@router.post("/api/learning/events/evaluate")
async def post_evaluate_graph_triggers(
    request: Request, req: GraphTriggerEvaluateRequest
) -> dict[str, Any]:
    er = getattr(request.app.state, "event_router", None) or EventRouterService(
        request.app.state.config
    )
    return await evaluate_graph_triggers(
        request.app.state.config,
        request.app.state.db,
        er,
        repo_name=req.repo_name,
        repo_id=req.repo_id,
        failure_threshold=req.failure_threshold,
    )
