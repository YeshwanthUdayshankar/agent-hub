from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from agent_hub.models import (
    RunRequest,
    ScheduleCreateRequest,
    ScheduleUpdateRequest,
    TemplateCreateRequest,
    TemplateRecord,
    TemplateRunRequest,
    TemplateUpdateRequest,
)
from agent_hub.runner.env_redactor import list_env_profiles
from agent_hub.scheduler import CronSchedule, compute_next_run_iso, local_now

router = APIRouter(tags=["automation"])


@router.get("/api/env-profiles")
async def get_env_profiles(request: Request):
    return list_env_profiles(request.app.state.config)


@router.get("/api/templates")
async def list_templates(request: Request):
    return await request.app.state.db.list_templates()


@router.get("/api/templates/{template_id}")
async def get_template(request: Request, template_id: str):
    tpl = await request.app.state.db.get_template(template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return tpl


@router.post("/api/templates")
async def create_template(request: Request, req: TemplateCreateRequest):
    db = request.app.state.db
    if req.asset_id:
        asset = await db.get_asset(req.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail=f"Asset not found: {req.asset_id}")
    if req.target_repo_id:
        repo = await db.get_repo(req.target_repo_id)
        if repo is None:
            raise HTTPException(status_code=404, detail=f"Repository not found: {req.target_repo_id}")
    now_iso = local_now().isoformat()
    tpl = TemplateRecord(
        id=f"tpl_{uuid.uuid4().hex[:10]}",
        name=req.name.strip(),
        description=req.description.strip(),
        asset_id=req.asset_id,
        adapter=req.adapter,
        runner_cli=req.runner_cli,
        target_repo_id=req.target_repo_id,
        target_path=req.target_path,
        prompt=req.prompt,
        inputs=req.inputs,
        ephemeral_asset_ids=req.ephemeral_asset_ids,
        isolation_mode=req.isolation_mode,
        exec_mode=req.exec_mode,
        env_profile=req.env_profile,
        load_target_dotenv=req.load_target_dotenv,
        auto_approve=req.auto_approve,
        created_at=now_iso,
        updated_at=now_iso,
    )
    await db.create_template(tpl)
    return tpl


@router.put("/api/templates/{template_id}")
async def update_template(request: Request, template_id: str, req: TemplateUpdateRequest):
    db = request.app.state.db
    existing = await db.get_template(template_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Template not found")
    updates = req.model_dump(exclude_unset=True)
    updates["updated_at"] = local_now().isoformat()
    return await db.update_template(template_id, **updates)


@router.delete("/api/templates/{template_id}")
async def delete_template(request: Request, template_id: str):
    db = request.app.state.db
    existing = await db.get_template(template_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Template not found")
    dependent = [s.name for s in await db.list_schedules() if s.template_id == template_id]
    if dependent:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete template while referenced by schedule(s): {', '.join(dependent)}",
        )
    await db.delete_template(template_id)
    return {"deleted": template_id}


@router.post("/api/templates/{template_id}/run")
async def run_template_now(
    request: Request, template_id: str, req: TemplateRunRequest | None = None
):
    db = request.app.state.db
    tpl = await db.get_template(template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found")
    override = req or TemplateRunRequest()
    merged_inputs = {**tpl.inputs, **override.inputs_override}
    run_req = RunRequest(
        asset_id=tpl.asset_id,
        adapter=tpl.adapter,
        runner_cli=tpl.runner_cli,
        target_repo_id=override.target_repo_id or tpl.target_repo_id,
        target_path=override.target_path or tpl.target_path,
        prompt=tpl.prompt,
        inputs=merged_inputs,
        ephemeral_asset_ids=list(tpl.ephemeral_asset_ids),
        isolation_mode=tpl.isolation_mode,
        exec_mode=override.exec_mode or tpl.exec_mode,
        env_profile=tpl.env_profile,
        load_target_dotenv=tpl.load_target_dotenv,
        auto_approve=tpl.auto_approve,
    )
    try:
        return await request.app.state.orchestrator.start_run(run_req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/schedules")
async def list_schedules(request: Request):
    return await request.app.state.db.list_schedules()


@router.post("/api/schedules/preview")
async def preview_schedule_cron(payload: dict[str, Any]):
    expr = str(payload.get("cron_expr", "")).strip()
    try:
        cron = CronSchedule(expr)
        upcoming: list[str] = []
        cur = local_now()
        for _ in range(3):
            cur = cron.next_after(cur)
            upcoming.append(cur.isoformat())
        return {"valid": True, "upcoming": upcoming}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/schedules")
async def create_schedule(request: Request, req: ScheduleCreateRequest):
    db = request.app.state.db
    if req.target_repo_id:
        repo = await db.get_repo(req.target_repo_id)
        if repo is None:
            raise HTTPException(status_code=404, detail=f"Repository not found: {req.target_repo_id}")
    try:
        return await request.app.state.scheduler.create(req)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/api/schedules/{schedule_id}")
async def update_schedule(request: Request, schedule_id: str, req: ScheduleUpdateRequest):
    db = request.app.state.db
    existing = await db.get_schedule(schedule_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    updates: dict[str, Any] = req.model_dump(exclude_unset=True)
    new_cron = updates.get("cron_expr", existing.cron_expr)
    new_enabled = updates.get("enabled", existing.enabled)
    try:
        updates["next_run_at"] = compute_next_run_iso(new_cron) if new_enabled else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    updates["updated_at"] = local_now().isoformat()
    return await db.update_schedule(schedule_id, **updates)


@router.post("/api/schedules/{schedule_id}/toggle")
async def toggle_schedule(request: Request, schedule_id: str):
    db = request.app.state.db
    existing = await db.get_schedule(schedule_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    new_enabled = not existing.enabled
    next_run = compute_next_run_iso(existing.cron_expr) if new_enabled else None
    return await db.update_schedule(
        schedule_id,
        enabled=new_enabled,
        next_run_at=next_run,
        updated_at=local_now().isoformat(),
    )


@router.post("/api/schedules/{schedule_id}/run-now")
async def run_schedule_now(request: Request, schedule_id: str):
    try:
        return await request.app.state.scheduler.trigger_now(schedule_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/schedules/{schedule_id}")
async def delete_schedule(request: Request, schedule_id: str):
    db = request.app.state.db
    existing = await db.get_schedule(schedule_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    await db.delete_schedule(schedule_id)
    return {"deleted": schedule_id}
