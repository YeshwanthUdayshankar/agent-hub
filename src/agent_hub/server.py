from __future__ import annotations

import asyncio
import io
import secrets
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from agent_hub import __version__
from agent_hub.config import HubConfig, save_config, suggest_workspace_dirs
from agent_hub.db import HubDatabase
from agent_hub.linker import (
    SecurityError,
    attach_asset,
    bootstrap_repo,
    read_asset_content,
    remove_link,
    sync_link,
    update_asset_content,
)
from agent_hub.models import (
    AttachAssetRequest,
    BootstrapRepoRequest,
    BrainsResponse,
    CliProbeRequest,
    CliProbeResponse,
    DirectoryBrowseItem,
    DirectoryBrowseResponse,
    GoalApproveRequest,
    GoalCheckpointRequest,
    GoalContinueRequest,
    GoalCreateRequest,
    GoalDetailResponse,
    GoalInstallApproveRequest,
    GoalIntentUpdateRequest,
    GoalReplanRequest,
    HealthStatus,
    RegisterCliToolRequest,
    RunInputRequest,
    RunRequest,
    ScheduleCreateRequest,
    ScheduleUpdateRequest,
    TemplateCreateRequest,
    TemplateRecord,
    TemplateRunRequest,
    TemplateUpdateRequest,
    UpdateContentRequest,
    WorkspaceConfigInfo,
    WorkspaceRootDetail,
    WorkspaceRootsUpdateRequest,
)
from agent_hub.runner.adapters import detect_coding_clis
from agent_hub.runner.capability_installer import list_installable_capabilities
from agent_hub.runner.data_ledger import render_audit_report_markdown
from agent_hub.runner.env_redactor import check_langfuse_reachable, list_env_profiles
from agent_hub.runner.goal_orchestrator import GoalOrchestrator
from agent_hub.runner.orchestrator import RunOrchestrator
from agent_hub.runner.providers import detect_brains, probe_cli_binary, register_cli_tool
from agent_hub.runner.sandbox import detect_security_capabilities
from agent_hub.scanner import WorkspaceWatcher, scan_workspace
from agent_hub.scheduler import CronSchedule, ScheduleRunner, compute_next_run_iso, local_now
from agent_hub.service import get_service_status

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


def _is_local_origin(origin: str) -> bool:
    try:
        parsed = urlparse(origin)
        return parsed.hostname in ALLOWED_HOSTS
    except Exception:
        return False


def _find_web_dist() -> Path | None:
    candidates = [
        Path(__file__).resolve().parents[2] / "web" / "dist",
        Path.cwd() / "web" / "dist",
    ]
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    return None


def create_app(config: HubConfig) -> FastAPI:
    db = HubDatabase(config.db_path)
    csrf_token = secrets.token_urlsafe(24)
    event_subscribers: set[asyncio.Queue[dict[str, Any] | None]] = set()
    scan_lock = asyncio.Lock()

    async def broadcast_event(payload: dict[str, Any] | None) -> None:
        for q in list(event_subscribers):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    orchestrator = RunOrchestrator(config, db, on_run_event=broadcast_event)
    goal_orchestrator = GoalOrchestrator(config, db, orchestrator)
    scheduler = ScheduleRunner(db, orchestrator)

    async def do_scan() -> dict[str, int]:
        async with scan_lock:
            repos, assets = await asyncio.to_thread(scan_workspace, config)
            await db.replace_catalog(repos, assets)
        await broadcast_event({"type": "catalog_updated", "repos": len(repos), "assets": len(assets)})
        return {"repos": len(repos), "assets": len(assets)}

    watcher_ref: dict[str, WorkspaceWatcher | None] = {"instance": None}

    async def restart_watcher() -> None:
        old = watcher_ref["instance"]
        if old is not None:
            old.stop()
            watcher_ref["instance"] = None
        loop = asyncio.get_running_loop()
        new_w = WorkspaceWatcher(config, loop, do_scan)
        new_w.start()
        watcher_ref["instance"] = new_w

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await db.connect()
        await orchestrator.reconcile_orphaned_runs()
        await goal_orchestrator.recover_interrupted_campaigns()
        await do_scan()
        await restart_watcher()
        scheduler.start()
        try:
            yield
        finally:
            await broadcast_event(None)
            await scheduler.stop()
            if watcher_ref["instance"] is not None:
                watcher_ref["instance"].stop()
            await goal_orchestrator.shutdown()
            await orchestrator.shutdown()
            await db.close()

    app = FastAPI(
        title="Agent Hub",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.config = config
    app.state.db = db
    app.state.orchestrator = orchestrator
    app.state.goal_orchestrator = goal_orchestrator
    app.state.scheduler = scheduler
    app.state.csrf_token = csrf_token
    app.state.do_scan = do_scan

    @app.middleware("http")
    async def local_security_middleware(request: Request, call_next):
        host_header = request.headers.get("host", "")
        hostname = host_header.split(":")[0].strip("[]").lower()
        if hostname and hostname not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "Forbidden host header"}, status_code=403)

        origin = request.headers.get("origin")
        if origin and not _is_local_origin(origin):
            return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)

        # Require CSRF token on mutating browser requests that carry an Origin header
        if origin and request.method in ("POST", "PUT", "PATCH", "DELETE"):
            sent = request.headers.get("x-agent-hub-token")
            if sent != csrf_token:
                return JSONResponse({"detail": "Missing or invalid CSRF token"}, status_code=403)

        return await call_next(request)

    @app.get("/api/health", response_model=HealthStatus)
    async def get_health() -> HealthStatus:
        runners = detect_coding_clis(config)
        lf_ok = await check_langfuse_reachable(config.langfuse_base_url)
        scheds = await db.list_schedules()
        active_schedules = sum(1 for s in scheds if s.enabled)
        svc = get_service_status()
        return HealthStatus(
            status="ok",
            version=__version__,
            roots=[str(r) for r in config.roots],
            global_dirs=[str(g) for g in config.global_dirs] if config.include_global_dirs else [],
            runners=runners,
            langfuse_url=config.langfuse_base_url,
            langfuse_reachable=lf_ok,
            active_runs=orchestrator.active_count,
            active_schedules=active_schedules,
            active_goals=goal_orchestrator.active_count,
            needs_onboarding=config.needs_onboarding,
            service_status=svc,
        )

    async def _build_workspace_config_info() -> WorkspaceConfigInfo:
        repos = await db.list_repos()
        details: list[WorkspaceRootDetail] = []
        for root in config.roots:
            resolved = root.expanduser().resolve()
            cnt = 0
            for repo in repos:
                rp = Path(repo.path).resolve()
                if rp == resolved or resolved in rp.parents:
                    cnt += 1
            details.append(
                WorkspaceRootDetail(
                    path=str(resolved),
                    exists=resolved.is_dir(),
                    repo_count=cnt,
                )
            )
        return WorkspaceConfigInfo(
            roots=[str(r.expanduser().resolve()) for r in config.roots],
            root_details=details,
            include_global_dirs=config.include_global_dirs,
            global_dirs=[str(g) for g in config.global_dirs],
            config_path=str(config.effective_config_path),
            needs_onboarding=config.needs_onboarding,
            onboarding_completed=config.onboarding_completed,
            suggested_dirs=suggest_workspace_dirs(config.roots),
        )

    @app.get("/api/brains", response_model=BrainsResponse)
    async def get_brains(env_profile: str | None = Query(default=None)) -> BrainsResponse:
        return await asyncio.to_thread(detect_brains, config, env_profile=env_profile)

    @app.post("/api/cli-tools/probe", response_model=CliProbeResponse)
    async def post_probe_cli_tool(req: CliProbeRequest) -> CliProbeResponse:
        return await asyncio.to_thread(probe_cli_binary, req.binary, req.base_args)

    @app.post("/api/cli-tools")
    async def post_register_cli_tool(req: RegisterCliToolRequest):
        try:
            asset_id, manifest_path = await asyncio.to_thread(register_cli_tool, config, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        scan_counts = await do_scan()
        asset = await db.get_asset(asset_id)
        return {
            "asset": asset.model_dump() if asset else None,
            "asset_id": asset_id,
            "manifest_path": str(manifest_path),
            "scan": scan_counts,
        }

    @app.get("/api/workspace/config", response_model=WorkspaceConfigInfo)
    async def get_workspace_config() -> WorkspaceConfigInfo:
        return await _build_workspace_config_info()

    @app.get("/api/workspace/browse", response_model=DirectoryBrowseResponse)
    async def browse_workspace_dirs(path: str | None = Query(default=None)) -> DirectoryBrowseResponse:
        target = Path(path).expanduser().resolve() if path else Path.home().resolve()
        if not target.exists() or not target.is_dir():
            raise HTTPException(status_code=400, detail=f"Directory does not exist: {target}")
        monitored = {r.expanduser().resolve() for r in config.roots}
        entries: list[DirectoryBrowseItem] = []
        try:
            children = sorted(target.iterdir(), key=lambda p: p.name.lower())
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=f"Permission denied reading {target}") from exc
        for child in children:
            if child.name.startswith("."):
                continue
            try:
                if not child.is_dir():
                    continue
                resolved_child = child.resolve()
            except OSError:
                continue
            entries.append(
                DirectoryBrowseItem(
                    name=child.name,
                    path=str(resolved_child),
                    is_git=(resolved_child / ".git").exists(),
                    already_monitored=resolved_child in monitored,
                )
            )
            if len(entries) >= 200:
                break
        parent = str(target.parent) if target.parent != target else None
        return DirectoryBrowseResponse(
            current_path=str(target),
            parent_path=parent,
            entries=entries,
        )

    @app.put("/api/workspace/roots")
    async def update_workspace_roots(req: WorkspaceRootsUpdateRequest):
        cleaned: list[Path] = []
        seen: set[Path] = set()
        for raw_p in req.roots:
            txt = raw_p.strip()
            if not txt:
                continue
            resolved = Path(txt).expanduser().resolve()
            if not resolved.exists() or not resolved.is_dir():
                raise HTTPException(
                    status_code=400,
                    detail=f"Folder does not exist or is not a directory: {raw_p}",
                )
            if resolved not in seen:
                seen.add(resolved)
                cleaned.append(resolved)

        config.roots = cleaned
        if req.include_global_dirs is not None:
            config.include_global_dirs = req.include_global_dirs
        if req.complete_onboarding:
            config.onboarding_completed = True
        config.roots_managed_in_ui = True
        save_config(config)

        scan_counts = await do_scan()
        await restart_watcher()
        info = await _build_workspace_config_info()
        return {"workspace": info.model_dump(), "scan": scan_counts}

    @app.post("/api/workspace/onboarding/dismiss")
    async def dismiss_onboarding():
        config.onboarding_completed = True
        save_config(config)
        return await _build_workspace_config_info()

    @app.get("/api/service/status")
    async def api_service_status():
        return get_service_status()

    @app.get("/api/session")
    async def get_session() -> dict[str, str]:
        return {"csrf_token": csrf_token}

    @app.post("/api/scan")
    async def trigger_scan() -> dict[str, int]:
        return await do_scan()

    # --- Repositories ---
    @app.get("/api/repos")
    async def list_repos():
        return await db.list_repos()

    @app.get("/api/repos/{repo_id}")
    async def get_repo_detail(repo_id: str):
        repo = await db.get_repo(repo_id)
        if repo is None:
            raise HTTPException(status_code=404, detail="Repository not found")
        assets = await db.list_assets(repo_id=repo_id)
        runs = [r for r in await db.list_runs(limit=50) if r.target_repo_id == repo_id]
        return {"repo": repo, "assets": assets, "runs": runs}

    @app.post("/api/repos/bootstrap")
    async def bootstrap_new_repo(req: BootstrapRepoRequest):
        try:
            created_path = await bootstrap_repo(config, db, req)
        except SecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        await do_scan()
        repos = await db.list_repos()
        matched = next((r for r in repos if r.path == str(created_path.resolve())), None)
        return {"path": str(created_path), "repo": matched}

    # --- Assets ---
    @app.get("/api/assets")
    async def list_assets(
        kind: str | None = Query(default=None),
        repo_id: str | None = Query(default=None),
        scope: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ):
        return await db.list_assets(kind=kind, repo_id=repo_id, scope=scope, q=q)

    @app.get("/api/assets/{asset_id}")
    async def get_asset_detail(asset_id: str):
        asset = await db.get_asset(asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        links = [lnk for lnk in await db.list_links() if lnk.source_asset_id == asset_id or lnk.source_path == asset.path]
        content = None
        entry_path = None
        try:
            p, content = read_asset_content(config, asset)
            entry_path = str(p)
        except Exception:
            pass
        return {"asset": asset, "entry_path": entry_path, "content": content, "links": links}

    @app.put("/api/assets/{asset_id}/content")
    async def put_asset_content(asset_id: str, req: UpdateContentRequest):
        asset = await db.get_asset(asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        try:
            saved = update_asset_content(config, asset, req.content)
        except SecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await do_scan()
        return {"saved_path": str(saved), "status": "ok"}

    @app.post("/api/assets/{asset_id}/attach")
    async def post_attach_asset(asset_id: str, req: AttachAssetRequest):
        asset = await db.get_asset(asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        try:
            links = await attach_asset(config, db, asset, req)
        except SecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await do_scan()
        return {"links": links}

    # --- Links & Drift ---
    @app.get("/api/links")
    async def get_links():
        return await db.list_links()

    @app.post("/api/links/{link_id}/sync")
    async def post_sync_link(link_id: str):
        try:
            updated = await sync_link(config, db, link_id)
        except SecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await do_scan()
        return updated

    @app.delete("/api/links/{link_id}")
    async def delete_link_endpoint(link_id: str):
        try:
            await remove_link(config, db, link_id)
        except SecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await do_scan()
        return {"deleted": link_id}

    # --- Env Profiles ---
    @app.get("/api/env-profiles")
    async def get_env_profiles():
        return list_env_profiles(config)

    # --- Run Templates ---
    @app.get("/api/templates")
    async def list_templates():
        return await db.list_templates()

    @app.get("/api/templates/{template_id}")
    async def get_template(template_id: str):
        tpl = await db.get_template(template_id)
        if tpl is None:
            raise HTTPException(status_code=404, detail="Template not found")
        return tpl

    @app.post("/api/templates")
    async def create_template(req: TemplateCreateRequest):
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

    @app.put("/api/templates/{template_id}")
    async def update_template(template_id: str, req: TemplateUpdateRequest):
        existing = await db.get_template(template_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Template not found")
        updates = req.model_dump(exclude_unset=True)
        updates["updated_at"] = local_now().isoformat()
        return await db.update_template(template_id, **updates)

    @app.delete("/api/templates/{template_id}")
    async def delete_template(template_id: str):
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

    @app.post("/api/templates/{template_id}/run")
    async def run_template_now(template_id: str, req: TemplateRunRequest | None = None):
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
            return await orchestrator.start_run(run_req)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Schedules ---
    @app.get("/api/schedules")
    async def list_schedules():
        return await db.list_schedules()

    @app.post("/api/schedules/preview")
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

    @app.post("/api/schedules")
    async def create_schedule(req: ScheduleCreateRequest):
        if req.target_repo_id:
            repo = await db.get_repo(req.target_repo_id)
            if repo is None:
                raise HTTPException(status_code=404, detail=f"Repository not found: {req.target_repo_id}")
        try:
            return await scheduler.create(req)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/schedules/{schedule_id}")
    async def update_schedule(schedule_id: str, req: ScheduleUpdateRequest):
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

    @app.post("/api/schedules/{schedule_id}/toggle")
    async def toggle_schedule(schedule_id: str):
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

    @app.post("/api/schedules/{schedule_id}/run-now")
    async def run_schedule_now(schedule_id: str):
        try:
            run = await scheduler.trigger_now(schedule_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return run

    @app.delete("/api/schedules/{schedule_id}")
    async def delete_schedule(schedule_id: str):
        existing = await db.get_schedule(schedule_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Schedule not found")
        await db.delete_schedule(schedule_id)
        return {"deleted": schedule_id}

    # --- Runs ---
    @app.get("/api/runs")
    async def list_runs(limit: int = Query(default=100, ge=1, le=500)):
        return await db.list_runs(limit=limit)

    @app.post("/api/runs")
    async def create_run(req: RunRequest):
        try:
            record = await orchestrator.start_run(req)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return record

    @app.get("/api/runs/{run_id}")
    async def get_run_detail(run_id: str):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        artifacts = orchestrator.list_artifacts(run)
        return {"run": run, "artifacts": artifacts}

    @app.get("/api/runs/{run_id}/log")
    async def get_run_log(run_id: str, download: bool = Query(default=False)):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        lp = Path(run.log_path)
        if download:
            if lp.is_file():
                return FileResponse(
                    path=str(lp),
                    filename=f"{run_id}.log",
                    media_type="text/plain; charset=utf-8",
                    content_disposition_type="attachment",
                )
            return PlainTextResponse(
                "",
                headers={"Content-Disposition": f'attachment; filename="{run_id}.log"'},
            )
        content = lp.read_text(encoding="utf-8", errors="replace") if lp.is_file() else ""
        return PlainTextResponse(content)

    @app.get("/api/security/capabilities")
    async def get_security_capabilities():
        return detect_security_capabilities()

    @app.get("/api/runs/{run_id}/events")
    async def get_run_events(run_id: str):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return orchestrator.read_events(run)

    @app.get("/api/runs/{run_id}/os-audit")
    async def get_run_os_audit(
        run_id: str,
        category: str | None = Query(default=None),
        severity: str | None = Query(default=None),
        include_system: bool = Query(default=False),
        download: bool = Query(default=False),
    ):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        summary, events = orchestrator.read_os_audit(
            run, category=category, severity=severity, include_system=include_system
        )
        payload = {
            "run_id": run.id,
            "security_profile": run.security_profile,
            "sandbox_backend": run.sandbox_backend,
            "network_policy": run.network_policy,
            "summary": summary.model_dump(),
            "alerts": [e.model_dump() for e in events if e.severity in ("warning", "high")],
            "events": [e.model_dump() for e in events],
        }
        if download:
            import json as _json

            return Response(
                content=_json.dumps(payload, indent=2),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{run_id}-os-audit.json"'},
            )
        return payload

    @app.get("/api/runs/{run_id}/data-shared")
    async def get_run_data_shared(run_id: str, download: bool = Query(default=False)):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        data = await orchestrator.get_data_shared(run)
        if download:
            import json as _json

            return Response(
                content=_json.dumps(data, indent=2),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{run_id}-data-shared.json"'},
            )
        return data

    @app.get("/api/runs/{run_id}/audit-report")
    async def get_run_audit_report(
        run_id: str,
        fmt: str = Query(default="md", alias="format"),
        download: bool = Query(default=True),
    ):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        data_shared = await orchestrator.get_data_shared(run)
        summary, events = orchestrator.read_os_audit(run, include_system=False)
        if fmt == "json":
            import json as _json

            bundle = {
                "run": run.model_dump(),
                "os_audit": {"summary": summary.model_dump(), "events": [e.model_dump() for e in events]},
                "data_shared": data_shared,
            }
            headers = (
                {"Content-Disposition": f'attachment; filename="{run_id}-audit-report.json"'}
                if download
                else {}
            )
            return Response(
                content=_json.dumps(bundle, indent=2),
                media_type="application/json",
                headers=headers,
            )
        md = render_audit_report_markdown(
            run,
            data_shared=data_shared,
            os_summary=summary.model_dump(),
            os_events=[e.model_dump() for e in events],
        )
        headers = (
            {"Content-Disposition": f'attachment; filename="{run_id}-audit-report.md"'}
            if download
            else {}
        )
        return PlainTextResponse(md, headers=headers)

    @app.post("/api/runs/{run_id}/input")
    async def post_run_input(run_id: str, req: RunInputRequest):
        try:
            return await orchestrator.send_input(
                run_id, req.message, auto_approve=req.auto_approve
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/finish")
    async def post_finish_run_session(run_id: str):
        try:
            return await orchestrator.finish_session(run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel_run(run_id: str):
        ok = await orchestrator.cancel_run(run_id)
        return {"cancelled": ok}

    @app.get("/api/runs/{run_id}/diff")
    async def get_run_diff(run_id: str):
        try:
            return await orchestrator.get_diff(run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/runs/{run_id}/worktree/apply")
    async def apply_run_worktree(run_id: str):
        try:
            applied = await orchestrator.apply_worktree(run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await do_scan()
        return {"applied": applied}

    @app.post("/api/runs/{run_id}/worktree/discard")
    async def discard_run_worktree(run_id: str):
        try:
            await orchestrator.discard_worktree(run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"discarded": True}

    @app.get("/api/runs/{run_id}/artifacts")
    async def list_run_artifacts(run_id: str):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return orchestrator.list_artifacts(run)

    @app.get("/api/runs/{run_id}/artifacts-zip")
    async def download_all_run_artifacts(run_id: str):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        adir = Path(run.artifact_dir).resolve()
        if not adir.is_dir():
            raise HTTPException(status_code=404, detail="No artifacts found for this run")
        files = [p for p in sorted(adir.rglob("*")) if p.is_file()]
        if not files:
            raise HTTPException(status_code=404, detail="No artifacts found for this run")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fpath in files:
                zf.write(fpath, arcname=fpath.relative_to(adir).as_posix())
        return Response(
            content=buf.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{run_id}-artifacts.zip"',
            },
        )

    @app.get("/api/runs/{run_id}/artifacts/{relpath:path}")
    async def read_run_artifact(
        run_id: str,
        relpath: str,
        download: bool = Query(default=False),
    ):
        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        try:
            fpath, text = orchestrator.read_artifact(run, relpath)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if download:
            return FileResponse(
                path=str(fpath),
                filename=fpath.name,
                content_disposition_type="attachment",
            )
        return PlainTextResponse(text)

    # --- WebSockets ---
    @app.websocket("/api/events")
    async def ws_events(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if origin and not _is_local_origin(origin):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=64)
        event_subscribers.add(q)
        try:
            while True:
                msg = await q.get()
                if msg is None:
                    await websocket.close(code=1001)
                    break
                await websocket.send_json(msg)
        except WebSocketDisconnect:
            pass
        finally:
            event_subscribers.discard(q)

    @app.websocket("/api/runs/{run_id}/stream")
    async def ws_run_stream(websocket: WebSocket, run_id: str):
        origin = websocket.headers.get("origin")
        if origin and not _is_local_origin(origin):
            await websocket.close(code=1008)
            return
        run = await db.get_run(run_id)
        if run is None:
            await websocket.close(code=1008)
            return
        await websocket.accept()

        # Subscribe BEFORE replaying log to avoid missing chunks
        q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=512)
        active = orchestrator.get_active(run_id)
        if active is not None:
            active.subscribers.add(q)

        try:
            replay_len = 0
            lp = Path(run.log_path)
            if lp.is_file():
                existing = lp.read_text(encoding="utf-8", errors="replace")
                replay_len = len(existing)
                if existing:
                    await websocket.send_json({"type": "replay", "data": existing})

            existing_events = orchestrator.read_events(run)
            replayed_seq = existing_events[-1].seq if existing_events else 0
            if existing_events:
                await websocket.send_json(
                    {
                        "type": "replay_events",
                        "events": [e.model_dump() for e in existing_events],
                    }
                )

            if active is None:
                latest = await db.get_run(run_id)
                await websocket.send_json(
                    {
                        "type": "exit",
                        "status": latest.status if latest else run.status,
                        "exit_code": latest.exit_code if latest else run.exit_code,
                        "session_id": latest.session_id if latest else run.session_id,
                    }
                )
                return

            while True:
                event = await q.get()
                if event is None:
                    break
                if event.get("type") == "output" and isinstance(event.get("end_offset"), int):
                    end_offset = event["end_offset"]
                    data = str(event.get("data") or "")
                    start_offset = end_offset - len(data)
                    if end_offset <= replay_len:
                        continue
                    if start_offset < replay_len:
                        data = data[replay_len - start_offset :]
                        event = {**event, "data": data}
                    replay_len = end_offset
                elif event.get("type") == "event" and isinstance(event.get("event"), dict):
                    seq = event["event"].get("seq")
                    if isinstance(seq, int):
                        if seq <= replayed_seq:
                            continue
                        replayed_seq = seq
                await websocket.send_json(event)
        except WebSocketDisconnect:
            pass
        finally:
            if active is not None:
                active.subscribers.discard(q)

    @app.websocket("/api/runs/{run_id}/pty")
    async def ws_run_pty(websocket: WebSocket, run_id: str):
        origin = websocket.headers.get("origin")
        if origin and not _is_local_origin(origin):
            await websocket.close(code=1008)
            return
        run = await db.get_run(run_id)
        if run is None:
            await websocket.close(code=1008)
            return
        await websocket.accept()

        q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=512)
        active = orchestrator.get_active(run_id)
        if active is not None:
            active.subscribers.add(q)

        async def _sender() -> None:
            replay_len = 0
            lp = Path(run.log_path)
            if lp.is_file():
                existing = lp.read_text(encoding="utf-8", errors="replace")
                replay_len = len(existing)
                if existing:
                    await websocket.send_json({"type": "output", "data": existing})
            if active is None:
                latest = await db.get_run(run_id)
                await websocket.send_json(
                    {
                        "type": "exit",
                        "status": latest.status if latest else run.status,
                        "exit_code": latest.exit_code if latest else run.exit_code,
                    }
                )
                return
            while True:
                event = await q.get()
                if event is None:
                    break
                if event.get("type") == "output" and isinstance(event.get("end_offset"), int):
                    end_offset = event["end_offset"]
                    data = str(event.get("data") or "")
                    start_offset = end_offset - len(data)
                    if end_offset <= replay_len:
                        continue
                    if start_offset < replay_len:
                        data = data[replay_len - start_offset :]
                        event = {**event, "data": data}
                    replay_len = end_offset
                await websocket.send_json(event)

        async def _receiver() -> None:
            while True:
                msg = await websocket.receive_json()
                mtype = msg.get("type")
                if mtype == "input" and isinstance(msg.get("data"), str):
                    orchestrator.write_pty_input(run_id, msg["data"])
                elif mtype == "resize":
                    rows = int(msg.get("rows", 28))
                    cols = int(msg.get("cols", 110))
                    orchestrator.resize_pty(run_id, rows, cols)

        sender_task = asyncio.create_task(_sender())
        receiver_task = asyncio.create_task(_receiver())
        try:
            _done, pending = await asyncio.wait(
                [sender_task, receiver_task], return_when=asyncio.FIRST_COMPLETED
            )
            for p in pending:
                p.cancel()
        except WebSocketDisconnect:
            sender_task.cancel()
            receiver_task.cancel()
        finally:
            if active is not None:
                active.subscribers.discard(q)

    # --- ARTEX-Inspired Dual-Graph Goal Orchestrator Endpoints ---
    @app.get("/api/capabilities/installable")
    async def get_installable_capabilities():
        assets = await db.list_assets()
        return list_installable_capabilities(assets)

    @app.get("/api/goals")
    async def list_goals(limit: int = Query(default=100, ge=1, le=500)):
        return await db.list_goals(limit=limit)

    @app.post("/api/goals")
    async def create_goal(req: GoalCreateRequest):
        try:
            return await goal_orchestrator.create_campaign(req)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/goals/{campaign_id}", response_model=GoalDetailResponse)
    async def get_goal_detail(campaign_id: str) -> GoalDetailResponse:
        try:
            return await goal_orchestrator.get_detail(campaign_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/goals/{campaign_id}")
    async def delete_goal(campaign_id: str):
        try:
            await goal_orchestrator.cancel_campaign(campaign_id)
        except FileNotFoundError:
            pass
        await db.delete_goal(campaign_id)
        return {"deleted": campaign_id}

    @app.patch("/api/goals/{campaign_id}/intents/{intent_id}")
    async def patch_goal_intent(campaign_id: str, intent_id: str, req: GoalIntentUpdateRequest):
        try:
            return await goal_orchestrator.update_intent(campaign_id, intent_id, req)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/replan")
    async def replan_goal(campaign_id: str, req: GoalReplanRequest):
        try:
            return await goal_orchestrator.revise_plan(campaign_id, req.feedback)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/approve")
    async def approve_goal(campaign_id: str, req: GoalApproveRequest | None = None):
        try:
            return await goal_orchestrator.approve_and_start(campaign_id, req)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/installs/{install_id}/approve")
    async def approve_goal_install(
        campaign_id: str,
        install_id: str,
        req: GoalInstallApproveRequest | None = None,
    ):
        try:
            return await goal_orchestrator.approve_install_request(
                campaign_id,
                install_id,
                confirm_package_name=req.confirm_package_name if req else None,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/installs/{install_id}/reject")
    async def reject_goal_install(campaign_id: str, install_id: str):
        try:
            return await goal_orchestrator.reject_install_request(campaign_id, install_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/pause")
    async def pause_goal(campaign_id: str):
        try:
            return await goal_orchestrator.pause_campaign(campaign_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/resume")
    async def resume_goal(campaign_id: str):
        try:
            return await goal_orchestrator.resume_campaign(campaign_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/cancel")
    async def cancel_goal(campaign_id: str):
        try:
            return await goal_orchestrator.cancel_campaign(campaign_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/continue")
    async def continue_goal(campaign_id: str, req: GoalContinueRequest):
        try:
            return await goal_orchestrator.continue_campaign(campaign_id, req)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/checkpoint")
    async def checkpoint_goal(campaign_id: str, req: GoalCheckpointRequest | None = None):
        try:
            return await goal_orchestrator.save_manual_checkpoint(
                campaign_id, label=req.label if req else ""
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/goals/{campaign_id}/state")
    async def get_goal_state(campaign_id: str):
        try:
            return await goal_orchestrator.get_saved_state(campaign_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/goals/{campaign_id}/plan.md", response_class=PlainTextResponse)
    async def get_goal_plan_md(campaign_id: str) -> PlainTextResponse:
        try:
            md = await goal_orchestrator.get_execution_plan_markdown(campaign_id)
            return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/goals/{campaign_id}/traces/search")
    async def search_goal_traces(campaign_id: str, q: str = Query(default="")):
        try:
            return await goal_orchestrator.search_traces(campaign_id, q)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/worktree/apply")
    async def apply_goal_worktrees(campaign_id: str):
        try:
            applied = await goal_orchestrator.apply_campaign_worktrees(campaign_id)
            return {"applied": applied}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/goals/{campaign_id}/worktree/discard")
    async def discard_goal_worktrees(campaign_id: str):
        try:
            ok = await goal_orchestrator.discard_campaign_worktrees(campaign_id)
            return {"discarded": ok}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.websocket("/api/goals/{campaign_id}/stream")
    async def ws_goal_stream(websocket: WebSocket, campaign_id: str):
        origin = websocket.headers.get("origin")
        if origin and not _is_local_origin(origin):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        q = goal_orchestrator.subscribe(campaign_id)
        try:
            while True:
                msg = await q.get()
                await websocket.send_json(msg)
        except WebSocketDisconnect:
            pass
        finally:
            goal_orchestrator.unsubscribe(campaign_id, q)

    # --- Static Frontend SPA (when built) ---
    web_dist = _find_web_dist()
    if web_dist is not None:
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            candidate = (web_dist / full_path).resolve()
            if full_path and candidate.is_file() and web_dist.resolve() in candidate.parents:
                return FileResponse(str(candidate))
            return FileResponse(str(web_dist / "index.html"))

    return app
