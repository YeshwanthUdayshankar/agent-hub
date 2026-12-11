from __future__ import annotations

import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from agent_hub.models import (
    GoalApproveRequest,
    GoalCheckpointRequest,
    GoalContinueRequest,
    GoalCreateRequest,
    GoalDetailResponse,
    GoalInstallApproveRequest,
    GoalIntentUpdateRequest,
    GoalPlaybookCreateRequest,
    GoalPlaybookFromGitHubRequest,
    GoalPlaybookRecord,
    GoalPlaybookStage,
    GoalPlaybookUpdateRequest,
    GoalReplanRequest,
)
from agent_hub.policy import PolicyViolationError
from agent_hub.runner.capability_installer import list_installable_capabilities
from agent_hub.scanner import utc_now_iso

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
router = APIRouter(tags=["goals"])


def _is_local_origin(origin: str) -> bool:
    try:
        return urlparse(origin).hostname in ALLOWED_HOSTS
    except Exception:
        return False


@router.get("/api/capabilities/installable")
async def get_installable_capabilities(request: Request):
    assets = await request.app.state.db.list_assets()
    return list_installable_capabilities(assets)


@router.get("/api/knowledge")
async def list_workspace_knowledge(
    request: Request,
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    return await request.app.state.db.list_workspace_knowledge(query=q, limit=limit)


@router.delete("/api/knowledge/{item_id}")
async def delete_workspace_knowledge(request: Request, item_id: str):
    await request.app.state.db.delete_workspace_knowledge(item_id)
    return {"deleted": item_id}


@router.get("/api/goals")
async def list_goals(request: Request, limit: int = Query(default=100, ge=1, le=500)):
    return await request.app.state.db.list_goals(limit=limit)


@router.post("/api/goals")
async def create_goal(request: Request, req: GoalCreateRequest):
    try:
        return await request.app.state.goal_orchestrator.create_campaign(req)
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/goals/{campaign_id}", response_model=GoalDetailResponse)
async def get_goal_detail(request: Request, campaign_id: str) -> GoalDetailResponse:
    try:
        return await request.app.state.goal_orchestrator.get_detail(campaign_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/api/goals/{campaign_id}")
async def delete_goal(request: Request, campaign_id: str):
    try:
        await request.app.state.goal_orchestrator.cancel_campaign(campaign_id)
    except FileNotFoundError:
        pass
    await request.app.state.db.delete_goal(campaign_id)
    return {"deleted": campaign_id}


@router.patch("/api/goals/{campaign_id}/intents/{intent_id}")
async def patch_goal_intent(
    request: Request, campaign_id: str, intent_id: str, req: GoalIntentUpdateRequest
):
    try:
        return await request.app.state.goal_orchestrator.update_intent(campaign_id, intent_id, req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/replan")
async def replan_goal(request: Request, campaign_id: str, req: GoalReplanRequest):
    try:
        return await request.app.state.goal_orchestrator.revise_plan(campaign_id, req.feedback)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/approve")
async def approve_goal(
    request: Request, campaign_id: str, req: GoalApproveRequest | None = None
):
    try:
        return await request.app.state.goal_orchestrator.approve_and_start(campaign_id, req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/installs/{install_id}/approve")
async def approve_goal_install(
    request: Request,
    campaign_id: str,
    install_id: str,
    req: GoalInstallApproveRequest | None = None,
):
    try:
        return await request.app.state.goal_orchestrator.approve_install_request(
            campaign_id,
            install_id,
            confirm_package_name=req.confirm_package_name if req else None,
            selected_repo=req.selected_repo if req else None,
            wrapper_kind=req.wrapper_kind if req else None,
            allow_risky=bool(req.allow_risky) if req else False,
        )
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/installs/{install_id}/reject")
async def reject_goal_install(request: Request, campaign_id: str, install_id: str):
    try:
        return await request.app.state.goal_orchestrator.reject_install_request(
            campaign_id, install_id
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/pause")
async def pause_goal(request: Request, campaign_id: str):
    try:
        return await request.app.state.goal_orchestrator.pause_campaign(campaign_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/resume")
async def resume_goal(request: Request, campaign_id: str):
    try:
        return await request.app.state.goal_orchestrator.resume_campaign(campaign_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/cancel")
async def cancel_goal(request: Request, campaign_id: str):
    try:
        return await request.app.state.goal_orchestrator.cancel_campaign(campaign_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/continue")
async def continue_goal(request: Request, campaign_id: str, req: GoalContinueRequest):
    try:
        return await request.app.state.goal_orchestrator.continue_campaign(campaign_id, req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/checkpoint")
async def checkpoint_goal(
    request: Request, campaign_id: str, req: GoalCheckpointRequest | None = None
):
    try:
        return await request.app.state.goal_orchestrator.save_manual_checkpoint(
            campaign_id, label=req.label if req else ""
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/goals/{campaign_id}/state")
async def get_goal_state(request: Request, campaign_id: str):
    try:
        return await request.app.state.goal_orchestrator.get_saved_state(campaign_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/goals/{campaign_id}/plan.md", response_class=PlainTextResponse)
async def get_goal_plan_md(request: Request, campaign_id: str) -> PlainTextResponse:
    try:
        md = await request.app.state.goal_orchestrator.get_execution_plan_markdown(campaign_id)
        return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/goals/{campaign_id}/traces/search")
async def search_goal_traces(
    request: Request, campaign_id: str, q: str = Query(default="")
):
    try:
        return await request.app.state.goal_orchestrator.search_traces(campaign_id, q)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/worktree/apply")
async def apply_goal_worktrees(request: Request, campaign_id: str):
    try:
        applied = await request.app.state.goal_orchestrator.apply_campaign_worktrees(campaign_id)
        return {"applied": applied}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/worktree/discard")
async def discard_goal_worktrees(request: Request, campaign_id: str):
    try:
        ok = await request.app.state.goal_orchestrator.discard_campaign_worktrees(campaign_id)
        return {"discarded": ok}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.websocket("/api/goals/{campaign_id}/stream")
async def ws_goal_stream(websocket: WebSocket, campaign_id: str):
    origin = websocket.headers.get("origin")
    if origin and not _is_local_origin(origin):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    go = websocket.app.state.goal_orchestrator
    q = go.subscribe(campaign_id)
    try:
        while True:
            msg = await q.get()
            await websocket.send_json(msg)
    except WebSocketDisconnect:
        pass
    finally:
        go.unsubscribe(campaign_id, q)


# ---------------------------------------------------------------------------
# Goal Playbooks & Pinned Default Methodologies
# ---------------------------------------------------------------------------


class _SetDefaultPlaybookRequest(BaseModel):
    is_default: bool = True


@router.get("/api/goal-playbooks")
async def list_goal_playbooks(request: Request):
    return await request.app.state.db.list_goal_playbooks()


@router.post("/api/goal-playbooks")
async def create_goal_playbook(request: Request, req: GoalPlaybookCreateRequest):
    db = request.app.state.db
    now = utc_now_iso()
    asset_name: str | None = None
    if req.asset_id:
        asset = await db.get_asset(req.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail=f"Asset not found: {req.asset_id}")
        asset_name = asset.name
        existing = await db.get_goal_playbook_by_asset(req.asset_id)
    else:
        existing = None

    stages = list(req.stages)
    if not stages:
        slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in req.name.lower()).strip("-") or "playbook"
        stages = [
            GoalPlaybookStage(
                id="execute",
                title=f"Apply {req.name} Methodology",
                objective_template=f"Follow the '{req.name}' methodology to accomplish: {{{{goal_prompt}}}}",
                anchor=f"playbook:{slug}:execute",
                run_mode="agent",
                allow_edits=True,
                depends_on_prev=False,
                acceptance_criteria=[f"Work follows '{req.name}' standards and produces verifiable output"],
            ),
            GoalPlaybookStage(
                id="verify",
                title="Verify & Summarize Outcome",
                objective_template="Verify outputs, checks, and acceptance criteria for: {{goal_prompt}}",
                anchor=f"playbook:{slug}:verify",
                run_mode="agent",
                allow_edits=False,
                depends_on_prev=True,
                acceptance_criteria=["Verification checks pass with zero unresolved errors"],
            ),
        ]

    pb = GoalPlaybookRecord(
        id=existing.id if existing else f"pb_{uuid.uuid4().hex[:10]}",
        name=req.name.strip(),
        description=req.description.strip(),
        source_repo=req.source_repo,
        asset_id=req.asset_id,
        asset_name=asset_name or req.name.strip(),
        mcp_server_id=req.mcp_server_id,
        stages=stages,
        instructions=req.instructions.strip()
        or f"Follow the '{req.name.strip()}' methodology across all planned stages.",
        is_default=req.is_default,
        repo_ids=list(req.repo_ids),
        created_at=existing.created_at if existing else now,
        updated_at=now,
    )
    return await db.upsert_goal_playbook(pb)


@router.post("/api/goal-playbooks/from-github")
async def create_goal_playbook_from_github(
    request: Request, req: GoalPlaybookFromGitHubRequest
):
    """1-click GitHub URL import -> hardened clone + Zero-Trust scan + workflow stage extraction -> pinned Goal Playbook."""
    from agent_hub.github_skills import SecurityRiskError, clone_github_repo_and_build_capability

    db = request.app.state.db
    try:
        local_repos = await db.list_repos()
        clone_res = await clone_github_repo_and_build_capability(
            request.app.state.config,
            repo=req.repo,
            db=db,
            wrapper_kind=req.wrapper_kind,
            name=req.name,
            description=req.description,
            overwrite=req.overwrite,
            allow_risky=req.allow_risky,
            local_repos=local_repos,
        )
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SecurityRiskError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": str(exc),
                "trust_score": exc.trust_score,
                "findings": exc.findings[:15],
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    scan_counts = await request.app.state.do_scan()
    asset = await db.get_asset(clone_res["asset_id"])
    now = utc_now_iso()
    cap_name = (asset.name if asset else (req.name or clone_res["source_repo"].split("/")[-1])).strip()
    existing_pb = await db.get_goal_playbook_by_asset(clone_res["asset_id"])
    stages = [GoalPlaybookStage(**s) for s in (clone_res.get("playbook_stages") or [])]

    pb = GoalPlaybookRecord(
        id=existing_pb.id if existing_pb else f"pb_{uuid.uuid4().hex[:10]}",
        name=cap_name,
        description=(asset.description if asset else (req.description or ""))[:400],
        source_repo=clone_res["source_repo"],
        asset_id=clone_res["asset_id"],
        asset_name=cap_name,
        mcp_server_id=clone_res.get("mcp_server_id"),
        stages=stages,
        instructions=str(clone_res.get("playbook_instructions") or ""),
        is_default=req.set_as_default,
        repo_ids=list(req.repo_ids),
        created_at=existing_pb.created_at if existing_pb else now,
        updated_at=now,
    )
    saved = await db.upsert_goal_playbook(pb)
    return {
        "playbook": saved.model_dump(),
        "asset": asset.model_dump() if asset else None,
        "cloned_repo_path": clone_res["cloned_repo_path"],
        "reused_existing_clone": clone_res["reused_existing_clone"],
        "security": clone_res["security"],
        "scan": scan_counts,
    }


@router.put("/api/goal-playbooks/{playbook_id}")
async def update_goal_playbook(
    request: Request, playbook_id: str, req: GoalPlaybookUpdateRequest
):
    db = request.app.state.db
    existing = await db.get_goal_playbook(playbook_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Goal playbook not found")
    updated = existing.model_copy(
        update={
            "name": req.name.strip() if req.name is not None else existing.name,
            "description": req.description.strip() if req.description is not None else existing.description,
            "stages": list(req.stages) if req.stages is not None else existing.stages,
            "instructions": req.instructions.strip() if req.instructions is not None else existing.instructions,
            "is_default": req.is_default if req.is_default is not None else existing.is_default,
            "repo_ids": list(req.repo_ids) if req.repo_ids is not None else existing.repo_ids,
            "updated_at": utc_now_iso(),
        }
    )
    return await db.upsert_goal_playbook(updated)


@router.post("/api/goal-playbooks/{playbook_id}/set-default")
async def set_default_goal_playbook(
    request: Request, playbook_id: str, req: _SetDefaultPlaybookRequest
):
    updated = await request.app.state.db.set_default_goal_playbook(
        playbook_id, is_default=req.is_default, now_iso=utc_now_iso()
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Goal playbook not found")
    return updated


@router.delete("/api/goal-playbooks/{playbook_id}")
async def delete_goal_playbook(request: Request, playbook_id: str):
    deleted = await request.app.state.db.delete_goal_playbook(playbook_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Goal playbook not found")
    return {"deleted": playbook_id}
