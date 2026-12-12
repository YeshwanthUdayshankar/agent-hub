"""FastAPI router for the Always-On Agent Hub Control Plane."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from agent_hub.control_plane.permissions import (
    HUMAN_ONLY_FORBIDDEN_ACTIONS,
    PERMISSION_TIER_CATALOG,
)
from agent_hub.models import (
    ControlPlaneActionRecord,
    ControlPlaneActionResolveRequest,
    ControlPlaneAgentCreateRequest,
    ControlPlaneAgentRecord,
    ControlPlaneAgentUpdateRequest,
    ControlPlaneConfigUpdateRequest,
    ControlPlaneGoalCreateRequest,
    ControlPlaneGoalRecord,
    ControlPlaneGoalUpdateRequest,
    ControlPlaneOverviewResponse,
    ControlPlanePermissionCheckRequest,
    ControlPlaneQuotaCheckRequest,
    ControlPlaneQuotaDecision,
    ControlPlaneQuotaPolicyRecord,
    ControlPlaneQuotaPolicyUpdateRequest,
    ControlPlaneStateRecord,
    ControlPlaneUpgradeRequest,
    UpgradeReasoningScorecard,
)
from agent_hub.policy import load_policy

router = APIRouter()


def _cp(request: Request):
    return request.app.state.control_plane


@router.get("/api/control-plane", response_model=ControlPlaneOverviewResponse)
async def get_control_plane_overview(request: Request) -> ControlPlaneOverviewResponse:
    return await _cp(request).get_overview()


@router.patch("/api/control-plane/config", response_model=ControlPlaneStateRecord)
async def update_control_plane_config(
    request: Request, req: ControlPlaneConfigUpdateRequest
) -> ControlPlaneStateRecord:
    return await _cp(request).update_config(req)


@router.post("/api/control-plane/tick")
async def trigger_control_plane_tick(
    request: Request,
    force_live_probe: bool = Query(default=False),
) -> dict[str, Any]:
    return await _cp(request).run_tick(
        reason="manual",
        probe_live_clis=True,
        force_live_probe=force_live_probe,
    )


@router.post("/api/control-plane/pause", response_model=ControlPlaneStateRecord)
async def pause_control_plane(request: Request) -> ControlPlaneStateRecord:
    return await _cp(request).update_config(ControlPlaneConfigUpdateRequest(paused=True))


@router.post("/api/control-plane/resume", response_model=ControlPlaneStateRecord)
async def resume_control_plane(request: Request) -> ControlPlaneStateRecord:
    return await _cp(request).update_config(ControlPlaneConfigUpdateRequest(paused=False, enabled=True))


@router.get("/api/control-plane/quotas", response_model=list[ControlPlaneQuotaPolicyRecord])
async def list_control_plane_quotas(
    request: Request,
    refresh: bool = Query(default=False),
) -> list[ControlPlaneQuotaPolicyRecord]:
    cp = _cp(request)
    if refresh:
        return await cp.governor.refresh_quotas(probe_live_clis=True, force_live_probe=True)
    return await cp.db.list_control_plane_quotas()


@router.put("/api/control-plane/quotas/{brain_id:path}", response_model=ControlPlaneQuotaPolicyRecord)
async def update_control_plane_quota(
    request: Request,
    brain_id: str,
    req: ControlPlaneQuotaPolicyUpdateRequest,
) -> ControlPlaneQuotaPolicyRecord:
    return await _cp(request).governor.update_policy(brain_id, req)


@router.post("/api/control-plane/quotas/check", response_model=ControlPlaneQuotaDecision)
async def check_control_plane_quota(
    request: Request, req: ControlPlaneQuotaCheckRequest
) -> ControlPlaneQuotaDecision:
    return await _cp(request).governor.admit_brain_call(
        requested_brain_id=req.brain_id,
        candidate_brain_ids=req.candidate_brain_ids or None,
        priority=req.priority,
        allow_reroute=req.allow_reroute,
        record_action=False,
    )


@router.get("/api/control-plane/goals", response_model=list[ControlPlaneGoalRecord])
async def list_control_plane_goals(request: Request) -> list[ControlPlaneGoalRecord]:
    cp = _cp(request)
    await cp.bootstrap()
    return await cp.db.list_control_plane_goals()


@router.post("/api/control-plane/goals", response_model=ControlPlaneGoalRecord)
async def create_control_plane_goal(
    request: Request, req: ControlPlaneGoalCreateRequest
) -> ControlPlaneGoalRecord:
    return await _cp(request).create_goal(req)


@router.patch("/api/control-plane/goals/{goal_id}", response_model=ControlPlaneGoalRecord)
async def update_control_plane_goal(
    request: Request, goal_id: str, req: ControlPlaneGoalUpdateRequest
) -> ControlPlaneGoalRecord:
    updated = await _cp(request).update_goal(goal_id, req)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Control Plane goal not found: {goal_id}")
    return updated


@router.delete("/api/control-plane/goals/{goal_id}")
async def delete_control_plane_goal(request: Request, goal_id: str) -> dict[str, Any]:
    cp = _cp(request)
    goal = await cp.db.get_control_plane_goal(goal_id)
    if goal is None:
        raise HTTPException(status_code=404, detail=f"Control Plane goal not found: {goal_id}")
    if goal.is_core:
        raise HTTPException(
            status_code=400,
            detail="Built-in core goals cannot be deleted; pause them instead.",
        )
    deleted = await cp.db.delete_control_plane_goal(goal_id)
    return {"deleted": deleted, "id": goal_id}


@router.get("/api/control-plane/catalog")
async def get_control_plane_catalog(request: Request) -> dict[str, Any]:
    return await _cp(request).get_catalog()


@router.get("/api/control-plane/permissions/tiers")
async def get_control_plane_permission_tiers(request: Request) -> dict[str, Any]:
    org_pol = load_policy(_cp(request).config)
    return {
        "tiers": PERMISSION_TIER_CATALOG,
        "human_only_actions": [
            {"action": k, "reason": v} for k, v in HUMAN_ONLY_FORBIDDEN_ACTIONS.items()
        ],
        "ceiling": org_pol.control_plane.model_dump(),
    }


@router.get("/api/control-plane/agents", response_model=list[ControlPlaneAgentRecord])
async def list_control_plane_agents(request: Request) -> list[ControlPlaneAgentRecord]:
    cp = _cp(request)
    await cp.bootstrap()
    return [cp._effective_agent_view(a) for a in await cp.db.list_control_plane_agents()]


@router.post("/api/control-plane/agents", response_model=ControlPlaneAgentRecord)
async def spawn_control_plane_agent(
    request: Request, req: ControlPlaneAgentCreateRequest
) -> ControlPlaneAgentRecord:
    try:
        return await _cp(request).spawn_agent(req)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/control-plane/agents/{agent_id}/permissions/check")
async def check_control_plane_agent_permission(
    request: Request,
    agent_id: str,
    req: ControlPlanePermissionCheckRequest,
) -> dict[str, Any]:
    res = await _cp(request).check_agent_permission(agent_id, req)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Control Plane agent not found: {agent_id}")
    return res


@router.patch("/api/control-plane/agents/{agent_id}", response_model=ControlPlaneAgentRecord)
async def update_control_plane_agent(
    request: Request, agent_id: str, req: ControlPlaneAgentUpdateRequest
) -> ControlPlaneAgentRecord:
    updated = await _cp(request).update_agent(agent_id, req)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Control Plane agent not found: {agent_id}")
    return updated


@router.post("/api/control-plane/agents/{agent_id}/run")
async def run_control_plane_agent(request: Request, agent_id: str) -> dict[str, Any]:
    res = await _cp(request).run_agent(agent_id, reason="manual")
    if res is None:
        raise HTTPException(status_code=404, detail=f"Control Plane agent not found: {agent_id}")
    return res


@router.delete("/api/control-plane/agents/{agent_id}")
async def delete_control_plane_agent(request: Request, agent_id: str) -> dict[str, Any]:
    try:
        deleted = await _cp(request).delete_agent(agent_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Control Plane agent not found: {agent_id}")
    return {"deleted": True, "id": agent_id}


@router.post("/api/control-plane/upgrades", response_model=ControlPlaneActionRecord)
async def propose_control_plane_upgrade(
    request: Request, req: ControlPlaneUpgradeRequest
) -> ControlPlaneActionRecord:
    return await _cp(request).propose_app_upgrade(req)


@router.post("/api/control-plane/upgrades/evaluate", response_model=UpgradeReasoningScorecard)
async def evaluate_control_plane_upgrade(
    request: Request, req: ControlPlaneUpgradeRequest
) -> UpgradeReasoningScorecard:
    return await _cp(request).evaluate_upgrade(req)


@router.post("/api/control-plane/upgrades/discover")
async def discover_control_plane_upgrades(
    request: Request,
    use_llm_critic: bool = Query(default=False),
) -> dict[str, Any]:
    return await _cp(request).discover_goal_upgrades(use_llm_critic=use_llm_critic)


@router.post("/api/control-plane/actions/{action_id}/resolve", response_model=ControlPlaneActionRecord)
async def resolve_control_plane_action(
    request: Request, action_id: str, req: ControlPlaneActionResolveRequest
) -> ControlPlaneActionRecord:
    updated = await _cp(request).resolve_action(action_id, req)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Control Plane action not found: {action_id}")
    return updated
