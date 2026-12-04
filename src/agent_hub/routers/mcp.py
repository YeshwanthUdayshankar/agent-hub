from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from agent_hub.mcp_guard import (
    McpRugPullError,
    delete_mcp_server_pins,
    load_all_mcp_pins,
    load_mcp_alerts,
    pin_mcp_server_tools,
    resolve_mcp_alert,
    resolve_server_alerts,
    run_mcp_rug_pull_selftest,
    verify_mcp_tools,
)
from agent_hub.mcp_server import handle_mcp_jsonrpc
from agent_hub.models import McpServerCreateRequest, McpServerRecord
from agent_hub.runner.capability_installer import sanitize_network_hosts
from agent_hub.runner.mcp_client import call_mcp_tool, discover_mcp_tools, validate_mcp_command
from agent_hub.scanner import utc_now_iso

router = APIRouter(tags=["mcp"])


async def _broadcast_mcp_alert(request: Request, server_id: str, status: str) -> None:
    try:
        fn = getattr(request.app.state, "broadcast_event", None)
        if fn is not None:
            await fn({"type": "run_updated", "run_id": server_id, "status": status})
    except Exception:
        pass


@router.get("/api/mcp-servers")
async def list_mcp_servers(request: Request):
    return await request.app.state.db.list_mcp_servers()


@router.post("/api/mcp-servers")
async def create_mcp_server(request: Request, req: McpServerCreateRequest):
    if req.transport == "stdio":
        try:
            clean_cmd = validate_mcp_command(req.command)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        url = None
    else:
        if not req.url or not req.url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="MCP HTTP server requires an http:// or https:// URL.")
        clean_cmd = []
        url = req.url.strip()

    now = utc_now_iso()
    srv = McpServerRecord(
        id=f"mcp_{uuid.uuid4().hex[:10]}",
        name=req.name.strip(),
        transport=req.transport,
        command=clean_cmd,
        url=url,
        env_profile=req.env_profile,
        network_allowlist=sanitize_network_hosts(req.network_allowlist),
        description=req.description.strip(),
        enabled=req.enabled,
        created_at=now,
        updated_at=now,
    )
    try:
        tools = await asyncio.to_thread(discover_mcp_tools, request.app.state.config, srv)
        srv.tools = tools
        srv.last_synced_at = utc_now_iso()
        srv.last_error = None
        pin_mcp_server_tools(request.app.state.config, srv.id, srv.name, tools)
    except Exception as exc:
        srv.last_error = str(exc)[:600]

    await request.app.state.db.upsert_mcp_server(srv)
    return srv


@router.post("/api/mcp-servers/{server_id}/sync")
async def sync_mcp_server(request: Request, server_id: str):
    db = request.app.state.db
    srv = await db.get_mcp_server(server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    try:
        tools = await asyncio.to_thread(discover_mcp_tools, request.app.state.config, srv)
        ok, alert = verify_mcp_tools(
            request.app.state.config,
            server_id=srv.id,
            server_name=srv.name,
            live_tools=tools,
            blocked_at_call=False,
        )
        if not ok and alert is not None:
            srv.last_error = (
                f"BLOCKED (MCP Rug-Pull Guard): tool '{alert.tool_name}' mutated schema/description "
                f"({alert.change_kind}). Inspect diff and Re-Pin or Disable server."
            )
            await _broadcast_mcp_alert(request, srv.id, "mcp_rug_pull")
        else:
            srv.tools = tools
            srv.last_synced_at = utc_now_iso()
            srv.last_error = None
    except Exception as exc:
        srv.last_error = str(exc)[:600]
    srv.updated_at = utc_now_iso()
    await db.upsert_mcp_server(srv)
    return srv


@router.post("/api/mcp-servers/{server_id}/repin")
async def repin_mcp_server(request: Request, server_id: str):
    """Explicitly approve & re-pin an MCP server's live tool SHA-256 manifest."""
    db = request.app.state.db
    srv = await db.get_mcp_server(server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    try:
        tools = await asyncio.to_thread(discover_mcp_tools, request.app.state.config, srv)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to contact MCP server: {exc}") from exc
    pin = pin_mcp_server_tools(request.app.state.config, srv.id, srv.name, tools)
    srv.tools = tools
    srv.last_synced_at = utc_now_iso()
    srv.last_error = None
    srv.updated_at = utc_now_iso()
    await db.upsert_mcp_server(srv)
    await _broadcast_mcp_alert(request, srv.id, "mcp_repinned")
    return {"server": srv.model_dump(), "pin": pin.model_dump()}


@router.post("/api/mcp-servers/{server_id}/disable")
async def disable_mcp_server(request: Request, server_id: str):
    db = request.app.state.db
    srv = await db.get_mcp_server(server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    srv.enabled = False
    srv.updated_at = utc_now_iso()
    await db.upsert_mcp_server(srv)
    resolve_server_alerts(request.app.state.config, server_id, new_status="server_disabled")
    await _broadcast_mcp_alert(request, srv.id, "mcp_disabled")
    return srv


@router.post("/api/mcp-servers/{server_id}/call")
async def invoke_mcp_server_tool(
    request: Request, server_id: str, payload: dict[str, Any]
):
    db = request.app.state.db
    srv = await db.get_mcp_server(server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    if not srv.enabled:
        raise HTTPException(status_code=403, detail=f"MCP server '{srv.name}' is disabled.")
    tool_name = str(payload.get("name") or "").strip()
    if not tool_name:
        raise HTTPException(status_code=400, detail="Tool name is required")
    args = payload.get("arguments") or {}
    try:
        text, is_error = await asyncio.to_thread(
            call_mcp_tool, request.app.state.config, srv, tool_name, args
        )
        return {"output": text, "is_error": is_error}
    except McpRugPullError as exc:
        await _broadcast_mcp_alert(request, srv.id, "mcp_rug_pull")
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/mcp-servers/{server_id}")
async def delete_mcp_server(request: Request, server_id: str):
    await request.app.state.db.delete_mcp_server(server_id)
    delete_mcp_server_pins(request.app.state.config, server_id)
    return {"deleted": server_id}


@router.get("/api/security/mcp-guard")
async def get_mcp_guard_status(request: Request):
    cfg = request.app.state.config
    servers = await request.app.state.db.list_mcp_servers()
    pins = load_all_mcp_pins(cfg)
    alerts = load_mcp_alerts(cfg)
    open_by_srv: dict[str, int] = {}
    for a in alerts:
        if a.status == "open":
            open_by_srv[a.server_id] = open_by_srv.get(a.server_id, 0) + 1

    server_rows: list[dict[str, Any]] = []
    for srv in servers:
        pin = pins.get(srv.id)
        open_cnt = open_by_srv.get(srv.id, 0)
        if not srv.enabled:
            status = "disabled"
        elif open_cnt > 0:
            status = "rug_pull_blocked"
        elif pin is not None:
            status = "verified"
        else:
            status = "unpinned"
        server_rows.append(
            {
                "server_id": srv.id,
                "name": srv.name,
                "transport": srv.transport,
                "enabled": srv.enabled,
                "tool_count": len(srv.tools),
                "status": status,
                "manifest_sha256": pin.manifest_sha256 if pin else None,
                "pinned_at": pin.pinned_at if pin else None,
                "open_alerts_count": open_cnt,
                "last_error": srv.last_error,
            }
        )

    return {
        "servers": server_rows,
        "alerts": [a.model_dump() for a in alerts[:50]],
        "open_alerts_count": sum(1 for a in alerts if a.status == "open"),
    }


@router.post("/api/security/mcp-guard/alerts/{alert_id}/resolve")
async def api_resolve_mcp_alert(request: Request, alert_id: str):
    updated = resolve_mcp_alert(request.app.state.config, alert_id, new_status="resolved")
    if updated is None:
        raise HTTPException(status_code=404, detail="MCP alert not found")
    return updated.model_dump()


@router.post("/api/security/mcp-guard/selftest")
async def api_mcp_guard_selftest(request: Request):
    return await asyncio.to_thread(run_mcp_rug_pull_selftest, request.app.state.config)


# --- MCP Producer Endpoint (POST /api/mcp) ---
@router.post("/api/mcp")
async def mcp_producer_endpoint(request: Request, payload: dict[str, Any]):
    resp = await handle_mcp_jsonrpc(
        payload,
        db=request.app.state.db,
        goal_orchestrator=request.app.state.goal_orchestrator,
    )
    if resp is None:
        return Response(status_code=204)
    return resp
