"""API routes for searching GitHub repositories, previewing READMEs, importing skills, and cloning repos into Skills/MCP Agents."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from agent_hub.github_skills import (
    SearchMode,
    SearchSort,
    SecurityRiskError,
    WrapperKind,
    clone_github_repo_and_build_capability,
    fetch_github_repo_file,
    import_github_skill_or_agent,
    preview_github_skill_repo,
    search_github_skill_repos,
)
from agent_hub.models import GoalPlaybookRecord, GoalPlaybookStage
from agent_hub.policy import PolicyViolationError
from agent_hub.scanner import utc_now_iso

router = APIRouter(tags=["github-skills"])


class GitHubSkillImportRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=250)
    kind: Literal["skill", "subagent"] = "skill"
    source_mode: Literal["native", "synthesize"] = "synthesize"
    source_path: str | None = Field(default=None, max_length=300)
    supporting_files: list[str] | None = None
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    content_md: str | None = Field(default=None, max_length=120_000)
    overwrite: bool = False
    allow_risky: bool = False
    pin_for_all_goals: bool = False
    repo_ids: list[str] = Field(default_factory=list)


class GitHubRepoCloneBuildRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=250)
    wrapper_kind: WrapperKind = "auto"
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    overwrite: bool = False
    allow_risky: bool = False
    pin_for_all_goals: bool = False
    repo_ids: list[str] = Field(default_factory=list)


@router.get("/api/github/skills/search")
async def api_search_github_skills(
    request: Request,
    q: str = Query(default="", max_length=200),
    mode: SearchMode = Query(default="smart"),
    sort: SearchSort = Query(default="relevance"),
    limit: int = Query(default=15, ge=1, le=30),
) -> dict[str, Any]:
    try:
        local_repos = await request.app.state.db.list_repos()
        return await search_github_skill_repos(
            request.app.state.config,
            q=q,
            mode=mode,
            sort=sort,
            limit=limit,
            local_repos=local_repos,
        )
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/github/skills/preview")
async def api_preview_github_skill_repo(
    request: Request,
    repo: str = Query(min_length=3, max_length=250),
) -> dict[str, Any]:
    try:
        local_repos = await request.app.state.db.list_repos()
        return await preview_github_skill_repo(
            request.app.state.config,
            repo=repo,
            local_repos=local_repos,
        )
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/github/skills/file")
async def api_fetch_github_repo_file(
    request: Request,
    repo: str = Query(min_length=3, max_length=250),
    path: str = Query(min_length=1, max_length=300),
    ref: str | None = Query(default=None, max_length=120),
) -> dict[str, Any]:
    try:
        return await fetch_github_repo_file(
            request.app.state.config, repo=repo, path=path, ref=ref
        )
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/api/github/skills/import")
async def api_import_github_skill_or_agent(
    request: Request,
    req: GitHubSkillImportRequest,
) -> dict[str, Any]:
    try:
        result = await import_github_skill_or_agent(
            request.app.state.config,
            repo=req.repo,
            kind=req.kind,
            source_mode=req.source_mode,
            source_path=req.source_path,
            supporting_files=req.supporting_files,
            name=req.name,
            description=req.description,
            content_md=req.content_md,
            overwrite=req.overwrite,
            allow_risky=req.allow_risky,
        )
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SecurityRiskError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    scan_counts = await request.app.state.do_scan()
    asset = await request.app.state.db.get_asset(result["asset_id"])
    playbook: GoalPlaybookRecord | None = None
    if req.pin_for_all_goals:
        now = utc_now_iso()
        cap_name = (asset.name if asset else (req.name or req.repo.split("/")[-1])).strip()
        existing_pb = await request.app.state.db.get_goal_playbook_by_asset(result["asset_id"])
        pb = GoalPlaybookRecord(
            id=existing_pb.id if existing_pb else f"pb_{uuid.uuid4().hex[:10]}",
            name=cap_name,
            description=(asset.description if asset else (req.description or ""))[:400],
            source_repo=req.repo,
            asset_id=result["asset_id"],
            asset_name=cap_name,
            stages=[
                GoalPlaybookStage(
                    id="apply",
                    title=f"Apply {cap_name} Methodology",
                    objective_template=f"Follow the {cap_name} skill guidelines for: {{{{goal_prompt}}}}",
                    anchor=f"playbook:{cap_name.lower()}:apply",
                    run_mode="agent",
                    allow_edits=True,
                    depends_on_prev=False,
                    acceptance_criteria=[f"Deliverables satisfy {cap_name} methodology"],
                ),
                GoalPlaybookStage(
                    id="verify",
                    title="Verify & Summarize",
                    objective_template=f"Verify outputs and tests against {cap_name} standards for: {{{{goal_prompt}}}}",
                    anchor=f"playbook:{cap_name.lower()}:verify",
                    run_mode="agent",
                    allow_edits=False,
                    depends_on_prev=True,
                    acceptance_criteria=["Verification checks pass cleanly"],
                ),
            ],
            instructions=f"Use pinned skill '{cap_name}' imported from {req.repo} across all stages.",
            is_default=True,
            repo_ids=list(req.repo_ids),
            created_at=existing_pb.created_at if existing_pb else now,
            updated_at=now,
        )
        playbook = await request.app.state.db.upsert_goal_playbook(pb)
    return {
        **result,
        "asset": asset.model_dump() if asset else None,
        "playbook": playbook.model_dump() if playbook else None,
        "scan": scan_counts,
    }


@router.post("/api/github/skills/clone")
async def api_clone_github_repo_and_build(
    request: Request,
    req: GitHubRepoCloneBuildRequest,
) -> dict[str, Any]:
    try:
        local_repos = await request.app.state.db.list_repos()
        result = await clone_github_repo_and_build_capability(
            request.app.state.config,
            repo=req.repo,
            db=request.app.state.db,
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
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    scan_counts = await request.app.state.do_scan()
    asset = await request.app.state.db.get_asset(result["asset_id"])
    cloned_repo = await request.app.state.db.get_repo(result["cloned_repo_id"])
    playbook: GoalPlaybookRecord | None = None
    if req.pin_for_all_goals:
        now = utc_now_iso()
        cap_name = (asset.name if asset else (req.name or result["source_repo"].split("/")[-1])).strip()
        existing_pb = await request.app.state.db.get_goal_playbook_by_asset(result["asset_id"])
        stages = [GoalPlaybookStage(**s) for s in (result.get("playbook_stages") or [])]
        pb = GoalPlaybookRecord(
            id=existing_pb.id if existing_pb else f"pb_{uuid.uuid4().hex[:10]}",
            name=cap_name,
            description=(asset.description if asset else (req.description or ""))[:400],
            source_repo=result["source_repo"],
            asset_id=result["asset_id"],
            asset_name=cap_name,
            mcp_server_id=result.get("mcp_server_id"),
            stages=stages,
            instructions=str(result.get("playbook_instructions") or ""),
            is_default=True,
            repo_ids=list(req.repo_ids),
            created_at=existing_pb.created_at if existing_pb else now,
            updated_at=now,
        )
        playbook = await request.app.state.db.upsert_goal_playbook(pb)
    return {
        **result,
        "asset": asset.model_dump() if asset else None,
        "cloned_repo": cloned_repo.model_dump() if cloned_repo else None,
        "playbook": playbook.model_dump() if playbook else None,
        "scan": scan_counts,
    }
