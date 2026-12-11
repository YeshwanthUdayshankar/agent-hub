from __future__ import annotations

import asyncio
import io
import secrets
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
from agent_hub.control_plane import ControlPlaneConductor
from agent_hub.db import HubDatabase
from agent_hub.event_router import EventRouterService
from agent_hub.learning import record_human_verdict, record_routing_outcome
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
    HealthStatus,
    RegisterCliToolRequest,
    RunInputRequest,
    RunRequest,
    UpdateContentRequest,
    WorkspaceConfigInfo,
    WorkspaceRootDetail,
    WorkspaceRootsUpdateRequest,
)
from agent_hub.policy import PolicyViolationError
from agent_hub.routers.automation import router as automation_router
from agent_hub.routers.control_plane import router as control_plane_router
from agent_hub.routers.github_skills import router as github_skills_router
from agent_hub.routers.goals import router as goals_router
from agent_hub.routers.inventory import router as inventory_router
from agent_hub.routers.learning import router as learning_router
from agent_hub.routers.mcp import router as mcp_router
from agent_hub.routers.pro import router as pro_router
from agent_hub.routers.security_lab import router as security_lab_router
from agent_hub.routers.super_agent import router as super_agent_router
from agent_hub.runner.adapters import detect_coding_clis
from agent_hub.runner.data_ledger import render_audit_report_markdown
from agent_hub.runner.env_redactor import check_langfuse_reachable
from agent_hub.runner.goal_orchestrator import GoalOrchestrator
from agent_hub.runner.llm_client import set_rate_limit_hook
from agent_hub.runner.orchestrator import RunOrchestrator
from agent_hub.runner.providers import detect_brains, probe_cli_binary, register_cli_tool
from agent_hub.runner.sandbox import detect_security_capabilities
from agent_hub.scanner import WorkspaceWatcher, scan_workspace
from agent_hub.scheduler import ScheduleRunner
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
        Path(__file__).resolve().parent / "_web_dist",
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
    control_plane = ControlPlaneConductor(
        config, db, goal_orchestrator, on_event=broadcast_event
    )
    orchestrator.llm_governor = control_plane.governor
    goal_orchestrator.llm_governor = control_plane.governor
    set_rate_limit_hook(
        lambda telem: control_plane.governor.record_provider_rate_limit(
            telem["brain_id"],
            remaining_pct=telem.get("remaining_pct"),
            reset_at=telem.get("reset_at"),
            label=str(telem.get("label") or ""),
            cooldown_seconds=telem.get("cooldown_seconds"),
        )
    )
    scheduler = ScheduleRunner(db, orchestrator)
    event_router = EventRouterService(config)

    async def do_scan() -> dict[str, int]:
        from agent_hub.inventory_tagger import fingerprint_workspace

        async with scan_lock:
            repos, assets = await asyncio.to_thread(scan_workspace, config)
            await db.replace_catalog(repos, assets)
            mcp_servers = await db.list_mcp_servers()
            inv_tags, inv_comps = await asyncio.to_thread(
                fingerprint_workspace, repos, assets, mcp_servers
            )
            await db.replace_auto_inventory(inv_tags, inv_comps)
        await broadcast_event(
            {
                "type": "catalog_updated",
                "repos": len(repos),
                "assets": len(assets),
                "components": len(inv_comps),
            }
        )
        return {"repos": len(repos), "assets": len(assets), "components": len(inv_comps)}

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
        if config.watch_filesystem:
            await control_plane.start()
        else:
            await control_plane.bootstrap()

        router_task: asyncio.Task[None] | None = None
        if config.watch_filesystem:
            async def _router_watch_loop() -> None:
                try:
                    await event_router.scan_local_watchers(
                        db=db,
                        orchestrator=orchestrator,
                        goal_orchestrator=goal_orchestrator,
                        broadcast_event=broadcast_event,
                    )
                    while True:
                        await asyncio.sleep(45)
                        await event_router.scan_local_watchers(
                            db=db,
                            orchestrator=orchestrator,
                            goal_orchestrator=goal_orchestrator,
                            broadcast_event=broadcast_event,
                        )
                except asyncio.CancelledError:
                    return
                except Exception:
                    return

            router_task = asyncio.create_task(_router_watch_loop())

        try:
            yield
        finally:
            if router_task is not None:
                router_task.cancel()
                try:
                    await router_task
                except Exception:
                    pass
            await broadcast_event(None)
            await control_plane.stop()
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
    app.state.control_plane = control_plane
    app.state.scheduler = scheduler
    app.state.event_router = event_router
    app.state.broadcast_event = broadcast_event
    app.state.csrf_token = csrf_token
    app.state.do_scan = do_scan

    app.include_router(automation_router)
    app.include_router(control_plane_router)
    app.include_router(github_skills_router)
    app.include_router(goals_router)
    app.include_router(inventory_router)
    app.include_router(learning_router)
    app.include_router(mcp_router)
    app.include_router(pro_router)
    app.include_router(security_lab_router)
    app.include_router(super_agent_router)

    @app.middleware("http")
    async def local_security_middleware(request: Request, call_next):
        host_header = request.headers.get("host", "")
        hostname = host_header.split(":")[0].strip("[]").lower()
        if hostname and hostname not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "Forbidden host header"}, status_code=403)

        origin = request.headers.get("origin")
        if origin and not _is_local_origin(origin):
            return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)

        # Require CSRF token on mutating browser requests carrying an Origin header,
        # OR on ALL mutating /api/* requests when `strict_csrf` (AGENT_HUB_STRICT_CSRF=1) is enabled.
        is_mutating = request.method in ("POST", "PUT", "PATCH", "DELETE")
        if is_mutating and (origin or (config.strict_csrf and request.url.path.startswith("/api/"))):
            sent = request.headers.get("x-agent-hub-token")
            if sent != csrf_token:
                return JSONResponse({"detail": "Missing or invalid CSRF token"}, status_code=403)

        return await call_next(request)

    @app.get("/api/health", response_model=HealthStatus)
    async def get_health() -> HealthStatus:
        runners, lf_ok, scheds, svc = await asyncio.gather(
            asyncio.to_thread(detect_coding_clis, config),
            check_langfuse_reachable(config.langfuse_base_url),
            db.list_schedules(),
            asyncio.to_thread(get_service_status),
        )
        active_schedules = sum(1 for s in scheds if s.enabled)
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
    async def list_repos(tag: str | None = Query(default=None)):
        return await db.list_repos(tag=tag)

    @app.get("/api/repos/{repo_id}")
    async def get_repo_detail(repo_id: str):
        repo = await db.get_repo(repo_id)
        if repo is None:
            raise HTTPException(status_code=404, detail="Repository not found")
        assets = await db.list_assets(repo_id=repo_id)
        components = await db.list_inventory_components(subject_kind="repo", subject_id=repo_id)
        runs = [r for r in await db.list_runs(limit=50) if r.target_repo_id == repo_id]
        return {"repo": repo, "assets": assets, "components": components, "runs": runs}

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
        tag: str | None = Query(default=None),
    ):
        return await db.list_assets(kind=kind, repo_id=repo_id, scope=scope, q=q, tag=tag)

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

    # --- Runs ---
    @app.get("/api/runs")
    async def list_runs(limit: int = Query(default=100, ge=1, le=500)):
        return await db.list_runs(limit=limit)

    @app.post("/api/runs")
    async def create_run(req: RunRequest):
        try:
            record = await orchestrator.start_run(req)
        except PolicyViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return record

    @app.get("/api/runs/{run_id}")
    async def get_run_detail(run_id: str):
        from agent_hub.mandate import load_mandate, load_mandate_compliance

        run = await db.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        artifacts = orchestrator.list_artifacts(run)
        rdir = Path(run.log_path).parent if run.log_path else (config.runs_dir / run.id)
        mandate = load_mandate(rdir)
        compliance = load_mandate_compliance(rdir)
        return {
            "run": run,
            "artifacts": artifacts,
            "mandate": mandate.model_dump() if mandate else None,
            "mandate_compliance": compliance.model_dump() if compliance else None,
        }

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
        try:
            await record_human_verdict(
                db, run_id=run_id, verdict="applied", data_dir=config.data_dir
            )
            run_rec = await db.get_run(run_id)
            if run_rec is not None and run_rec.brain_id:
                await record_routing_outcome(
                    db,
                    task_text=run_rec.asset_name or run_rec.prompt or run_rec.id,
                    brain_id=run_rec.brain_id,
                    succeeded=True,
                    repo_id=run_rec.repo_id,
                    asset_id=run_rec.asset_id,
                    human_verdict="applied",
                    cost_usd=float(run_rec.total_cost_usd or 0.0),
                )
        except Exception:
            pass
        await do_scan()
        return {"applied": applied}

    @app.post("/api/runs/{run_id}/worktree/discard")
    async def discard_run_worktree(run_id: str):
        try:
            await orchestrator.discard_worktree(run_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        try:
            await record_human_verdict(
                db, run_id=run_id, verdict="discarded", data_dir=config.data_dir
            )
            run_rec = await db.get_run(run_id)
            if run_rec is not None and run_rec.brain_id:
                await record_routing_outcome(
                    db,
                    task_text=run_rec.asset_name or run_rec.prompt or run_rec.id,
                    brain_id=run_rec.brain_id,
                    succeeded=False,
                    repo_id=run_rec.repo_id,
                    asset_id=run_rec.asset_id,
                    human_verdict="discarded",
                    cost_usd=float(run_rec.total_cost_usd or 0.0),
                )
        except Exception:
            pass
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
