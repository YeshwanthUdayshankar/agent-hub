"""MCP (Model Context Protocol) Producer Server for Agent Hub.

Exposes Agent Hub's Goal Orchestrator, Capability Registry, and Workspace Knowledge Store
as standard MCP JSON-RPC 2.0 tools so external agents (Claude Code, agy, Gemini CLI, etc.)
can delegate long-horizon sandboxed goals directly to Agent Hub via:
  - HTTP: POST /api/mcp
  - Stdio: `agent-hub mcp`
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from typing import Any

from agent_hub import __version__
from agent_hub.db import HubDatabase
from agent_hub.models import GoalApproveRequest, GoalContinueRequest, GoalCreateRequest
from agent_hub.runner.capability_installer import list_installable_capabilities
from agent_hub.runner.goal_orchestrator import GoalOrchestrator

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_capabilities",
        "description": "List all discovered Agents, CLI Engines, Skills, MCP servers, and installable capabilities in Agent Hub.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "Optional filter: skill, subagent, cli-engine, instruction",
                }
            },
        },
    },
    {
        "name": "create_goal",
        "description": "Create a new Goal Campaign in Agent Hub. The Strategist Planner builds a step-by-step plan and pauses at the human permission gate.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal_prompt": {"type": "string", "description": "High-level goal to plan and achieve"},
                "title": {"type": "string", "description": "Optional campaign title"},
                "parent_campaign_id": {"type": "string", "description": "Optional saved goal ID to carry forward state from"},
                "allow_edits": {"type": "boolean", "default": True},
                "max_tokens_budget": {"type": "integer", "description": "Optional token budget cap"},
            },
            "required": ["goal_prompt"],
        },
    },
    {
        "name": "get_goal",
        "description": "Get full status, execution plan steps, install requests, Knowledge Graph facts, and final report for a Goal Campaign.",
        "inputSchema": {
            "type": "object",
            "properties": {"campaign_id": {"type": "string"}},
            "required": ["campaign_id"],
        },
    },
    {
        "name": "approve_goal",
        "description": "Approve proposed steps (and optionally vetted install requests) to start autonomous sandboxed execution.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "string"},
                "install_all_proposed": {"type": "boolean", "default": False},
            },
            "required": ["campaign_id"],
        },
    },
    {
        "name": "continue_goal",
        "description": "Save current phase state/checkpoint and plan a follow-up goal (append to same campaign or fork a new one).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "string"},
                "next_goal_prompt": {"type": "string"},
                "mode": {"type": "string", "enum": ["append", "fork"], "default": "append"},
            },
            "required": ["campaign_id", "next_goal_prompt"],
        },
    },
    {
        "name": "search_knowledge",
        "description": "Search Agent Hub's persistent Workspace Knowledge Store for previously verified facts across all goals.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keyword"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
]


async def handle_mcp_jsonrpc(
    payload: dict[str, Any],
    *,
    db: HubDatabase,
    goal_orchestrator: GoalOrchestrator,
) -> dict[str, Any] | None:
    """Handle a single MCP JSON-RPC 2.0 request dict and return the response dict (or None for notifications)."""
    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    params = payload.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-hub", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        try:
            result_obj = await _dispatch_tool(
                tool_name, args, db=db, goal_orchestrator=goal_orchestrator
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result_obj, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


async def _dispatch_tool(
    tool_name: str,
    args: dict[str, Any],
    *,
    db: HubDatabase,
    goal_orchestrator: GoalOrchestrator,
) -> Any:
    if tool_name == "list_capabilities":
        kind = args.get("kind")
        assets = await db.list_assets(kind=str(kind) if kind else None)
        mcp_srvs = await db.list_mcp_servers()
        installable = list_installable_capabilities(assets)
        return {
            "assets": [
                {"id": a.id, "kind": a.kind, "name": a.name, "description": a.description, "scope": a.scope}
                for a in assets
            ],
            "mcp_servers": [
                {"id": s.id, "name": s.name, "transport": s.transport, "tools": [t.get("name") for t in s.tools]}
                for s in mcp_srvs
                if s.enabled
            ],
            "installable_capabilities": [c for c in installable if not c.get("already_installed")],
        }

    if tool_name == "create_goal":
        req = GoalCreateRequest(
            goal_prompt=str(args.get("goal_prompt") or ""),
            title=str(args.get("title") or ""),
            parent_campaign_id=args.get("parent_campaign_id"),
            allow_edits=bool(args.get("allow_edits", True)),
            max_tokens_budget=args.get("max_tokens_budget"),
        )
        created = await goal_orchestrator.create_campaign(req)
        return created.model_dump()

    if tool_name == "get_goal":
        cid = str(args.get("campaign_id") or "")
        detail = await goal_orchestrator.get_detail(cid)
        return detail.model_dump()

    if tool_name == "approve_goal":
        cid = str(args.get("campaign_id") or "")
        req = GoalApproveRequest(
            install_all_proposed=bool(args.get("install_all_proposed", False)),
        )
        updated = await goal_orchestrator.approve_and_start(cid, req)
        return updated.model_dump()

    if tool_name == "continue_goal":
        cid = str(args.get("campaign_id") or "")
        req = GoalContinueRequest(
            next_goal_prompt=str(args.get("next_goal_prompt") or ""),
            mode="fork" if str(args.get("mode") or "append") == "fork" else "append",
        )
        updated = await goal_orchestrator.continue_campaign(cid, req)
        return updated.model_dump()

    if tool_name == "search_knowledge":
        q = str(args.get("query") or "").strip() or None
        limit = max(1, min(100, int(args.get("limit") or 20)))
        items = await db.list_workspace_knowledge(query=q, limit=limit)
        return [it.model_dump() for it in items]

    raise ValueError(f"Unknown Agent Hub MCP tool: {tool_name}")


def run_stdio_bridge(server_url: str = "http://127.0.0.1:8765/api/mcp") -> int:
    """Stdio JSON-RPC 2.0 MCP bridge forwarding calls to the local Agent Hub daemon."""
    for raw_line in sys.stdin:
        ln = raw_line.strip()
        if not ln:
            continue
        try:
            payload = json.loads(ln)
        except json.JSONDecodeError:
            continue
        req = urllib.request.Request(
            server_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = resp.read().decode("utf-8", errors="replace").strip()
                if body:
                    print(body, flush=True)
        except urllib.error.URLError as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {
                    "code": -32000,
                    "message": f"Agent Hub server unreachable at {server_url}: {exc.reason}",
                },
            }
            print(json.dumps(err_resp), flush=True)
    return 0
