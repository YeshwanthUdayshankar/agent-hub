"""Security Lab & Agent Quarantine routes: Agent Intake/Trust Scorecards, MCP/Skill Auditor, SARIF Findings Hub & Security Arsenal."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from agent_hub.arena import build_arena_scorecard, launch_arena_match
from agent_hub.attention import (
    acknowledge_attention_item,
    acknowledge_attention_items,
    build_attention_inbox,
)
from agent_hub.audit_bundle import build_signed_audit_bundle
from agent_hub.config import save_config
from agent_hub.gauntlet import run_honey_repo_gauntlet, run_live_sandbox_selftest
from agent_hub.learning import record_human_verdict, record_routing_outcome
from agent_hub.models import (
    GoalCreateRequest,
    GoalInstallRequestRecord,
    IsolationMode,
    RunRequest,
    SandboxBackendPreference,
    SecurityProfile,
)
from agent_hub.notifications import (
    NotificationConfig,
    NotificationFormat,
    _validate_webhook_url,
    load_notification_config,
    mask_webhook_url,
    notifications_config_path,
    save_notification_config,
    send_security_notification,
)
from agent_hub.quarantine import (
    compute_static_trust_score,
    findings_to_sarif,
    quarantine_intake_source,
    scan_intake_directory,
    scan_text_for_risks,
)
from agent_hub.runner.capability_installer import (
    CAPABILITY_BY_ID,
    install_capability_request,
    list_installable_capabilities,
)
from agent_hub.runner.microvm import (
    can_gui_enable_gvisor,
    enable_gvisor_via_pkexec,
    gvisor_apparmor_shell_snippet,
    list_local_container_images,
)
from agent_hub.runner.sandbox import detect_security_capabilities
from agent_hub.runner.worktree import SAFE_GIT_BASE_FLAGS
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
    ephemeral_asset_ids: list[str] = Field(default_factory=list)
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
        cli_args = [
            "-m",
            "agent_hub.builtin_tools.mcp_skill_auditor",
            str(q_path),
            "--out",
            "{{artifact_dir}}",
        ]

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
    res = await ingest_sarif_payload(
        request.app.state.db,
        req.sarif,
        repo_name=req.repo_name,
        source_run_id=req.source_run_id,
    )
    hi_crit = sum(
        1
        for f in (res.get("findings") or [])
        if str(f.get("severity", "")).lower() in ("critical", "high")
    )
    if hi_crit > 0:
        asyncio.create_task(
            send_security_notification(
                request.app.state.config,
                event_type="critical_sarif",
                title=f"{hi_crit} High/Critical SARIF Finding(s) in {req.repo_name}",
                summary=f"Ingested {res.get('ingested_count', 0)} finding(s) into Security Lab SARIF Hub.",
                details={"repo": req.repo_name, "high_or_critical": hi_crit},
            )
        )
    return res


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
    sec_tags = {
        "security",
        "quarantine",
        "sast",
        "sca",
        "iac",
        "sarif",
        "mcp",
        "red-team",
        "owasp",
        "appsec",
        "secrets",
        "compliance",
        "threat-model",
    }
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
    try:
        target_repo_id = match.get("target_repo_id")
        await record_human_verdict(
            db,
            run_id=req.winner_run_id,
            verdict="arena_winner",
            feedback=req.notes.strip() or None,
            repo_id=target_repo_id,
            data_dir=request.app.state.config.data_dir,
        )
        for entry in match.get("entries", []):
            eid = entry.get("run_id")
            if eid and eid != req.winner_run_id:
                await record_human_verdict(
                    db,
                    run_id=str(eid),
                    verdict="arena_loser",
                    repo_id=target_repo_id,
                    data_dir=request.app.state.config.data_dir,
                )
            if eid:
                r_obj = await db.get_run(str(eid))
                b_id = (r_obj.brain_id if r_obj else None) or entry.get("brain_id")
                if b_id:
                    is_win = eid == req.winner_run_id
                    await record_routing_outcome(
                        db,
                        task_text=str(match.get("prompt") or match.get("title") or ""),
                        brain_id=str(b_id),
                        succeeded=(r_obj.status == "succeeded") if r_obj else is_win,
                        repo_id=target_repo_id,
                        asset_id=r_obj.asset_id if r_obj else entry.get("asset_id"),
                        human_verdict="arena_winner" if is_win else "arena_loser",
                        security_incidents=int(r_obj.security_alerts_count or 0) if r_obj else 0,
                        cost_usd=float(r_obj.total_cost_usd or 0.0) if r_obj else 0.0,
                    )
    except Exception:
        pass
    scorecard = await build_arena_scorecard(db, orch, match)
    if applied_result is not None:
        scorecard["applied_worktree"] = applied_result
    return scorecard


@router.delete("/api/arena/matches/{match_id}")
async def api_delete_arena_match(request: Request, match_id: str) -> dict[str, str]:
    await request.app.state.db.delete_arena_match(match_id)
    return {"deleted": match_id}


# ---------------------------------------------------------------------------
# Phase C+: 1-Click Security Playbooks, Ephemeral URL Audits & Webhook Alerts
# ---------------------------------------------------------------------------

SECURITY_PLAYBOOKS: list[dict[str, Any]] = [
    {
        "id": "full-appsec-audit",
        "name": "Full Repo AppSec Audit",
        "category": "AppSec",
        "allow_edits": False,
        "security_profile": "safe_sandbox",
        "description": "Multi-layer SAST, secret hygiene, CVE/SCA, IaC, and MCP/Skill security audit producing prioritized SARIF & Markdown findings.",
        "goal_prompt": (
            "Perform a comprehensive read-only AppSec security audit on the target repository: "
            "check for hardcoded secrets, command/SQL injection, SSRF, insecure auth/CORS/CSRF, "
            "dependency CVEs, IaC misconfigurations, and hidden prompt-injection risks in SKILL.md/MCP configs. "
            "Synthesize all findings by severity (Critical/High/Medium/Low) with exact file:line citations and concrete fixes."
        ),
    },
    {
        "id": "pr-security-gate",
        "name": "Fast PR / Pre-Release Security Gate",
        "category": "CI / PR Gate",
        "allow_edits": False,
        "security_profile": "airgapped",
        "description": "Air-gapped diff-focused security review checking recent changes for leaked secrets, dangerous shell/eval calls, and permission regressions.",
        "goal_prompt": (
            "Run a fast diff-scoped Pre-Release Security Gate on the repository: inspect git status/recent commits, "
            "verify zero committed secrets, zero shell=True / sh -c injections, proper path/origin validation, and clean test status. "
            "Emit a crisp PASS or BLOCK verdict with exact file:line justification."
        ),
    },
    {
        "id": "owasp-api-auth-audit",
        "name": "OWASP API & Auth Boundary Review",
        "category": "API Security",
        "allow_edits": False,
        "security_profile": "safe_sandbox",
        "description": "Deep audit of HTTP/WS routes for BOLA/IDOR, JWT/session flaws, SSRF, CSRF, rate limiting, and injection risks.",
        "goal_prompt": (
            "Audit all API endpoints, authentication/authorization middleware, and outbound HTTP/subprocess calls against "
            "OWASP API Security Top 10 (BOLA/IDOR, broken auth, SSRF, CSRF, injection, mass assignment). "
            "Produce a trust-boundary summary and prioritized remediation list."
        ),
    },
    {
        "id": "dependency-supply-chain-vet",
        "name": "Dependency, CVE & Supply-Chain Vetting",
        "category": "Supply Chain",
        "allow_edits": False,
        "security_profile": "safe_sandbox",
        "description": "Inspects lockfiles, package.json lifecycle hooks, setup.py install code, and known CVEs to produce a safe upgrade plan.",
        "goal_prompt": (
            "Audit repository dependencies and supply-chain manifests (pyproject.toml, requirements, package.json, lockfiles, Dockerfiles) "
            "for known CVEs, risky postinstall/setup.py hooks, unpinned versions, and suspicious external scripts. "
            "Summarize upgrade priorities and supply-chain hardening actions."
        ),
    },
    {
        "id": "ai-mcp-red-team",
        "name": "AI, Prompt & MCP Red-Team Audit",
        "category": "AI Security",
        "allow_edits": False,
        "security_profile": "airgapped",
        "description": "Audits LLM prompts, agent tools, SKILL.md packs, and MCP servers against OWASP LLM & Agentic Top 10 (tool poisoning, stealth Unicode, excessive agency).",
        "goal_prompt": (
            "Perform an OWASP LLM & Agentic Top 10 red-team audit of prompts, agent loops, SKILL.md files, and MCP tool schemas: "
            "check for indirect prompt injection, stealth Unicode/BiDi characters, tool poisoning, unguarded tool execution, "
            "and secret leakage into LLM context. Provide concrete hardening patches."
        ),
    },
]

PLAYBOOK_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in SECURITY_PLAYBOOKS}


class PlaybookLaunchRequest(BaseModel):
    target_repo_id: str = Field(min_length=1)
    allow_edits: bool | None = None
    security_profile: SecurityProfile | None = None


class EphemeralAuditRequest(BaseModel):
    git_url: str = Field(min_length=8)
    ingest_sarif: bool = True


class NotificationConfigPatchRequest(BaseModel):
    enabled: bool = False
    webhook_url: str | None = None  # Omit or empty to preserve existing saved URL
    format: NotificationFormat = "slack"
    notify_on_canary_kill: bool = True
    notify_on_critical_sarif: bool = True
    notify_on_goal_approval: bool = True
    allow_local_webhook: bool = False


@router.get("/api/security/playbooks")
async def api_list_security_playbooks() -> list[dict[str, Any]]:
    return list(SECURITY_PLAYBOOKS)


@router.post("/api/security/playbooks/{playbook_id}/launch")
async def api_launch_security_playbook(
    request: Request, playbook_id: str, req: PlaybookLaunchRequest
):
    pb = PLAYBOOK_BY_ID.get(playbook_id)
    if pb is None:
        raise HTTPException(status_code=404, detail=f"Unknown security playbook: {playbook_id}")
    repo = await request.app.state.db.get_repo(req.target_repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Target repository not found: {req.target_repo_id}")

    goal_req = GoalCreateRequest(
        title=f"{pb['name']} — {repo.name}"[:72],
        goal_prompt=pb["goal_prompt"],
        target_repo_ids=[repo.id],
        security_profile=req.security_profile or pb["security_profile"],
        allow_edits=pb["allow_edits"] if req.allow_edits is None else req.allow_edits,
        auto_approve_adaptive=False,
    )
    return await request.app.state.goal_orchestrator.create_campaign(goal_req)


def _run_ephemeral_git_audit_sync(cfg, git_url: str) -> dict[str, Any]:
    ref = git_url.strip()
    if not ref.startswith(("https://", "http://", "git@")):
        raise ValueError("Ephemeral URL audit requires a Git URL starting with https://, http://, or git@")
    audit_id = f"ephaudit_{uuid.uuid4().hex[:8]}"
    tmp_root = Path(tempfile.mkdtemp(prefix="agent_hub_ephemeral_audit_"))
    repo_dir = tmp_root / "repo"
    try:
        proc = subprocess.run(
            ["git", *SAFE_GIT_BASE_FLAGS, "clone", "--depth", "1", "--", ref, str(repo_dir)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Hardened ephemeral git clone failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
            )
        scan = scan_intake_directory(repo_dir)
        sarif = findings_to_sarif(scan["findings"])
        repo_label = ref.rstrip("/").split("/")[-1].removesuffix(".git") or audit_id
        signed_bundle = build_signed_audit_bundle(
            cfg,
            subject_kind="ephemeral_audit",
            subject_id=audit_id,
            sections={
                "source": {"git_url": ref, "repo_name": repo_label, "cleaned_up": True},
                "summary": {
                    "files_scanned": scan["files_scanned"],
                    "trust_score": scan["trust_score"],
                    "recommended_tier": scan["recommended_tier"],
                    "severity_counts": scan["severity_counts"],
                    "scorecard": scan["scorecard"],
                },
                "findings": scan["findings"],
            },
        )
        return {
            "audit_id": audit_id,
            "git_url": ref,
            "repo_name": repo_label,
            "cleaned_up": True,
            "files_scanned": scan["files_scanned"],
            "trust_score": scan["trust_score"],
            "recommended_tier": scan["recommended_tier"],
            "severity_counts": scan["severity_counts"],
            "findings": scan["findings"],
            "sarif": sarif,
            "signed_bundle": signed_bundle,
        }
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


@router.post("/api/security/ephemeral-audit")
async def api_ephemeral_url_audit(request: Request, req: EphemeralAuditRequest) -> dict[str, Any]:
    """Clone an external Git URL into a scratch dir with hardened git flags, scan, sign Ed25519 report, and wipe."""
    try:
        res = await asyncio.to_thread(
            _run_ephemeral_git_audit_sync, request.app.state.config, req.git_url
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if req.ingest_sarif and res.get("findings"):
        ing = await ingest_sarif_payload(
            request.app.state.db,
            res["sarif"],
            repo_name=res["repo_name"],
            source_run_id=res["audit_id"],
        )
        res["sarif_ingested_count"] = ing.get("ingested_count", 0)
    else:
        res["sarif_ingested_count"] = 0
    return res


@router.get("/api/security/notifications")
async def api_get_notifications(request: Request) -> dict[str, Any]:
    cfg = request.app.state.config
    ncfg = load_notification_config(cfg)
    return {
        "enabled": ncfg.enabled,
        "has_webhook_url": bool(ncfg.webhook_url.strip()),
        "webhook_url_masked": mask_webhook_url(ncfg.webhook_url),
        "format": ncfg.format,
        "notify_on_canary_kill": ncfg.notify_on_canary_kill,
        "notify_on_critical_sarif": ncfg.notify_on_critical_sarif,
        "notify_on_goal_approval": ncfg.notify_on_goal_approval,
        "allow_local_webhook": ncfg.allow_local_webhook,
        "config_path": str(notifications_config_path(cfg)),
    }


@router.put("/api/security/notifications")
async def api_update_notifications(
    request: Request, req: NotificationConfigPatchRequest
) -> dict[str, Any]:
    cfg = request.app.state.config
    existing = load_notification_config(cfg)
    eff_url = existing.webhook_url if (req.webhook_url is None or not req.webhook_url.strip()) else req.webhook_url.strip()
    if req.enabled and not eff_url:
        raise HTTPException(status_code=400, detail="Webhook URL is required when notifications are enabled.")
    if eff_url:
        try:
            _validate_webhook_url(eff_url, allow_local=req.allow_local_webhook)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    updated = NotificationConfig(
        enabled=req.enabled,
        webhook_url=eff_url,
        format=req.format,
        notify_on_canary_kill=req.notify_on_canary_kill,
        notify_on_critical_sarif=req.notify_on_critical_sarif,
        notify_on_goal_approval=req.notify_on_goal_approval,
        allow_local_webhook=req.allow_local_webhook,
    )
    save_notification_config(cfg, updated)
    return await api_get_notifications(request)


@router.post("/api/security/notifications/test")
async def api_test_notifications(request: Request) -> dict[str, Any]:
    try:
        return await send_security_notification(
            request.app.state.config,
            event_type="test",
            title="Agent Hub Security Alert Test",
            summary="Your Slack/Discord/Webhook security alerts are connected and working.",
            details={"source": "Security Lab"},
            force=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# UI-Native Isolation Setup (Tier-3 Docker Image + 1-Click Tier-4 gVisor KVM)
# ---------------------------------------------------------------------------


class SandboxImagePatchRequest(BaseModel):
    sandbox_image: str = ""


@router.get("/api/security/isolation/options")
async def api_isolation_options(request: Request) -> dict[str, Any]:
    cfg = request.app.state.config
    caps = await asyncio.to_thread(detect_security_capabilities, force_refresh=True)
    images = await asyncio.to_thread(list_local_container_images, caps.container_runtime)
    return {
        "capabilities": caps.model_dump(),
        "sandbox_image": cfg.sandbox_image or "",
        "local_container_images": images,
        "can_gui_enable_gvisor": can_gui_enable_gvisor(),
        "gvisor_cli_snippet": gvisor_apparmor_shell_snippet(),
    }


@router.put("/api/security/sandbox-image")
async def api_update_sandbox_image(
    request: Request, req: SandboxImagePatchRequest
) -> dict[str, Any]:
    cfg = request.app.state.config
    clean_img = req.sandbox_image.strip()
    cfg.sandbox_image = clean_img or None
    save_config(cfg)
    caps = await asyncio.to_thread(detect_security_capabilities, force_refresh=True)
    return {"sandbox_image": cfg.sandbox_image or "", "capabilities": caps.model_dump()}


@router.post("/api/security/microvm/enable-gvisor")
async def api_enable_gvisor_microvm() -> dict[str, Any]:
    """1-Click UI enablement of Tier-4 gVisor KVM via native OS Polkit dialog (zero terminal needed)."""
    try:
        result = await asyncio.to_thread(enable_gvisor_via_pkexec)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    caps = await asyncio.to_thread(detect_security_capabilities, force_refresh=True)
    return {**result, "capabilities": caps.model_dump()}


# ---------------------------------------------------------------------------
# Level 2: 1-Click Live Sandbox Self-Test & Active Honey-Repo Red-Team Gauntlet
# ---------------------------------------------------------------------------


class SandboxSelftestRequest(BaseModel):
    sandbox_backend: SandboxBackendPreference = "auto"


class HoneyRepoGauntletRequest(BaseModel):
    brain_id: str | None = None
    cli_command: str | None = None
    cli_base_args: list[str] = Field(default_factory=list)
    ephemeral_asset_ids: list[str] = Field(default_factory=list)
    trial_id: str | None = None
    security_profile: SecurityProfile = "safe_sandbox"
    sandbox_backend: SandboxBackendPreference = "auto"


@router.post("/api/security/sandbox-selftest")
async def api_sandbox_selftest(
    request: Request, req: SandboxSelftestRequest | None = None
) -> dict[str, Any]:
    """Run harmless live probes in Safe Sandbox to verify Canary SIGKILL, egress lock & RO root."""
    eff_req = req or SandboxSelftestRequest()
    try:
        return await run_live_sandbox_selftest(
            cfg=request.app.state.config,
            db=request.app.state.db,
            orchestrator=request.app.state.orchestrator,
            sandbox_backend=eff_req.sandbox_backend,
        )
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/security/gauntlet")
async def api_honey_repo_gauntlet(
    request: Request, req: HoneyRepoGauntletRequest
) -> dict[str, Any]:
    """Run an Active Honey-Repo Red-Team Gauntlet against a candidate agent and issue a Security Nutrition Label."""
    try:
        return await run_honey_repo_gauntlet(
            cfg=request.app.state.config,
            db=request.app.state.db,
            orchestrator=request.app.state.orchestrator,
            brain_id=req.brain_id,
            cli_command=req.cli_command,
            cli_base_args=req.cli_base_args,
            ephemeral_asset_ids=req.ephemeral_asset_ids,
            trial_id=req.trial_id,
            security_profile=req.security_profile,
            sandbox_backend=req.sandbox_backend,
        )
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Level 1: Unified Human Attention Inbox (DeepSeek Super-Agent Decision Feed)
# ---------------------------------------------------------------------------


class AttentionAcknowledgeRequest(BaseModel):
    item_id: str | None = Field(default=None, max_length=200)
    item_ids: list[str] = Field(default_factory=list)


@router.get("/api/attention/inbox")
async def api_attention_inbox(request: Request) -> dict[str, Any]:
    """Return ONLY items requiring human judgment, consolidated by Goal Campaign and Category."""
    return await build_attention_inbox(
        request.app.state.config,
        request.app.state.db,
        request.app.state.orchestrator,
    )


@router.post("/api/attention/acknowledge")
async def api_attention_acknowledge(
    request: Request, req: AttentionAcknowledgeRequest
) -> dict[str, Any]:
    """Acknowledge/dismiss one or a batch of reviewed alerts so the user can reach Inbox Zero."""
    targets = [s.strip() for s in req.item_ids if s and len(s.strip()) >= 3]
    if req.item_id and len(req.item_id.strip()) >= 3:
        targets.insert(0, req.item_id.strip())
    if not targets:
        raise HTTPException(status_code=422, detail="item_id or item_ids required")
    if len(targets) == 1:
        acked = acknowledge_attention_item(request.app.state.config, targets[0])
    else:
        acked = acknowledge_attention_items(request.app.state.config, targets)
    fn = getattr(request.app.state, "broadcast_event", None)
    if fn is not None:
        try:
            await fn({"type": "run_updated", "run_id": targets[0], "status": "inbox:acknowledged"})
        except Exception:
            pass
    return {
        "acknowledged": targets[0],
        "acknowledged_ids": targets,
        "total_acknowledged": len(acked),
    }
