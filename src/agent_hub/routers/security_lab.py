"""Security Lab & Agent Quarantine routes: Agent Intake/Trust Scorecards, MCP/Skill Auditor, SARIF Findings Hub & Security Arsenal."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from agent_hub.arena import build_arena_scorecard, launch_arena_match
from agent_hub.models import (
    GoalCreateRequest,
    GoalInstallRequestRecord,
    IsolationMode,
    RunRequest,
    SandboxBackendPreference,
    SecurityProfile,
)
from agent_hub.quarantine import (
    compute_static_trust_score,
    quarantine_intake_source,
    scan_text_for_risks,
)
from agent_hub.runner.capability_installer import (
    CAPABILITY_BY_ID,
    install_capability_request,
    list_installable_capabilities,
)
from agent_hub.sarif_hub import (
    ingest_sarif_payload,
    summarize_findings,
    sync_findings_from_runs,
)
from agent_hub.scanner import scan_workspace, utc_now_iso

router = APIRouter()


class QuarantineIntakeRequest(BaseModel):
    name: str = ""
    source_ref: str = Field(min_length=1)
    source_type: Literal["auto", "local", "git"] = "auto"


class TrialVerdictRequest(BaseModel):
    trust_tier: Literal["quarantined", "sandbox_only", "approved", "rejected"]
    verdict_notes: str = ""


class AuditTextRequest(BaseModel):
    filename: str = "SKILL.md"
    content: str = Field(min_length=1)


class SarifIngestRequest(BaseModel):
    repo_name: str = "Workspace"
    source_run_id: str | None = None
    sarif: dict[str, Any]


class FindingPatchRequest(BaseModel):
    status: Literal["open", "suppressed", "fixed"]
    suppression_reason: str = ""


class TrialProbeRequest(BaseModel):
    cli_command: str | None = None
    cli_base_args: list[str] = Field(default_factory=list)
    security_profile: SecurityProfile = "safe_sandbox"
    sandbox_backend: SandboxBackendPreference = "auto"


class ArenaCandidateInput(BaseModel):
    label: str = ""
    adapter: Literal["coding-cli", "cli-agent", "cli-engine"] = "coding-cli"
    run_mode: Literal["direct", "agent"] | None = None
    runner_cli: str | None = None
    brain_id: str | None = None
    model: str | None = None
    cli_command: str | None = None
    cli_base_args: list[str] = Field(default_factory=list)
    cli_auth_passthrough: bool = True


class ArenaCreateRequest(BaseModel):
    title: str = ""
    target_repo_id: str | None = None
    target_path: str | None = None
    prompt: str = Field(min_length=1)
    candidates: list[ArenaCandidateInput] = Field(min_length=2, max_length=4)
    security_profile: SecurityProfile = "safe_sandbox"
    isolation_mode: IsolationMode | None = None
    sandbox_backend: SandboxBackendPreference = "auto"
    allow_edits: bool = True


class ArenaWinnerRequest(BaseModel):
    winner_run_id: str = Field(min_length=1)
    notes: str = ""
    apply_worktree: bool = False


# ---------------------------------------------------------------------------
# Phase B: Agent Quarantine Lab
# ---------------------------------------------------------------------------


@router.get("/api/quarantine/trials")
async def api_list_trials(request: Request) -> list[dict[str, Any]]:
    return await request.app.state.db.list_agent_trials(limit=100)


@router.post("/api/quarantine/intake")
async def api_quarantine_intake(request: Request, req: QuarantineIntakeRequest) -> dict[str, Any]:
    try:
        trial = await asyncio.to_thread(
            quarantine_intake_source,
            request.app.state.config,
            name=req.name,
            source_ref=req.source_ref,
            source_type=req.source_type,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await request.app.state.db.upsert_agent_trial(trial)
    return trial


@router.post("/api/quarantine/trials/{trial_id}/verdict")
async def api_update_trial_verdict(
    request: Request, trial_id: str, req: TrialVerdictRequest
) -> dict[str, Any]:
    db = request.app.state.db
    trial = await db.get_agent_trial(trial_id)
    if trial is None:
        raise HTTPException(status_code=404, detail="Agent trial not found")
    trial["trust_tier"] = req.trust_tier
    if req.verdict_notes.strip():
        trial["verdict_notes"] = req.verdict_notes.strip()
    trial["updated_at"] = utc_now_iso()
    await db.upsert_agent_trial(trial)
    return trial


@router.delete("/api/quarantine/trials/{trial_id}")
async def api_delete_trial(request: Request, trial_id: str) -> dict[str, str]:
    await request.app.state.db.delete_agent_trial(trial_id)
    return {"deleted": trial_id}


@router.post("/api/quarantine/trials/{trial_id}/probe")
async def api_probe_trial(
    request: Request, trial_id: str, req: TrialProbeRequest
) -> dict[str, Any]:
    """Launch a 1-click sandboxed live probe run against a quarantined agent folder and link the run_id."""
    db = request.app.state.db
    orch = request.app.state.orchestrator
    trial = await db.get_agent_trial(trial_id)
    if trial is None:
        raise HTTPException(status_code=404, detail="Agent trial not found")
    q_path = Path(trial["quarantine_path"]).expanduser().resolve()
    if not q_path.exists():
        raise HTTPException(status_code=404, detail=f"Quarantine path missing on disk: {q_path}")

    cli_cmd = (req.cli_command or "").strip()
    cli_args = list(req.cli_base_args)
    if not cli_cmd:
        cli_cmd = sys.executable
        cli_args = ["-m", "agent_hub.builtin_tools.mcp_skill_auditor", str(q_path)]

    run_req = RunRequest(
        adapter="coding-cli",
        run_mode="direct",
        cli_command=cli_cmd,
        cli_base_args=cli_args,
        target_path=str(q_path),
        isolation_mode="direct",
        exec_mode="stream",
        security_profile=req.security_profile,
        sandbox_backend=req.sandbox_backend,
        cli_auth_passthrough=False,
    )
    try:
        run_rec = await orch.start_run(run_req)
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    run_ids = list(trial.get("run_ids") or [])
    if run_rec.id not in run_ids:
        run_ids.append(run_rec.id)
    trial["run_ids"] = run_ids
    trial["updated_at"] = utc_now_iso()
    await db.upsert_agent_trial(trial)
    return {"trial": trial, "run": run_rec.model_dump()}


@router.post("/api/quarantine/audit-text")
async def api_audit_text(req: AuditTextRequest) -> dict[str, Any]:
    findings = scan_text_for_risks(req.content, relpath=req.filename, is_doc_or_schema=True)
    score, rec_tier = compute_static_trust_score(findings)
    return {
        "filename": req.filename,
        "trust_score": score,
        "recommended_tier": rec_tier,
        "findings_count": len(findings),
        "findings": findings,
    }


# ---------------------------------------------------------------------------
# Phase C: Unified SARIF 2.1.0 Security Findings Hub
# ---------------------------------------------------------------------------


@router.get("/api/security/findings")
async def api_list_security_findings(
    request: Request,
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    repo_name: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=1000),
) -> dict[str, Any]:
    db = request.app.state.db
    all_findings = await db.list_security_findings(limit=1000)
    filtered = await db.list_security_findings(
        status=status, severity=severity, repo_name=repo_name, limit=limit
    )
    return {
        "summary": summarize_findings(all_findings),
        "findings": filtered,
    }


@router.post("/api/security/sarif/ingest")
async def api_ingest_sarif(request: Request, req: SarifIngestRequest) -> dict[str, Any]:
    return await ingest_sarif_payload(
        request.app.state.db,
        req.sarif,
        repo_name=req.repo_name,
        source_run_id=req.source_run_id,
    )


@router.post("/api/security/sarif/sync-runs")
async def api_sync_sarif_runs(request: Request) -> dict[str, Any]:
    db = request.app.state.db
    runs = await db.list_runs(limit=200)
    stats = await sync_findings_from_runs(db, runs)
    all_findings = await db.list_security_findings(limit=1000)
    return {**stats, "summary": summarize_findings(all_findings)}


@router.patch("/api/security/findings/{finding_id}")
async def api_patch_finding(
    request: Request, finding_id: str, req: FindingPatchRequest
) -> dict[str, Any]:
    updated = await request.app.state.db.update_security_finding_status(
        finding_id, status=req.status, suppression_reason=req.suppression_reason.strip()
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Security finding not found")
    return updated


@router.post("/api/security/findings/{finding_id}/remediate")
async def api_remediate_finding(request: Request, finding_id: str):
    db = request.app.state.db
    go = request.app.state.goal_orchestrator
    finding = await db.get_security_finding(finding_id)
    if finding is None:
        raise HTTPException(status_code=404, detail="Security finding not found")

    repos = await db.list_repos()
    matched_repo = next(
        (r for r in repos if r.name.lower() == str(finding["repo_name"]).lower()), None
    )
    loc = f"{finding['file_path']}:{finding['start_line']}" if finding["file_path"] else finding["repo_name"]
    prompt = (
        f"Remediate security finding [{finding['severity'].upper()}] `{finding['rule_id']}` "
        f"(detected by {finding['tool_name']}) at `{loc}`: {finding['message']}. "
        f"Fix the issue cleanly in an isolated worktree, add a regression test if applicable, "
        f"and re-verify the fix passes with zero security findings."
    )
    goal_req = GoalCreateRequest(
        title=f"Fix {finding['rule_id']} in {finding['repo_name']}"[:72],
        goal_prompt=prompt,
        target_repo_ids=[matched_repo.id] if matched_repo else [],
        security_profile="safe_sandbox",
        allow_edits=True,
        auto_approve_adaptive=False,
    )
    return await go.create_campaign(goal_req)


# ---------------------------------------------------------------------------
# Phase C: Security Arsenal (1-Click Built-in & Vetted Security Capabilities)
# ---------------------------------------------------------------------------


@router.get("/api/security/arsenal")
async def api_security_arsenal(request: Request) -> list[dict[str, Any]]:
    assets = await request.app.state.db.list_assets()
    all_caps = list_installable_capabilities(assets)
    sec_tags = {"security", "quarantine", "sast", "sca", "iac", "sarif", "mcp", "red-team", "owasp", "appsec"}
    return [c for c in all_caps if sec_tags.intersection(set(c.get("tags") or []))]


@router.post("/api/security/arsenal/{capability_id}/install")
async def api_install_security_capability(request: Request, capability_id: str) -> dict[str, Any]:
    spec = CAPABILITY_BY_ID.get(capability_id)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown capability: {capability_id}")

    rec = GoalInstallRequestRecord(
        id=f"secinst_{spec.id}",
        campaign_id="security_lab",
        phase=1,
        capability_id=spec.id,
        name=spec.name,
        kind=spec.kind,
        install_kind=spec.install_kind,
        vetted=True,
        description=spec.description,
        reason="Installed from Security Lab Arsenal",
        package_manager=spec.package_manager,
        package_name=spec.package_name,
        binary=spec.binary,
        base_args=list(spec.base_args),
        network_hosts=list(spec.network_hosts),
        status="installing",
        created_at=utc_now_iso(),
    )
    try:
        asset_id, output = await asyncio.to_thread(
            install_capability_request, request.app.state.config, rec
        )
        repos, assets = await asyncio.to_thread(scan_workspace, request.app.state.config)
        await request.app.state.db.replace_catalog(repos, assets)
        await request.app.state.orchestrator.publish_global_event("security_lab", "catalog_updated")
        return {"installed": True, "capability_id": spec.id, "asset_id": asset_id, "output": output}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Phase D: Side-by-Side Multi-Agent A/B Arena
# ---------------------------------------------------------------------------


@router.get("/api/arena/matches")
async def api_list_arena_matches(request: Request) -> list[dict[str, Any]]:
    db = request.app.state.db
    orch = request.app.state.orchestrator
    matches = await db.list_arena_matches(limit=30)
    return [await build_arena_scorecard(db, orch, m) for m in matches]


@router.post("/api/arena/matches")
async def api_create_arena_match(request: Request, req: ArenaCreateRequest) -> dict[str, Any]:
    try:
        return await launch_arena_match(
            db=request.app.state.db,
            orchestrator=request.app.state.orchestrator,
            title=req.title,
            target_repo_id=req.target_repo_id,
            target_path=req.target_path,
            prompt=req.prompt,
            candidates=[c.model_dump() for c in req.candidates],
            security_profile=req.security_profile,
            isolation_mode=req.isolation_mode,
            sandbox_backend=req.sandbox_backend,
            allow_edits=req.allow_edits,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/arena/matches/{match_id}")
async def api_get_arena_match(request: Request, match_id: str) -> dict[str, Any]:
    db = request.app.state.db
    orch = request.app.state.orchestrator
    match = await db.get_arena_match(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Arena match not found")
    return await build_arena_scorecard(db, orch, match)


@router.post("/api/arena/matches/{match_id}/winner")
async def api_pick_arena_winner(
    request: Request, match_id: str, req: ArenaWinnerRequest
) -> dict[str, Any]:
    db = request.app.state.db
    orch = request.app.state.orchestrator
    match = await db.get_arena_match(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Arena match not found")
    valid_ids = {e.get("run_id") for e in match.get("entries", [])}
    if req.winner_run_id not in valid_ids:
        raise HTTPException(status_code=400, detail="Selected winner_run_id does not belong to this Arena match")

    applied_result: dict[str, Any] | None = None
    if req.apply_worktree:
        try:
            applied_result = await orch.apply_worktree(req.winner_run_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to apply winner worktree: {exc}") from exc

    match["winner_run_id"] = req.winner_run_id
    if req.notes.strip():
        match["notes"] = req.notes.strip()
    match["updated_at"] = utc_now_iso()
    await db.upsert_arena_match(match)
    scorecard = await build_arena_scorecard(db, orch, match)
    if applied_result is not None:
        scorecard["applied_worktree"] = applied_result
    return scorecard


@router.delete("/api/arena/matches/{match_id}")
async def api_delete_arena_match(request: Request, match_id: str) -> dict[str, str]:
    await request.app.state.db.delete_arena_match(match_id)
    return {"deleted": match_id}
