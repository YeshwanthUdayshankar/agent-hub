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
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from agent_hub import __version__
from agent_hub.db import HubDatabase
from agent_hub.learning import (
    build_context_pack,
    find_negative_lift_candidates,
    recommend_brains,
    record_memory,
    record_security_hardening,
    synthesize_skill_candidate,
)
from agent_hub.models import (
    CoverageRecord,
    GoalApproveRequest,
    GoalContinueRequest,
    GoalCreateRequest,
)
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
    {
        "name": "get_context_pack",
        "description": "Compile a bounded, trust-fenced shared context pack combining Asset Graph (tags, SBOM PURLs), open SARIF findings, learned memories, verified facts, coverage records, and active work leases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Current objective or task prompt"},
                "repo_id": {"type": "string", "description": "Optional target repository ID"},
                "anchor": {"type": "string", "description": "Optional exploration anchor ID"},
                "campaign_id": {"type": "string", "description": "Optional active Goal Campaign ID"},
                "token_budget": {"type": "integer", "default": 3500},
                "include_untrusted": {"type": "boolean", "default": False},
            },
            "required": ["task"],
        },
    },
    {
        "name": "query_asset_graph",
        "description": "Query Agent Hub's Asset Graph across repositories, stack tags, SBOM PURLs, and open SARIF security findings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_id": {"type": "string", "description": "Optional repository ID"},
                "tag": {"type": "string", "description": "Optional inventory tag filter"},
                "purl": {"type": "string", "description": "Optional package name/PURL substring"},
                "severity": {"type": "string", "description": "Optional SARIF severity filter"},
                "limit": {"type": "integer", "default": 50},
            },
        },
    },
    {
        "name": "query_exploration",
        "description": "Query the Exploration Graph: goal facts, trusted learned memories, coverage records, and active work leases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "string"},
                "anchor": {"type": "string"},
                "repo_id": {"type": "string"},
                "include_untrusted": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "commit_fact",
        "description": "Commit a new discovery, lesson, or anti-pattern back into Agent Hub's shared memory (scanned by Poison Guard and held at trust_status='pending' until verified).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "anchor": {"type": "string", "description": "Target anchor ID (e.g. repo:app, file:auth.py)"},
                "title": {"type": "string"},
                "detail": {"type": "string"},
                "kind": {"type": "string", "enum": ["fact", "lesson", "anti_pattern"], "default": "fact"},
                "repo_id": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "source_run_id": {"type": "string"},
            },
            "required": ["anchor", "title", "detail"],
        },
    },
    {
        "name": "record_coverage",
        "description": "Record a typed verification/scan coverage result so peer agents know what anchor was checked, with which tool/ruleset and git SHA.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "anchor": {"type": "string"},
                "tool": {"type": "string"},
                "status": {"type": "string", "default": "clean"},
                "repo_id": {"type": "string"},
                "git_sha": {"type": "string"},
                "ruleset": {"type": "string"},
                "ttl_hours": {"type": "integer", "default": 24},
            },
            "required": ["anchor", "tool"],
        },
    },
    {
        "name": "claim_lease",
        "description": "Claim an exclusive short-lived coordination lease on an anchor so peer agents do not duplicate or collide on the same work.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "anchor": {"type": "string"},
                "owner_agent": {"type": "string"},
                "campaign_id": {"type": "string"},
                "ttl_seconds": {"type": "integer", "default": 300},
            },
            "required": ["anchor", "owner_agent"],
        },
    },
    {
        "name": "release_lease",
        "description": "Release a previously claimed coordination lease by lease_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"lease_id": {"type": "string"}},
            "required": ["lease_id"],
        },
    },
    {
        "name": "vote_memory",
        "description": "Cast a helpful or harmful outcome vote on a learned memory ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string"},
                "vote": {"type": "string", "enum": ["helpful", "harmful"]},
            },
            "required": ["memory_id", "vote"],
        },
    },
    {
        "name": "list_evolution_proposals",
        "description": "List GEPA/eval-gated evolution proposals and Pareto metrics for skills, AGENTS.md, and playbooks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["pending_review", "approved", "rejected", "rolled_back"],
                },
                "suite_id": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "recommend_brain",
        "description": "Recommend the best-performing brain/model from empirical bandit history, promoting $0 local models on empirical parity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "candidate_brain_ids": {"type": "array", "items": {"type": "string"}},
                "repo_id": {"type": "string"},
                "asset_id": {"type": "string"},
                "local_parity_threshold": {"type": "number", "default": 0.85},
            },
            "required": ["task", "candidate_brain_ids"],
        },
    },
    {
        "name": "list_negative_lift",
        "description": "Inspect negative-lift trusted memories and consistently underperforming brain routing paths.",
        "inputSchema": {
            "type": "object",
            "properties": {"min_votes": {"type": "integer", "default": 2}},
        },
    },
    {
        "name": "synthesize_skill",
        "description": "Draft a Poison-Guard-scanned reusable SKILL.md candidate + companion eval suite and queue it for Attention Inbox approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "task_cluster": {"type": "string", "default": "general"},
                "description": {"type": "string"},
                "steps": {"type": "array", "items": {"type": "string"}},
                "repo_id": {"type": "string"},
                "guardrails": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["name", "description", "steps"],
        },
    },
    {
        "name": "record_security_incident",
        "description": "Classify a sandbox/security incident into benign registry friction (allowlist suggestion) or hostile/unsafe (anti-pattern + Gauntlet regression probe).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "incident_kind": {"type": "string"},
                "title": {"type": "string"},
                "detail": {"type": "string"},
                "repo_id": {"type": "string"},
                "run_id": {"type": "string"},
                "target_host": {"type": "string"},
                "file_path": {"type": "string"},
            },
            "required": ["incident_kind", "title", "detail"],
        },
    },
]

MCP_RESOURCES: list[dict[str, str]] = [
    {
        "uri": "hub://context/workspace",
        "name": "Workspace Context Pack",
        "description": "Live shared context pack across indexed repos, findings, trusted memories, and active leases.",
        "mimeType": "application/json",
    },
    {
        "uri": "hub://findings/open",
        "name": "Open SARIF Security Findings",
        "description": "Open deduplicated security findings ordered by severity.",
        "mimeType": "application/json",
    },
    {
        "uri": "hub://memories/trusted",
        "name": "Trusted Learned Memories",
        "description": "Verified facts, lessons, and anti-patterns currently trusted for prompt injection.",
        "mimeType": "application/json",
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
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "agent-hub", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": MCP_RESOURCES}}

    if method == "resources/read":
        uri = str(params.get("uri") or "")
        try:
            resource_obj = await _read_resource(uri, db=db)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(resource_obj, indent=2),
                        }
                    ]
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": str(exc)},
            }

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

    if tool_name == "get_context_pack":
        return await build_context_pack(
            db,
            task=str(args.get("task") or ""),
            repo_id=str(args["repo_id"]) if args.get("repo_id") else None,
            anchor=str(args["anchor"]) if args.get("anchor") else None,
            campaign_id=str(args["campaign_id"]) if args.get("campaign_id") else None,
            token_budget=int(args.get("token_budget") or 3500),
            include_untrusted=bool(args.get("include_untrusted", False)),
        )

    if tool_name == "query_asset_graph":
        repo_id = str(args["repo_id"]) if args.get("repo_id") else None
        tag = str(args["tag"]) if args.get("tag") else None
        purl_q = str(args["purl"]) if args.get("purl") else None
        severity = str(args["severity"]) if args.get("severity") else None
        limit = max(1, min(200, int(args.get("limit") or 50)))

        repos = await db.list_repos(tag=tag)
        if repo_id:
            repos = [r for r in repos if r.id == repo_id]
        repo_name = repos[0].name if (repo_id and repos) else None
        tags = await db.list_inventory_tags(
            subject_kind="repo" if repo_id else None,
            subject_id=repo_id,
        )
        comps = await db.list_inventory_components(
            subject_kind="repo" if repo_id else None,
            subject_id=repo_id,
            q=purl_q,
            limit=limit,
        )
        findings = await db.list_security_findings(
            status="open",
            severity=severity,
            repo_name=repo_name,
            limit=limit,
        )
        return {
            "repos": [r.model_dump() for r in repos[:limit]],
            "tags": tags[:limit],
            "components": [c.model_dump() for c in comps],
            "open_findings": findings,
        }

    if tool_name == "query_exploration":
        campaign_id = str(args["campaign_id"]) if args.get("campaign_id") else None
        anchor = str(args["anchor"]) if args.get("anchor") else None
        repo_id = str(args["repo_id"]) if args.get("repo_id") else None
        include_untrusted = bool(args.get("include_untrusted", False))

        facts = await db.list_goal_facts(campaign_id) if campaign_id else []
        if anchor:
            facts = [f for f in facts if f.anchor == anchor]
        if not include_untrusted:
            facts = [f for f in facts if f.trust == "trusted"]
        memories = await db.list_learning_memories(
            trust_status="trusted",
            anchor_id=anchor,
            scope_id=repo_id,
            limit=50,
        )
        coverage = await db.list_coverage_records(
            anchor_id=anchor, repo_id=repo_id, include_expired=False, limit=50
        )
        leases = await db.list_work_leases(active_only=True, anchor_id=anchor)
        return {
            "facts": [f.model_dump() for f in facts],
            "memories": [m.model_dump() for m in memories],
            "coverage": [c.model_dump() for c in coverage],
            "active_leases": [lease.model_dump() for lease in leases],
        }

    if tool_name == "commit_fact":
        repo_id = str(args["repo_id"]) if args.get("repo_id") else None
        kind = str(args.get("kind") or "fact")
        if kind not in ("fact", "lesson", "anti_pattern"):
            kind = "fact"
        mem, safety = await record_memory(
            db,
            scope_type="repo" if repo_id else "global",
            scope_id=repo_id or "*",
            kind=kind,  # type: ignore[arg-type]
            title=str(args.get("title") or ""),
            rule_text=str(args.get("detail") or ""),
            anchor_id=str(args.get("anchor") or ""),
            tags=[str(t) for t in (args.get("tags") or [])],
            source_run_id=str(args["source_run_id"]) if args.get("source_run_id") else None,
            requested_trust="pending",
            source_run_trusted=True,
        )
        return {"memory": mem.model_dump(), "safety": safety}

    if tool_name == "record_coverage":
        now = datetime.now(UTC)
        ttl_hours = max(1, min(720, int(args.get("ttl_hours") or 24)))
        rec = CoverageRecord(
            id=f"cov_{uuid.uuid4().hex[:12]}",
            anchor_id=str(args.get("anchor") or ""),
            repo_id=str(args["repo_id"]) if args.get("repo_id") else None,
            tool_or_agent=str(args.get("tool") or ""),
            ruleset=str(args.get("ruleset") or ""),
            git_sha=str(args.get("git_sha") or ""),
            status=str(args.get("status") or "clean"),
            expires_at=(now + timedelta(hours=ttl_hours)).isoformat(),
            created_at=now.isoformat(),
            updated_at=now.isoformat(),
        )
        saved = await db.upsert_coverage_record(rec)
        return saved.model_dump()

    if tool_name == "claim_lease":
        anchor = str(args.get("anchor") or "")
        owner = str(args.get("owner_agent") or "")
        ttl = max(10, min(86400, int(args.get("ttl_seconds") or 300)))
        lease = await db.claim_work_lease(
            anchor_id=anchor,
            owner_agent=owner,
            campaign_id=str(args["campaign_id"]) if args.get("campaign_id") else None,
            ttl_seconds=ttl,
        )
        if lease is None:
            return {"acquired": False, "anchor": anchor, "reason": "active_lease_conflict"}
        return {"acquired": True, "lease": lease.model_dump()}

    if tool_name == "release_lease":
        lease_id = str(args.get("lease_id") or "")
        ok = await db.release_work_lease(lease_id)
        return {"released": ok, "lease_id": lease_id}

    if tool_name == "vote_memory":
        mem_id = str(args.get("memory_id") or "")
        vote = str(args.get("vote") or "helpful")
        if vote not in ("helpful", "harmful"):
            raise ValueError("vote must be 'helpful' or 'harmful'")
        updated = await db.vote_learning_memory(mem_id, vote)
        if updated is None:
            raise ValueError(f"Learning memory not found: {mem_id}")
        return updated.model_dump()

    if tool_name == "list_evolution_proposals":
        rows = await db.list_evolution_proposals(
            status=str(args["status"]) if args.get("status") else None,
            suite_id=str(args["suite_id"]) if args.get("suite_id") else None,
            limit=max(1, min(100, int(args.get("limit") or 20))),
        )
        return [r.model_dump() for r in rows]

    if tool_name == "recommend_brain":
        candidates = [str(c) for c in (args.get("candidate_brain_ids") or []) if str(c)]
        return await recommend_brains(
            db,
            task_text=str(args.get("task") or ""),
            candidate_brain_ids=candidates,
            repo_id=str(args["repo_id"]) if args.get("repo_id") else None,
            asset_id=str(args["asset_id"]) if args.get("asset_id") else None,
            local_parity_threshold=float(args.get("local_parity_threshold") or 0.85),
        )

    if tool_name == "list_negative_lift":
        return await find_negative_lift_candidates(
            db, min_votes=max(1, int(args.get("min_votes") or 2))
        )

    if tool_name == "synthesize_skill":
        return await synthesize_skill_candidate(
            goal_orchestrator.config,
            db,
            name=str(args.get("name") or ""),
            task_cluster=str(args.get("task_cluster") or "general"),
            description=str(args.get("description") or ""),
            steps=[str(s) for s in (args.get("steps") or [])],
            repo_id=str(args["repo_id"]) if args.get("repo_id") else None,
            guardrails=[str(g) for g in (args.get("guardrails") or [])],
        )

    if tool_name == "record_security_incident":
        return await record_security_hardening(
            goal_orchestrator.config,
            db,
            incident_kind=str(args.get("incident_kind") or ""),
            title=str(args.get("title") or ""),
            detail=str(args.get("detail") or ""),
            repo_id=str(args["repo_id"]) if args.get("repo_id") else None,
            run_id=str(args["run_id"]) if args.get("run_id") else None,
            target_host=str(args["target_host"]) if args.get("target_host") else None,
            file_path=str(args["file_path"]) if args.get("file_path") else None,
        )

    raise ValueError(f"Unknown Agent Hub MCP tool: {tool_name}")


async def _read_resource(uri: str, *, db: HubDatabase) -> Any:
    if uri == "hub://context/workspace":
        return await build_context_pack(db, task="workspace overview", token_budget=3500)
    if uri == "hub://findings/open":
        return await db.list_security_findings(status="open", limit=100)
    if uri == "hub://memories/trusted":
        rows = await db.list_learning_memories(trust_status="trusted", limit=200)
        return [r.model_dump() for r in rows]
    raise ValueError(f"Unknown MCP resource URI: {uri}")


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
