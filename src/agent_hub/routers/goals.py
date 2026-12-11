from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse

from agent_hub.models import (
    GoalApproveRequest,
    GoalCheckpointRequest,
    GoalContinueRequest,
    GoalCreateRequest,
    GoalDetailResponse,
    GoalInstallApproveRequest,
    GoalIntentUpdateRequest,
    GoalReplanRequest,
)
from agent_hub.policy import PolicyViolationError
from agent_hub.runner.capability_installer import list_installable_capabilities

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
