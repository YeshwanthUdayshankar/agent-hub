"""Phase 1: Deterministic Inventory Tagging, SBOM Components & Custom Tag API Router."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from agent_hub.inventory_tagger import build_cyclonedx_sbom, fingerprint_workspace
from agent_hub.models import UpdateTagsRequest

router = APIRouter(tags=["inventory"])


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@router.get("/api/inventory/summary")
async def get_inventory_summary(request: Request):
    return await request.app.state.db.get_inventory_summary()


@router.get("/api/inventory/tags")
async def list_inventory_tags(
    request: Request,
    subject_kind: str | None = Query(default=None),
    subject_id: str | None = Query(default=None),
):
    return await request.app.state.db.list_inventory_tags(
        subject_kind=subject_kind, subject_id=subject_id
    )


@router.get("/api/inventory/components")
async def list_inventory_components(
    request: Request,
    subject_kind: str | None = Query(default=None),
    subject_id: str | None = Query(default=None),
    ecosystem: str | None = Query(default=None),
    q: str | None = Query(default=None),
    direct_only: bool = Query(default=False),
    include_private: bool = Query(default=True),
    limit: int = Query(default=500, ge=1, le=5000),
):
    return await request.app.state.db.list_inventory_components(
        subject_kind=subject_kind,
        subject_id=subject_id,
        ecosystem=ecosystem,
        q=q,
        direct_only=direct_only,
        include_private=include_private,
        limit=limit,
    )


@router.get("/api/inventory/sbom")
async def export_cyclonedx_sbom(
    request: Request,
    repo_id: str | None = Query(default=None),
    include_private: bool = Query(default=True),
) -> dict[str, Any]:
    db = request.app.state.db
    scope_name = "agent-hub-workspace"
    if repo_id:
        repo = await db.get_repo(repo_id)
        if repo is None:
            raise HTTPException(status_code=404, detail="Repository not found")
        scope_name = repo.name
        comps = await db.list_inventory_components(
            subject_kind="repo",
            subject_id=repo_id,
            include_private=include_private,
            limit=5000,
        )
    else:
        comps = await db.list_inventory_components(
            include_private=include_private, limit=5000
        )
    return build_cyclonedx_sbom(comps, scope_name=scope_name)


@router.put("/api/repos/{repo_id}/tags")
async def update_repo_custom_tags(
    request: Request, repo_id: str, req: UpdateTagsRequest
):
    db = request.app.state.db
    repo = await db.get_repo(repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not found")
    saved = await db.set_manual_tags(
        "repo", repo_id, req.custom_tags, now_iso=_utc_now()
    )
    updated = await db.get_repo(repo_id)
    return {
        "repo_id": repo_id,
        "custom_tags": saved,
        "tags": updated.tags if updated else saved,
    }


@router.put("/api/assets/{asset_id}/tags")
async def update_asset_custom_tags(
    request: Request, asset_id: str, req: UpdateTagsRequest
):
    db = request.app.state.db
    asset = await db.get_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    saved = await db.set_manual_tags(
        "asset", asset_id, req.custom_tags, now_iso=_utc_now()
    )
    updated = await db.get_asset(asset_id)
    return {
        "asset_id": asset_id,
        "custom_tags": saved,
        "tags": updated.tags if updated else saved,
    }


@router.post("/api/inventory/rescan")
async def rescan_inventory(request: Request):
    db = request.app.state.db
    repos = await db.list_repos()
    assets = await db.list_assets()
    mcp_servers = await db.list_mcp_servers()
    tags, comps = await asyncio.to_thread(
        fingerprint_workspace, repos, assets, mcp_servers
    )
    await db.replace_auto_inventory(tags, comps)
    return await db.get_inventory_summary()
