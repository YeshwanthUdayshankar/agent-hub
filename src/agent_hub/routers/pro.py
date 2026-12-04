"""Indie Pro & Analytics routes: offline Ed25519 licensing, USD cost/savings analytics, and 1-click worktree PRs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from agent_hub.analytics import CostAnalyticsResponse, compute_cost_analytics, render_costs_csv
from agent_hub.audit_bundle import build_signed_audit_bundle, verify_signed_audit_bundle
from agent_hub.config import save_config
from agent_hub.licensing import (
    LicenseStatus,
    activate_license_key,
    deactivate_license_key,
    get_license_status,
)
from agent_hub.policy import OrgPolicy, policy_summary_dict, save_policy
from agent_hub.runner.pr_creator import (
    CreatePrRequest,
    CreatePrResponse,
    create_or_preview_worktree_pr,
    render_provenance_pr_body,
    summarize_hosts_from_ledger,
)
from agent_hub.runner.worktree import get_worktree_diff

router = APIRouter()


class ActivateLicenseRequest(BaseModel):
    license_key: str = Field(min_length=10)


class BudgetUpdateRequest(BaseModel):
    monthly_usd_budget: float | None = Field(default=None, ge=0.0, le=100000.0)


@router.get("/api/license", response_model=LicenseStatus)
async def api_get_license(request: Request) -> LicenseStatus:
    return get_license_status(request.app.state.config)


@router.post("/api/license/activate", response_model=LicenseStatus)
async def api_activate_license(request: Request, req: ActivateLicenseRequest) -> LicenseStatus:
    try:
        return activate_license_key(request.app.state.config, req.license_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/license", response_model=LicenseStatus)
async def api_deactivate_license(request: Request) -> LicenseStatus:
    return deactivate_license_key(request.app.state.config)


@router.get("/api/analytics/costs", response_model=CostAnalyticsResponse)
async def api_cost_analytics(request: Request) -> CostAnalyticsResponse:
    db = request.app.state.db
    cfg = request.app.state.config
    runs, goals, repos = await asyncio.gather(
        db.list_runs(limit=1000),
        db.list_goals(limit=500),
        db.list_repos(),
    )
    return compute_cost_analytics(
        runs=runs,
        goals=goals,
        repos=repos,
        monthly_usd_budget=cfg.monthly_usd_budget,
    )


@router.put("/api/analytics/budget")
async def api_update_budget(request: Request, req: BudgetUpdateRequest):
    cfg = request.app.state.config
    cfg.monthly_usd_budget = req.monthly_usd_budget if (req.monthly_usd_budget and req.monthly_usd_budget > 0) else None
    save_config(cfg)
    return {"monthly_usd_budget": cfg.monthly_usd_budget}


@router.get("/api/analytics/costs/export.csv", response_class=PlainTextResponse)
async def api_export_costs_csv(request: Request) -> PlainTextResponse:
    db = request.app.state.db
    runs, goals, repos = await asyncio.gather(
        db.list_runs(limit=2000),
        db.list_goals(limit=1000),
        db.list_repos(),
    )
    csv_text = render_costs_csv(runs=runs, goals=goals, repos=repos)
    return PlainTextResponse(
        csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="agent-hub-costs.csv"'},
    )


@router.post("/api/runs/{run_id}/pr", response_model=CreatePrResponse)
async def api_create_run_pr(request: Request, run_id: str, req: CreatePrRequest) -> CreatePrResponse:
    db = request.app.state.db
    orch = request.app.state.orchestrator
    run = await db.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    if not run.worktree_path or not run.worktree_branch:
        raise HTTPException(status_code=400, detail="Run does not have an isolated Git worktree.")

    wt_path = Path(run.worktree_path)
    target_repo = Path(run.target_path)
    repo_name = target_repo.name
    ledger = await orch.get_data_shared(run)
    hosts = summarize_hosts_from_ledger(ledger)
    diff_info = get_worktree_diff(run.id, wt_path, run.worktree_branch)

    default_title = f"Agent Hub: {run.asset_name} updates ({run.id})"
    default_body = render_provenance_pr_body(
        summary=f"Automated run `{run.id}` using **{run.asset_name}** (`{run.adapter}`).",
        changed_files=diff_info.files,
        security_profile=run.security_profile,
        sandbox_backend=run.sandbox_backend,
        alerts_count=run.security_alerts_count,
        blocked_count=run.blocked_actions_count,
        outbound_hosts=hosts,
        source_label=f"Run `{run.id}` ({run.asset_name})",
    )
    try:
        pr_res = await asyncio.to_thread(
            create_or_preview_worktree_pr,
            run_or_goal_id=run.id,
            repo_name=repo_name,
            target_repo=target_repo,
            worktree_path=wt_path,
            branch=run.worktree_branch,
            default_title=default_title,
            default_body_md=default_body,
            req=req,
        )
        if not req.dry_run and (pr_res.pr_url or pr_res.pushed):
            er = getattr(request.app.state, "event_router", None)
            if er is not None:
                from agent_hub.event_router import ThreadSubscriptionCreateRequest
                from agent_hub.mandate import load_mandate

                rdir = Path(run.log_path).parent if run.log_path else (request.app.state.config.runs_dir / run.id)
                m = load_mandate(rdir)
                er.register_subscription(
                    ThreadSubscriptionCreateRequest(
                        repo_name=repo_name,
                        thread_ref=pr_res.pr_url or pr_res.compare_url or run.worktree_branch,
                        branch=run.worktree_branch,
                        pr_url=pr_res.pr_url,
                        owner_kind="run",
                        owner_id=run.id,
                        mandate_hash=m.mandate_hash if m else None,
                    )
                )
        return pr_res
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/goals/{campaign_id}/worktree/pr", response_model=CreatePrResponse)
async def api_create_goal_pr(
    request: Request, campaign_id: str, req: CreatePrRequest
) -> CreatePrResponse:
    db = request.app.state.db
    go = request.app.state.goal_orchestrator
    campaign = await db.get_goal(campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Goal campaign not found")
    if not campaign.campaign_worktrees:
        raise HTTPException(status_code=400, detail="Goal campaign has no active Git worktrees.")

    if req.repo_id and req.repo_id in campaign.campaign_worktrees:
        wt = campaign.campaign_worktrees[req.repo_id]
    else:
        wt = next(iter(campaign.campaign_worktrees.values()))

    wt_path = Path(wt["worktree_path"])
    target_repo = Path(wt["target_path"])
    repo_name = str(wt.get("repo_name") or target_repo.name)
    branch = str(wt.get("worktree_branch") or f"agent-hub/{campaign.id}")

    detail = await go.get_detail(campaign_id)
    matching_diff = next((d for d in detail.worktree_diffs if d["repo_id"] == wt.get("repo_id")), None)
    changed_files = list(matching_diff["files"]) if matching_diff else []

    default_title = f"Agent Hub Goal: {campaign.title}"[:96]
    default_body = render_provenance_pr_body(
        summary=campaign.goal_prompt,
        changed_files=changed_files,
        security_profile=campaign.security_profile,
        sandbox_backend="bwrap/sandbox",
        alerts_count=0,
        blocked_count=0,
        outbound_hosts=list(campaign.network_allowlist),
        report_excerpt=campaign.final_report_md,
        source_label=f"Goal `{campaign.id}` (Phase {campaign.phase})",
    )
    try:
        pr_res = await asyncio.to_thread(
            create_or_preview_worktree_pr,
            run_or_goal_id=campaign.id,
            repo_name=repo_name,
            target_repo=target_repo,
            worktree_path=wt_path,
            branch=branch,
            default_title=default_title,
            default_body_md=default_body,
            req=req,
        )
        if not req.dry_run and (pr_res.pr_url or pr_res.pushed):
            er = getattr(request.app.state, "event_router", None)
            if er is not None:
                from agent_hub.event_router import ThreadSubscriptionCreateRequest

                er.register_subscription(
                    ThreadSubscriptionCreateRequest(
                        repo_name=repo_name,
                        thread_ref=pr_res.pr_url or pr_res.compare_url or branch,
                        branch=branch,
                        pr_url=pr_res.pr_url,
                        owner_kind="goal",
                        owner_id=campaign.id,
                    )
                )
        return pr_res
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- Policy-as-Code Guardrails ---


@router.get("/api/policy")
async def api_get_policy(request: Request) -> dict[str, Any]:
    return policy_summary_dict(request.app.state.config)


@router.put("/api/policy")
async def api_update_policy(request: Request, policy: OrgPolicy) -> dict[str, Any]:
    save_policy(request.app.state.config, policy)
    return policy_summary_dict(request.app.state.config)


# --- Tamper-Evident Signed Audit Bundles ---


@router.get("/api/runs/{run_id}/audit-bundle")
async def api_run_audit_bundle(
    request: Request,
    run_id: str,
    download: bool = Query(default=False),
):
    db = request.app.state.db
    orch = request.app.state.orchestrator
    run = await db.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")

    os_audit = orch.read_os_audit(run, include_system=False)
    data_shared = await orch.get_data_shared(run)
    artifacts = [a.model_dump() for a in orch.list_artifacts(run)]
    diff_data: dict[str, Any] = {}
    if run.worktree_path:
        d = get_worktree_diff(run.id, Path(run.worktree_path), run.worktree_branch)
        diff_data = {"branch": d.branch, "has_changes": d.has_changes, "files": d.files}

    from agent_hub.mandate import load_mandate, load_mandate_compliance

    rdir = Path(run.log_path).parent if run.log_path else (request.app.state.config.runs_dir / run.id)
    mandate_rec = load_mandate(rdir)
    mandate_comp = load_mandate_compliance(rdir)
    sections_map: dict[str, Any] = {
        "run": run.model_dump(),
        "os_audit": os_audit,
        "data_shared": data_shared,
        "artifacts": artifacts,
        "worktree_diff": diff_data,
    }
    if mandate_rec is not None:
        sections_map["mandate"] = mandate_rec.model_dump()
    if mandate_comp is not None:
        sections_map["mandate_compliance"] = mandate_comp.model_dump()

    bundle = build_signed_audit_bundle(
        request.app.state.config,
        subject_kind="run",
        subject_id=run.id,
        sections=sections_map,
    )
    if download:
        return PlainTextResponse(
            json.dumps(bundle, indent=2),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{run.id}-audit-bundle.json"'},
        )
    return JSONResponse(bundle)


@router.get("/api/goals/{campaign_id}/audit-bundle")
async def api_goal_audit_bundle(
    request: Request,
    campaign_id: str,
    download: bool = Query(default=False),
):
    go = request.app.state.goal_orchestrator
    try:
        detail = await go.get_detail(campaign_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    bundle = build_signed_audit_bundle(
        request.app.state.config,
        subject_kind="goal",
        subject_id=campaign_id,
        sections={
            "campaign": detail.campaign.model_dump(),
            "intents": [it.model_dump() for it in detail.intents],
            "facts": [f.model_dump() for f in detail.facts],
            "events": [ev.model_dump() for ev in detail.events],
            "install_requests": [ir.model_dump() for ir in detail.install_requests],
            "worktree_diffs": [
                {
                    "repo_id": d.get("repo_id"),
                    "repo_name": d.get("repo_name"),
                    "branch": d.get("branch"),
                    "has_changes": d.get("has_changes"),
                    "files": d.get("files", []),
                }
                for d in detail.worktree_diffs
            ],
        },
    )
    if download:
        return PlainTextResponse(
            json.dumps(bundle, indent=2),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{campaign_id}-audit-bundle.json"'},
        )
    return JSONResponse(bundle)


@router.post("/api/audit-bundle/verify")
async def api_verify_audit_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    return verify_signed_audit_bundle(bundle)
