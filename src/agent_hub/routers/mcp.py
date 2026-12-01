from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from agent_hub.mcp_server import handle_mcp_jsonrpc
from agent_hub.models import McpServerCreateRequest, McpServerRecord
from agent_hub.runner.capability_installer import sanitize_network_hosts
from agent_hub.runner.mcp_client import call_mcp_tool, discover_mcp_tools, validate_mcp_command
from agent_hub.scanner import utc_now_iso

router = APIRouter(tags=["mcp"])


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
        srv.tools = tools
        srv.last_synced_at = utc_now_iso()
        srv.last_error = None
    except Exception as exc:
        srv.last_error = str(exc)[:600]
    srv.updated_at = utc_now_iso()
    await db.upsert_mcp_server(srv)
    return srv


@router.post("/api/mcp-servers/{server_id}/call")
async def invoke_mcp_server_tool(
    request: Request, server_id: str, payload: dict[str, Any]
):
    db = request.app.state.db
    srv = await db.get_mcp_server(server_id)
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found")
    tool_name = str(payload.get("name") or "").strip()
    if not tool_name:
        raise HTTPException(status_code=400, detail="Tool name is required")
    args = payload.get("arguments") or {}
    try:
        text, is_error = await asyncio.to_thread(
            call_mcp_tool, request.app.state.config, srv, tool_name, args
        )
        return {"output": text, "is_error": is_error}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/mcp-servers/{server_id}")
async def delete_mcp_server(request: Request, server_id: str):
    await request.app.state.db.delete_mcp_server(server_id)
    return {"deleted": server_id}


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
