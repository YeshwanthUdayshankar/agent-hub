from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import uuid
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.github_skills import (
    clone_github_repo_and_build_capability,
    find_local_repo_coverage,
    parse_owner_repo,
    search_github_skill_repos,
)
from agent_hub.learning import (
    build_context_pack,
    recommend_brains,
    record_memory,
    record_routing_outcome,
)
from agent_hub.models import (
    GoalApproveRequest,
    GoalCampaignRecord,
    GoalCheckpointInfo,
    GoalContinueRequest,
    GoalCreateRequest,
    GoalDetailResponse,
    GoalEventRecord,
    GoalFactRecord,
    GoalInstallRequestRecord,
    GoalIntentRecord,
    GoalIntentUpdateRequest,
    GoalTraceMatch,
    LearningEpisodeRecord,
    RunRequest,
    WorkspaceKnowledgeRecord,
)
from agent_hub.runner.capability_installer import (
    CAPABILITY_BY_ID,
    build_install_command_preview,
    install_capability_request,
    is_vetted_install_request,
    sanitize_network_hosts,
)
from agent_hub.runner.env_redactor import build_run_env
from agent_hub.runner.goal_planner import (
    PlannedInstallSpec,
    PlannedIntentSpec,
    compute_dedup_key,
    distill_worker_run_to_facts,
    evaluate_graph_wakeup,
    generate_goal_plan,
    render_execution_plan_markdown,
    resolve_playbook_for_repos,
    verify_intent_outcome,
)
from agent_hub.runner.mcp_client import call_mcp_tool
from agent_hub.runner.orchestrator import RunOrchestrator
from agent_hub.runner.providers import ModelPool, ResolvedBrain, resolve_brain_pool
from agent_hub.runner.sandbox import can_proxy_cli_keyring_auth
from agent_hub.runner.worktree import (
    apply_worktree_changes,
    create_worktree,
    discard_worktree,
    get_worktree_diff,
    has_commits,
    is_git_repo,
)
from agent_hub.scanner import scan_workspace, utc_now_iso

logger = logging.getLogger(__name__)


def _cli_has_sandbox_auth(
    cli_id: str | None,
    env: dict[str, str],
    *,
    home: Path | None = None,
    security_profile: str = "safe_sandbox",
) -> bool:
    """Return True if a coding CLI can authenticate inside a strict OS sandbox
    (bwrap / Seatbelt).

    CLIs that store OAuth tokens in mounted credential files (or accept API keys
    via env profiles) return True; OS-keyring CLIs in CLI_AUTH_DBUS_SERVICES (such as
    ``agy``) return True under ``safe_sandbox`` when a filtered ``xdg-dbus-proxy``
    exception can safely expose ``org.freedesktop.secrets`` (never under ``airgapped``).
    """
    cid = (cli_id or "").strip().lower()
    base_home = (home or Path.home()).resolve()
    can_dbus_keyring = security_profile == "safe_sandbox" and can_proxy_cli_keyring_auth(cid, env)
    if cid == "agy":
        has_agy_state = (base_home / ".config" / "antigravity").is_dir() or (
            base_home / ".gemini" / "antigravity-cli"
        ).is_dir()
        return has_agy_state and can_dbus_keyring
    if cid == "claude":
        return (
            (base_home / ".claude" / ".credentials.json").is_file()
            or bool(env.get("ANTHROPIC_API_KEY"))
            or ((base_home / ".claude").is_dir() and can_dbus_keyring)
        )
    if cid == "gemini":
        return (
            (base_home / ".gemini" / "oauth_creds.json").is_file()
            or bool(env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY"))
            or ((base_home / ".gemini").is_dir() and can_dbus_keyring)
        )
    if cid == "codex":
        return (
            (base_home / ".codex" / "auth.json").is_file()
            or bool(env.get("OPENAI_API_KEY"))
            or ((base_home / ".codex").is_dir() and can_dbus_keyring)
        )
    if cid == "opencode":
        return (
            (base_home / ".local" / "share" / "opencode" / "auth.json").is_file()
            or any(
                bool(env.get(k))
                for k in (
                    "ANTHROPIC_API_KEY",
                    "OPENAI_API_KEY",
                    "GEMINI_API_KEY",
                    "OPENROUTER_API_KEY",
                )
            )
            or ((base_home / ".config" / "opencode").is_dir() and can_dbus_keyring)
        )
    return False


def _select_worker_brain(
    pool: ModelPool,
    *,
    prefer_coding_cli: bool,
    security_profile: str,
    explicit_brain_pool: bool,
    env: dict[str, str],
    home: Path | None = None,
) -> ResolvedBrain | None:
    """Select the healthiest worker brain while respecting strict-sandbox auth compatibility."""
    in_strict_sandbox = security_profile in ("safe_sandbox", "airgapped")
    if prefer_coding_cli and not explicit_brain_pool:
        for cand in pool.brains:
            if cand.kind != "coding-cli" or not pool.is_healthy(cand.id):
                continue
            if in_strict_sandbox and not _cli_has_sandbox_auth(
                cand.coding_cli_id, env, home=home, security_profile=security_profile
            ):
                continue
            return cand

    # Prefer healthy direct model APIs (no OS keyring dependency inside strict sandboxes).
    for cand in pool.brains:
        if cand.kind == "model-api" and pool.is_healthy(cand.id):
            return cand

    # If only coding CLIs are healthy in a strict sandbox (auto mode), pick one with
    # verified sandbox auth before falling back to unauthenticated CLIs.
    if in_strict_sandbox and not explicit_brain_pool:
        for cand in pool.brains:
            if (
                cand.kind == "coding-cli"
                and pool.is_healthy(cand.id)
                and _cli_has_sandbox_auth(
                    cand.coding_cli_id, env, home=home, security_profile=security_profile
                )
            ):
                return cand

    return pool.next_healthy(prefer_kind="model-api")


_AUTH_FAILURE_MARKERS: tuple[str, ...] = (
    "authentication required",
    "authentication failed",
    "authentication timed out",
    "not logged in",
    "invalid api key",
    "401 unauthorized",
    "please log in",
)


def _looks_like_auth_failure(text: str) -> bool:
    low = text.lower()
    return any(tok in low for tok in _AUTH_FAILURE_MARKERS)


def _snapshot_worktree_state(wt_path: Path | None, branch: str | None) -> dict[str, str]:
    """Capture per-file SHA-256 fingerprints for currently dirty files in a shared campaign worktree.

    Comparing pre-run and post-run snapshots lets the Goal Verifier isolate the exact
    per-intent delta diff files so stale changes from earlier stages never mask a no-op step.
    """
    if wt_path is None or not wt_path.is_dir():
        return {}
    try:
        dinfo = get_worktree_diff("snap", wt_path, branch)
    except Exception:
        return {}
    state: dict[str, str] = {}
    for rel in dinfo.files:
        fp = (wt_path / rel).resolve()
        try:
            if fp.is_file():
                state[rel] = hashlib.sha256(fp.read_bytes()).hexdigest()
            elif fp.is_symlink():
                state[rel] = f"symlink:{fp.readlink()}"
            else:
                state[rel] = "__deleted__"
        except OSError:
            state[rel] = "__unreadable__"
    return state


@dataclass
class _ActiveCampaign:
    campaign_id: str
    pool: ModelPool
    wake_ev: asyncio.Event = field(default_factory=asyncio.Event)
    paused: bool = False
    cancelled: bool = False
    loop_task: asyncio.Task[None] | None = None
    worker_tasks: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    active_run_ids: set[str] = field(default_factory=set)
    repo_write_locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    subscribers: set[asyncio.Queue[dict[str, Any]]] = field(default_factory=set)
    event_seq: int = 0
    needs_wakeup_eval: bool = False

    def publish(self, msg: dict[str, Any]) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass


class GoalOrchestrator:
    """ARTEX-inspired Dual-Graph Goal Orchestrator:
    - Stateless Strategist Planner (zero shell/tool access)
    - Human Permission Gate (awaiting_approval / awaiting_replan)
    - Isolated Sandboxed Workers (RunOrchestrator + bwrap + OS Audit + Data Shared)
    - Shared Campaign Worktree per Repo (parallel reads, serialized per-repo writes)
    - Cross-Worker Trace Search & Anchor Deduplication
    - Self-Healing ModelPool Quota/429 Failover
    """

    def __init__(
        self,
        config: HubConfig,
        db: HubDatabase,
        run_orchestrator: RunOrchestrator,
    ) -> None:
        self.config = config
        self.db = db
        self.run_orchestrator = run_orchestrator
        self.llm_governor: Any = None
        self._active: dict[str, _ActiveCampaign] = {}
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._global_listeners: set[asyncio.Queue[dict[str, Any]]] = set()
        self._background_tasks: set[asyncio.Task[Any]] = set()

    def _publish_campaign(self, campaign_id: str, msg: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(campaign_id) or ()):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass
        act = self._active.get(campaign_id)
        if act is not None:
            act.publish(msg)

    def _spawn_task(self, coro: Coroutine[Any, Any, Any], *, name: str | None = None) -> asyncio.Task[Any]:
        """Create and track a background asyncio task so it cannot be GC'd or silently drop exceptions."""
        task = asyncio.create_task(coro, name=name)
        self._background_tasks.add(task)

        def _on_done(t: asyncio.Task[Any]) -> None:
            self._background_tasks.discard(t)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                logger.exception("Background goal task %s failed", t.get_name(), exc_info=exc)

        task.add_done_callback(_on_done)
        return task

    @property
    def active_count(self) -> int:
        return sum(1 for c in self._active.values() if c.loop_task and not c.loop_task.done())

    def _campaign_dir(self, campaign_id: str) -> Path:
        d = (self.config.runs_dir / "goals" / campaign_id).resolve()
        d.mkdir(parents=True, exist_ok=True)
        (d / "traces").mkdir(parents=True, exist_ok=True)
        (d / "workspace").mkdir(parents=True, exist_ok=True)
        (d / "checkpoints").mkdir(parents=True, exist_ok=True)
        return d

    async def recover_interrupted_campaigns(self) -> int:
        """On server startup, release expired intent leases and either auto-resume
        interrupted campaigns (when auto_resume=True) or pause cleanly with a recovery snapshot."""
        recovered = 0
        campaigns = await self.db.list_goals(limit=500)
        for c in campaigns:
            if c.status in ("running", "planning") and c.id not in self._active:
                intents = await self.db.list_goal_intents(c.id)
                for it in intents:
                    if it.status in ("queued", "running"):
                        await self.db.update_goal_intent(
                            it.id, status="approved", claimed_at=None, lease_expires_at=None
                        )
                if c.auto_resume:
                    pool, _ = await self._build_pool_for_campaign(c)
                    act = _ActiveCampaign(campaign_id=c.id, pool=pool)
                    self._active[c.id] = act
                    if c.status == "planning":
                        await self._emit_event(
                            c.id,
                            "planner",
                            "Auto-resumed interrupted planning pass after server restart",
                            "Continuing plan generation from saved state.",
                        )
                        self._spawn_task(self._run_planning_pass(c.id), name=f"goal-recover-plan-{c.id}")
                    else:
                        await self._emit_event(
                            c.id,
                            "planner",
                            "Auto-resumed interrupted campaign after server restart",
                            "Released stale worker leases and resumed durable dispatch loop.",
                        )
                        act.loop_task = self._spawn_task(
                            self._campaign_loop(c.id), name=f"goal-recover-loop-{c.id}"
                        )
                    await self._save_campaign_snapshot(c.id, checkpoint_label=f"phase-{c.phase}-auto-resumed")
                else:
                    await self.db.update_goal(c.id, status="paused", updated_at=utc_now_iso())
                    await self._emit_event(
                        c.id,
                        "planner",
                        "Recovered interrupted campaign after server restart (paused)",
                        "auto_resume is disabled; click Resume or Continue with a Further Goal when ready.",
                    )
                    await self._save_campaign_snapshot(c.id, checkpoint_label=f"phase-{c.phase}-recovered")
                recovered += 1
        return recovered

    def _check_budget_exceeded(self, campaign: GoalCampaignRecord) -> str | None:
        if campaign.max_tokens_budget and campaign.total_tokens >= campaign.max_tokens_budget:
            return (
                f"Token budget exhausted ({campaign.total_tokens:,} / {campaign.max_tokens_budget:,} tokens). "
                "Increase budget or review progress before resuming."
            )
        if campaign.max_duration_seconds:
            try:
                started = datetime.fromisoformat(campaign.created_at)
                elapsed = (datetime.now(UTC) - started).total_seconds()
                if elapsed >= campaign.max_duration_seconds:
                    return (
                        f"Wall-clock time budget exhausted ({int(elapsed)}s / {campaign.max_duration_seconds}s). "
                        "Review progress before resuming."
                    )
            except Exception:
                pass
        return None

    async def _index_campaign_knowledge(self, campaign_id: str) -> int:
        """Promote trusted, high-confidence verified facts into the cross-goal Workspace Knowledge Store."""
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            return 0
        facts = await self.db.list_goal_facts(campaign_id)
        now = utc_now_iso()
        count = 0
        primary_repo_id = (
            campaign.target_repo_ids[0]
            if len(campaign.target_repo_ids) == 1
            else None
        )
        for f in facts:
            if f.trust != "trusted" or f.confidence != "high":
                continue
            if f.kind not in ("verified_fact", "finding", "diff_summary"):
                continue
            wk_key = f"{f.anchor.lower()}|{f.title.lower()}"
            wk_id = f"wk_{hashlib.sha256(wk_key.encode('utf-8')).hexdigest()[:12]}"
            await self.db.upsert_workspace_knowledge(
                WorkspaceKnowledgeRecord(
                    id=wk_id,
                    anchor=f.anchor,
                    kind=f.kind,
                    title=f.title,
                    detail=f.detail[:1200],
                    source_campaign_id=campaign.id,
                    source_goal_title=campaign.title,
                    confidence=f.confidence,
                    tags=[f.anchor, f.kind],
                    created_at=f.created_at,
                    updated_at=now,
                )
            )
            try:
                await record_memory(
                    self.db,
                    scope_type="repo" if primary_repo_id else "global",
                    scope_id=primary_repo_id or "*",
                    kind="fact",
                    title=f.title,
                    rule_text=f.detail[:1200] or f.title,
                    anchor_id=f.anchor,
                    tags=[f.anchor, f.kind],
                    source_run_id=f.source_run_id,
                    requested_trust="trusted",
                    source_run_trusted=True,
                    data_dir=self.config.data_dir,
                )
            except Exception:
                pass
            count += 1
        return count

    def _compute_worktree_diffs(self, campaign: GoalCampaignRecord) -> list[dict[str, Any]]:
        diffs: list[dict[str, Any]] = []
        for rid, wt in campaign.campaign_worktrees.items():
            wt_p = Path(wt["worktree_path"])
            if wt_p.is_dir():
                try:
                    dinfo = get_worktree_diff(campaign.id, wt_p, wt.get("worktree_branch"))
                    diffs.append(
                        {
                            "repo_id": rid,
                            "repo_name": wt.get("repo_name", rid),
                            "branch": wt.get("worktree_branch"),
                            "has_changes": dinfo.has_changes,
                            "files": dinfo.files,
                            "diff": dinfo.diff,
                        }
                    )
                except Exception:
                    pass
        return diffs

    async def _enrich_pool_status_with_quotas(
        self, pool_status: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Annotate ModelPool snapshot items with live Control Plane LLM Quota Governor state."""
        if not pool_status:
            return pool_status
        try:
            policies = await self.db.list_control_plane_quotas()
        except Exception:
            return pool_status
        if not policies:
            return pool_status
        by_id = {p.brain_id: p for p in policies}
        enriched: list[dict[str, Any]] = []
        for item in pool_status:
            row = dict(item)
            pol = by_id.get(str(row.get("id") or ""))
            if pol is not None:
                row["quota_state"] = pol.state
                row["effective_remaining_pct"] = round(float(pol.effective_remaining_pct), 1)
                row["live_window_label"] = pol.live_window_label
            enriched.append(row)
        return enriched

    async def _build_state_bundle(self, campaign_id: str) -> tuple[dict[str, Any], str]:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        intents = await self.db.list_goal_intents(campaign_id)
        facts = await self.db.list_goal_facts(campaign_id)
        events = await self.db.list_goal_events(campaign_id)
        install_requests = await self.db.list_goal_install_requests(campaign_id)
        act = self._active.get(campaign_id)
        if act is not None:
            pool_status = act.pool.status_snapshot()
        else:
            pool, _ = await self._build_pool_for_campaign(campaign)
            pool_status = pool.status_snapshot()
        pool_status = await self._enrich_pool_status_with_quotas(pool_status)
        diffs = self._compute_worktree_diffs(campaign)
        saved_at = utc_now_iso()
        plan_md = render_execution_plan_markdown(campaign, intents, facts, diffs, install_requests)
        bundle: dict[str, Any] = {
            "schema_version": "agent-hub.goal-state.v1",
            "saved_at": saved_at,
            "campaign": campaign.model_dump(),
            "intents": [it.model_dump() for it in intents],
            "facts": [f.model_dump() for f in facts],
            "events": [ev.model_dump() for ev in events],
            "install_requests": [ir.model_dump() for ir in install_requests],
            "brain_pool_status": pool_status,
            "worktree_diffs": diffs,
            "execution_plan_md": plan_md,
        }
        return bundle, plan_md

    async def _save_campaign_snapshot(
        self,
        campaign_id: str,
        *,
        checkpoint_label: str | None = None,
    ) -> GoalCheckpointInfo | None:
        """Persist live state.json + execution_plan.md (and optional immutable checkpoint copy) on disk."""
        try:
            bundle, plan_md = await self._build_state_bundle(campaign_id)
        except FileNotFoundError:
            return None
        cdir = self._campaign_dir(campaign_id)
        state_file = cdir / "state.json"
        plan_file = cdir / "execution_plan.md"
        state_file.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        plan_file.write_text(plan_md, encoding="utf-8")

        camp_dict = bundle["campaign"]
        if camp_dict.get("snapshot_path") != str(state_file):
            await self.db.update_goal(campaign_id, snapshot_path=str(state_file))

        if checkpoint_label:
            safe = re.sub(r"[^a-zA-Z0-9._-]+", "-", checkpoint_label.strip()).strip("-") or "snapshot"
            ts_tag = utc_now_iso().replace(":", "").replace("-", "").split(".")[0]
            base_name = f"{ts_tag}_{safe}"
            cp_json = cdir / "checkpoints" / f"{base_name}.json"
            cp_md = cdir / "checkpoints" / f"{base_name}-plan.md"
            cp_meta = {
                "label": checkpoint_label.strip() or safe,
                "phase": int(camp_dict.get("phase") or 1),
                "saved_at": bundle["saved_at"],
                "goal_prompt": str(camp_dict.get("goal_prompt") or ""),
                "status": str(camp_dict.get("status") or ""),
                "intents_total": int(camp_dict.get("intents_total") or 0),
                "intents_completed": int(camp_dict.get("intents_completed") or 0),
                "facts_count": int(camp_dict.get("facts_count") or 0),
                "snapshot_file": str(cp_json),
                "plan_file": str(cp_md),
            }
            cp_payload = {**bundle, "checkpoint": cp_meta}
            cp_json.write_text(json.dumps(cp_payload, indent=2), encoding="utf-8")
            cp_md.write_text(plan_md, encoding="utf-8")
            return GoalCheckpointInfo(**cp_meta)
        return None

    def list_checkpoints(self, campaign_id: str) -> list[GoalCheckpointInfo]:
        cp_dir = (self.config.runs_dir / "goals" / campaign_id / "checkpoints").resolve()
        if not cp_dir.is_dir():
            return []
        out: list[GoalCheckpointInfo] = []
        for p in sorted(cp_dir.glob("*.json")):
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                meta = raw.get("checkpoint")
                if isinstance(meta, dict):
                    out.append(GoalCheckpointInfo(**meta))
            except Exception:
                continue
        return out

    async def save_manual_checkpoint(self, campaign_id: str, label: str = "") -> GoalCheckpointInfo:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        clean_label = label.strip() or f"phase-{campaign.phase}-checkpoint"
        cp = await self._save_campaign_snapshot(campaign_id, checkpoint_label=clean_label)
        assert cp is not None
        await self._emit_event(
            campaign_id,
            "planner",
            f"Saved campaign state checkpoint: {cp.label}",
            f"Persisted full execution plan ({cp.intents_completed}/{cp.intents_total} steps) & {cp.facts_count} fact(s).",
            {"checkpoint": cp.model_dump()},
        )
        return cp

    async def get_saved_state(self, campaign_id: str) -> dict[str, Any]:
        bundle, _ = await self._build_state_bundle(campaign_id)
        await self._save_campaign_snapshot(campaign_id)
        return bundle

    async def get_execution_plan_markdown(self, campaign_id: str) -> str:
        _, plan_md = await self._build_state_bundle(campaign_id)
        await self._save_campaign_snapshot(campaign_id)
        return plan_md

    def subscribe(self, campaign_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(campaign_id, set()).add(q)
        return q

    def unsubscribe(self, campaign_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(campaign_id)
        if subs is not None:
            subs.discard(q)
            if not subs:
                self._subscribers.pop(campaign_id, None)

    async def _emit_event(
        self,
        campaign_id: str,
        kind: str,
        title: str,
        detail: str = "",
        data: dict[str, Any] | None = None,
    ) -> GoalEventRecord:
        act = self._active.get(campaign_id)
        if act is not None:
            act.event_seq += 1
            seq = act.event_seq
        else:
            existing = await self.db.list_goal_events(campaign_id)
            seq = (existing[-1].seq + 1) if existing else 1
        ev = GoalEventRecord(
            id=f"gev_{uuid.uuid4().hex[:8]}",
            campaign_id=campaign_id,
            seq=seq,
            ts=utc_now_iso(),
            kind=kind,  # type: ignore[arg-type]
            title=title[:220],
            detail=detail[:2000],
            data=data or {},
        )
        await self.db.add_goal_event(ev)
        self._publish_campaign(campaign_id, {"type": "goal_event", "event": ev.model_dump()})
        await self.run_orchestrator.publish_global_event(campaign_id, f"goal:{kind}")
        return ev

    async def _build_pool_for_campaign(self, campaign: GoalCampaignRecord) -> tuple[ModelPool, dict[str, str]]:
        # Build env including campaign's env_profile (for API keys)
        cdir = self._campaign_dir(campaign.id)
        env, _ = build_run_env(
            self.config,
            run_id=campaign.id,
            target_path=cdir,
            artifact_dir=cdir,
            env_profile=campaign.env_profile,
        )
        pool = await asyncio.to_thread(
            resolve_brain_pool,
            self.config,
            brain_ids=campaign.brain_pool,
            env=env,
            env_profile=campaign.env_profile,
            model_override=campaign.model_override,
        )
        if len(pool.brains) > 1:
            try:
                primary_repo_id = (
                    campaign.target_repo_ids[0]
                    if len(campaign.target_repo_ids) == 1
                    else None
                )
                local_ids = {
                    b.id for b in pool.brains if b.provider in ("ollama", "lmstudio")
                }
                rec = await recommend_brains(
                    self.db,
                    task_text=campaign.goal_prompt,
                    candidate_brain_ids=[b.id for b in pool.brains],
                    repo_id=primary_repo_id,
                    local_brain_ids=local_ids,
                )
                if rec.get("has_observations"):
                    rankings = rec.get("rankings") or []
                    order_scores = {
                        r["brain_id"]: float(len(rankings) - idx)
                        for idx, r in enumerate(rankings)
                    }
                    pool.reorder_by_scores(order_scores)
            except Exception:
                pass
        return pool, env

    async def _persist_planned_intents(
        self,
        campaign: GoalCampaignRecord,
        specs: list[PlannedIntentSpec],
        *,
        is_adaptive: bool = False,
        initial_status: str = "proposed",
    ) -> list[GoalIntentRecord]:
        existing = await self.db.list_goal_intents(campaign.id)
        existing_dedups = {
            it.dedup_key
            for it in existing
            if it.status not in ("skipped", "failed")
        }
        next_seq = (existing[-1].seq + 1) if existing else 1

        all_assets = {a.id: a for a in await self.db.list_assets()}
        all_repos = {r.id: r for r in await self.db.list_repos()}

        # Map planner ref_ids (e.g. "step_1") -> concrete persisted intent IDs
        ref_to_id: dict[str, str] = {it.id: it.id for it in existing}
        created: list[GoalIntentRecord] = []
        now = utc_now_iso()

        for spec in specs:
            if len(existing) + len(created) >= campaign.max_intents:
                break
            dkey = compute_dedup_key(
                spec.target_repo_id,
                spec.anchor,
                spec.assigned_asset_id,
                spec.cli_command,
                spec.run_mode,
                phase=campaign.phase,
            )
            if is_adaptive and dkey in existing_dedups:
                continue
            existing_dedups.add(dkey)

            intent_id = f"int_{uuid.uuid4().hex[:8]}"
            ref_to_id[spec.ref_id] = intent_id
            asset = all_assets.get(spec.assigned_asset_id) if spec.assigned_asset_id else None
            repo = all_repos.get(spec.target_repo_id) if spec.target_repo_id else None

            deps = [ref_to_id[d] for d in spec.depends_on_refs if d in ref_to_id]
            is_mcp = bool(spec.assigned_asset_id and spec.assigned_asset_id.startswith("mcp:"))
            mcp_label = spec.assigned_asset_id.split(":", 2)[-1] if is_mcp and spec.assigned_asset_id else ""
            rec = GoalIntentRecord(
                id=intent_id,
                campaign_id=campaign.id,
                seq=next_seq,
                phase=campaign.phase,
                title=spec.title,
                objective=spec.objective,
                anchor=spec.anchor,
                dedup_key=dkey,
                depends_on=deps,
                assigned_asset_id=spec.assigned_asset_id if is_mcp else (asset.id if asset else None),
                assigned_asset_name=f"MCP: {mcp_label}"
                if is_mcp
                else (asset.name if asset else (spec.cli_command or "Workspace Agent")),
                assigned_asset_kind="mcp-tool"
                if is_mcp
                else (asset.kind if asset else ("cli-agent" if spec.cli_command else "coding-cli")),
                cli_command=spec.cli_command,
                companion_clis=list(spec.companion_clis),
                run_mode="direct" if spec.run_mode == "direct" else "agent",
                target_repo_id=repo.id if repo else None,
                target_repo_name=repo.name if repo else "Isolated Workspace",
                allow_edits=bool(spec.allow_edits and campaign.allow_edits),
                is_adaptive=is_adaptive,
                status=initial_status,  # type: ignore[arg-type]
                acceptance_criteria=list(spec.acceptance_criteria),
                created_at=now,
            )
            await self.db.add_goal_intent(rec)
            created.append(rec)
            next_seq += 1
        return created

    async def _persist_planned_installs(
        self,
        campaign: GoalCampaignRecord,
        install_specs: list[PlannedInstallSpec],
        intent_specs: list[PlannedIntentSpec],
        created_intents: list[GoalIntentRecord],
    ) -> list[GoalInstallRequestRecord]:
        if not install_specs:
            return []
        ref_to_intent_id = {
            sp.ref_id: it.id for sp, it in zip(intent_specs, created_intents, strict=False)
        }
        existing = await self.db.list_goal_install_requests(campaign.id)
        existing_keys = {
            (r.capability_id or r.source_repo or r.name.lower())
            for r in existing
            if r.status in ("proposed", "installing", "installed")
        }
        all_repos = await self.db.list_repos()
        all_assets = await self.db.list_assets()
        mcp_servers = await self.db.list_mcp_servers()
        now = utc_now_iso()
        persisted: list[GoalInstallRequestRecord] = []
        for sp in install_specs:
            key = sp.capability_id or (sp.source_repo.lower() if sp.source_repo else sp.name.lower())
            if key in existing_keys:
                continue
            linked_ids = [ref_to_intent_id[r] for r in sp.used_by_step_refs if r in ref_to_intent_id]

            if sp.install_kind == "github_repo":
                local_cov = find_local_repo_coverage(
                    self.config,
                    repos=all_repos,
                    assets=all_assets,
                    mcp_servers=mcp_servers,
                    repo_slug=sp.source_repo,
                    query=sp.search_query or sp.name,
                )
                if local_cov is not None:
                    cov_asset = local_cov.get("asset")
                    if cov_asset is None and local_cov.get("local_repo_path") and parse_owner_repo(str(local_cov.get("repo_slug") or "")):
                        try:
                            built = await clone_github_repo_and_build_capability(
                                self.config,
                                repo=str(local_cov["repo_slug"]),
                                db=self.db,
                                wrapper_kind=sp.wrapper_kind,  # type: ignore[arg-type]
                                name=sp.name,
                                description=sp.description,
                                overwrite=False,
                                local_repos=all_repos,
                            )
                            repos_sc, assets_sc = await asyncio.to_thread(scan_workspace, self.config)
                            await self.db.replace_catalog(repos_sc, assets_sc)
                            all_repos = repos_sc
                            all_assets = assets_sc
                            cov_asset = await self.db.get_asset(built["asset_id"])
                        except Exception:
                            cov_asset = None
                    if cov_asset is not None:
                        for iid in linked_ids:
                            it = await self.db.get_goal_intent(iid)
                            if it is not None and not it.assigned_asset_id:
                                await self.db.update_goal_intent(
                                    iid,
                                    assigned_asset_id=cov_asset.id,
                                    assigned_asset_name=cov_asset.name,
                                    assigned_asset_kind=cov_asset.kind,
                                    run_mode="agent",
                                )
                        await self._emit_event(
                            campaign.id,
                            "info",
                            f"Reusing existing local capability '{cov_asset.name}' ({local_cov.get('repo_slug')})",
                            "Skipped external GitHub search/clone because a matching repository capability is already available locally.",
                            {"asset_id": cov_asset.id, "local_repo_path": local_cov.get("local_repo_path")},
                        )
                        existing_keys.add(key)
                        continue

                candidates: list[dict[str, Any]] = []
                search_q = sp.search_query or sp.source_repo or sp.name
                try:
                    gh_res = await search_github_skill_repos(
                        self.config,
                        q=search_q,
                        mode="smart",
                        limit=5,
                        local_repos=all_repos,
                    )
                    candidates = list(gh_res.get("items") or [])[:5]
                except Exception as exc:
                    logger.warning("Goal GitHub candidate search failed for %r: %s", search_q, exc)

                resolved_repo = sp.source_repo
                if not resolved_repo and candidates:
                    resolved_repo = str(candidates[0].get("full_name") or "") or None
                resolved_wrapper = sp.wrapper_kind if sp.wrapper_kind in ("skill", "mcp") else (
                    str(candidates[0].get("recommended_wrapper") or "auto") if candidates else "auto"
                )
                if resolved_wrapper not in ("auto", "skill", "mcp"):
                    resolved_wrapper = "auto"
                eff_kind = "mcp-server" if resolved_wrapper == "mcp" else "skill"
                eff_name = resolved_repo or sp.name
                cmd_prev = build_install_command_preview(
                    install_kind="github_repo",
                    name=eff_name,
                    source_repo=resolved_repo or search_q,
                    wrapper_kind=resolved_wrapper,
                )
                existing_keys.add(key)
                if resolved_repo:
                    existing_keys.add(resolved_repo.lower())
                rec = GoalInstallRequestRecord(
                    id=f"inst_{uuid.uuid4().hex[:8]}",
                    campaign_id=campaign.id,
                    phase=campaign.phase,
                    capability_id=None,
                    name=eff_name,
                    kind=eff_kind,  # type: ignore[arg-type]
                    install_kind="github_repo",
                    vetted=False,
                    description=sp.description,
                    reason=sp.reason,
                    command_preview=cmd_prev,
                    source_repo=resolved_repo,
                    search_query=search_q,
                    wrapper_kind=resolved_wrapper,  # type: ignore[arg-type]
                    candidate_repos=candidates,
                    used_by_intent_ids=linked_ids,
                    status="proposed",
                    created_at=now,
                )
                await self.db.add_goal_install_request(rec)
                persisted.append(rec)
                for iid in linked_ids:
                    it = await self.db.get_goal_intent(iid)
                    if it is not None and not it.assigned_asset_id:
                        await self.db.update_goal_intent(
                            iid,
                            assigned_asset_name=f"{eff_name} (pending GitHub clone)",
                            assigned_asset_kind=eff_kind,
                        )
                continue

            existing_keys.add(key)
            rec = GoalInstallRequestRecord(
                id=f"inst_{uuid.uuid4().hex[:8]}",
                campaign_id=campaign.id,
                phase=campaign.phase,
                capability_id=sp.capability_id,
                name=sp.name,
                kind=sp.kind,  # type: ignore[arg-type]
                install_kind=sp.install_kind,  # type: ignore[arg-type]
                vetted=True,
                description=sp.description,
                reason=sp.reason,
                command_preview=sp.command_preview,
                package_manager=sp.package_manager,
                package_name=sp.package_name,
                binary=sp.binary,
                base_args=list(sp.base_args),
                content_md=sp.content_md,
                network_hosts=list(sp.network_hosts),
                used_by_intent_ids=linked_ids,
                status="proposed",
                created_at=now,
            )
            rec.vetted = is_vetted_install_request(rec)
            await self.db.add_goal_install_request(rec)
            persisted.append(rec)
            # Tag any waiting intent with a clear pending-install label
            for iid in linked_ids:
                it = await self.db.get_goal_intent(iid)
                if it is not None and not it.assigned_asset_id:
                    await self.db.update_goal_intent(
                        iid,
                        assigned_asset_name=f"{sp.name} (pending install)",
                        assigned_asset_kind=sp.kind,
                    )
        return persisted

    async def approve_install_request(
        self,
        campaign_id: str,
        install_id: str,
        *,
        confirm_package_name: str | None = None,
        selected_repo: str | None = None,
        wrapper_kind: str | None = None,
        allow_risky: bool = False,
    ) -> GoalInstallRequestRecord:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        rec = await self.db.get_goal_install_request(install_id)
        if rec is None or rec.campaign_id != campaign_id:
            raise FileNotFoundError(f"Install request not found: {install_id}")
        if rec.status == "installed":
            return rec
        if rec.status == "installing":
            raise ValueError("Installation is already in progress.")

        # Enforce Policy-as-Code on capability installs before executing
        from agent_hub.policy import enforce_policy_violations, evaluate_install_policy, load_policy

        enforce_policy_violations(
            evaluate_install_policy(
                load_policy(self.config),
                install_kind=rec.install_kind,
                vetted=is_vetted_install_request(rec),
            )
        )

        # Validate unvetted package typed confirmation or GitHub repo selection BEFORE mutating status
        chosen_gh_repo: str | None = None
        chosen_gh_wrapper: str = rec.wrapper_kind or "auto"
        if rec.install_kind == "github_repo":
            fallback_cand = (
                str(rec.candidate_repos[0].get("full_name") or "").strip()
                if rec.candidate_repos
                else ""
            )
            raw_sel = (selected_repo or rec.source_repo or fallback_cand).strip()
            parsed_gh = parse_owner_repo(raw_sel)
            if parsed_gh is None:
                raise ValueError(
                    "Select or enter a valid GitHub repository ('owner/repo') before approving clone."
                )
            chosen_gh_repo = f"{parsed_gh[0]}/{parsed_gh[1]}"
            if wrapper_kind in ("auto", "skill", "mcp"):
                chosen_gh_wrapper = wrapper_kind
        elif rec.install_kind == "package_cli" and not is_vetted_install_request(rec):
            expected_pkg = (rec.package_name or "").strip()
            if (confirm_package_name or "").strip() != expected_pkg:
                raise ValueError(
                    f"Unvetted package '{expected_pkg}' requires explicit typed confirmation: "
                    f"pass confirm_package_name='{expected_pkg}' to approve installation."
                )

        await self.db.update_goal_install_request(install_id, status="installing")
        await self._emit_event(
            campaign_id,
            "approval",
            f"User approved installation of '{chosen_gh_repo or rec.name}' ({rec.kind})",
            rec.command_preview or rec.reason,
            {"install_id": install_id, "capability_id": rec.capability_id, "source_repo": chosen_gh_repo},
        )

        try:
            extra_install_fields: dict[str, Any] = {}
            if rec.install_kind == "github_repo" and chosen_gh_repo is not None:
                cur_repos = await self.db.list_repos()
                clone_res = await clone_github_repo_and_build_capability(
                    self.config,
                    repo=chosen_gh_repo,
                    db=self.db,
                    wrapper_kind=chosen_gh_wrapper,  # type: ignore[arg-type]
                    name=chosen_gh_repo.split("/")[-1],
                    description=rec.description,
                    allow_risky=allow_risky,
                    local_repos=cur_repos,
                )
                asset_id = str(clone_res["asset_id"])
                eff_wrap = str(clone_res["wrapper_kind"])
                mcp_id = clone_res.get("mcp_server_id")
                t_score = int((clone_res.get("security") or {}).get("trust_score") or 100)
                reused_note = "Reused existing local clone" if clone_res.get("reused_existing_clone") else "Cloned repository"
                mcp_note = f" + registered MCP Agent '{mcp_id}'" if mcp_id else ""
                install_output = (
                    f"{reused_note} '{chosen_gh_repo}' -> {clone_res['cloned_repo_path']}\n"
                    f"Built {eff_wrap.upper()} capability at {clone_res['saved_path']}{mcp_note} (Trust {t_score}/100)."
                )
                extra_install_fields = {
                    "name": chosen_gh_repo,
                    "kind": "mcp-server" if eff_wrap == "mcp" else "skill",
                    "source_repo": chosen_gh_repo,
                    "wrapper_kind": eff_wrap,
                    "cloned_repo_path": clone_res["cloned_repo_path"],
                    "mcp_server_id": mcp_id,
                    "trust_score": t_score,
                    "command_preview": build_install_command_preview(
                        install_kind="github_repo",
                        name=chosen_gh_repo,
                        source_repo=chosen_gh_repo,
                        wrapper_kind=eff_wrap,
                    ),
                }
            else:
                asset_id, install_output = await asyncio.to_thread(
                    install_capability_request,
                    self.config,
                    rec,
                    confirm_package_name=confirm_package_name,
                )
            # Immediately rescan workspace & registry so the new agent/skill is live in the catalog!
            repos, assets = await asyncio.to_thread(scan_workspace, self.config)
            await self.db.replace_catalog(repos, assets)
            installed_asset = await self.db.get_asset(asset_id)

            # Merge any required network allowlist hosts onto the campaign for Safe Sandbox egress
            if rec.network_hosts:
                cur_camp = await self.db.get_goal(campaign_id)
                if cur_camp is not None:
                    merged_hosts = list(cur_camp.network_allowlist)
                    for h in sanitize_network_hosts(rec.network_hosts):
                        if h not in merged_hosts:
                            merged_hosts.append(h)
                    await self.db.update_goal(
                        campaign_id,
                        network_allowlist=merged_hosts,
                        updated_at=utc_now_iso(),
                    )

            # Re-bind waiting intents to the newly installed capability
            intents = await self.db.list_goal_intents(campaign_id)
            linked_set = set(rec.used_by_intent_ids)
            for it in intents:
                if it.id in linked_set or (
                    not it.assigned_asset_id
                    and rec.name.lower() in (it.assigned_asset_name or "").lower()
                ):
                    new_kind = installed_asset.kind if installed_asset else rec.kind
                    new_name = installed_asset.name if installed_asset else rec.name
                    new_mode = "direct" if (it.run_mode == "direct" and new_kind == "cli-engine") else "agent"
                    await self.db.update_goal_intent(
                        it.id,
                        assigned_asset_id=installed_asset.id if installed_asset else asset_id,
                        assigned_asset_name=new_name,
                        assigned_asset_kind=new_kind,
                        run_mode=new_mode,
                    )

            updated = await self.db.update_goal_install_request(
                install_id,
                status="installed",
                installed_asset_id=installed_asset.id if installed_asset else asset_id,
                install_output=install_output[:2000],
                resolved_at=utc_now_iso(),
                **extra_install_fields,
            )
            assert updated is not None
            await self._emit_event(
                campaign_id,
                "approval",
                f"Installed & registered '{rec.name}' ({updated.installed_asset_id})",
                install_output[:600],
                {"install_id": install_id, "asset_id": updated.installed_asset_id},
            )
            await self._save_campaign_snapshot(campaign_id)
            await self.run_orchestrator.publish_global_event(campaign_id, "catalog_updated")
            self._publish_campaign(campaign_id, {"type": "install_updated", "install": updated.model_dump()})
            return updated
        except Exception as exc:
            await self.db.update_goal_install_request(
                install_id,
                status="failed",
                install_output=str(exc)[:2000],
                resolved_at=utc_now_iso(),
            )
            await self._emit_event(
                campaign_id,
                "error",
                f"Failed to install '{rec.name}'",
                str(exc)[:600],
                {"install_id": install_id},
            )
            await self._save_campaign_snapshot(campaign_id)
            raise RuntimeError(f"Installation of '{rec.name}' failed: {exc}") from exc

    async def reject_install_request(
        self, campaign_id: str, install_id: str
    ) -> GoalInstallRequestRecord:
        rec = await self.db.get_goal_install_request(install_id)
        if rec is None or rec.campaign_id != campaign_id:
            raise FileNotFoundError(f"Install request not found: {install_id}")
        if rec.status == "installed":
            raise ValueError("Capability is already installed.")
        updated = await self.db.update_goal_install_request(
            install_id,
            status="rejected",
            resolved_at=utc_now_iso(),
        )
        assert updated is not None
        await self._emit_event(
            campaign_id,
            "approval",
            f"User rejected installation of '{rec.name}'",
            "You can skip dependent steps or ask the Planner to revise the plan without this tool.",
            {"install_id": install_id},
        )
        await self._save_campaign_snapshot(campaign_id)
        self._publish_campaign(campaign_id, {"type": "install_updated", "install": updated.model_dump()})
        return updated

    async def create_campaign(self, req: GoalCreateRequest) -> GoalCampaignRecord:
        from agent_hub.analytics import compute_cost_analytics
        from agent_hub.policy import enforce_policy_violations, evaluate_goal_policy, load_policy

        org_policy = load_policy(self.config)
        month_usd = 0.0
        if org_policy.enabled and org_policy.max_monthly_usd_spend:
            runs_snap = await self.db.list_runs(limit=1000)
            goals_snap = await self.db.list_goals(limit=500)
            repos_snap = await self.db.list_repos()
            month_usd = compute_cost_analytics(
                runs=runs_snap, goals=goals_snap, repos=repos_snap
            ).month_cost_usd
        enforce_policy_violations(
            evaluate_goal_policy(
                org_policy,
                security_profile=req.security_profile,
                network_allowlist=list(req.network_allowlist),
                auto_approve_adaptive=req.auto_approve_adaptive,
                max_tokens_budget=req.max_tokens_budget,
                current_month_usd=month_usd,
            )
        )

        all_repos_list = await self.db.list_repos()
        all_repos = {r.id: r for r in all_repos_list}
        valid_repo_ids = [rid for rid in req.target_repo_ids if rid in all_repos]

        # Auto-resolve target repo from prompt when user didn't pass explicit target_repo_ids
        # (excluding managed cloned capability repos under <data_dir>/repos/ like github--spec-kit!)
        cloned_root = self.config.cloned_repos_dir.resolve()
        if not valid_repo_ids:
            prompt_low = req.goal_prompt.lower()
            user_repos = [
                r
                for r in all_repos_list
                if not str(Path(r.path).resolve()).startswith(str(cloned_root) + "/")
            ]
            # Longest repo name first so 'agent-hub-local' beats 'agent'
            for r in sorted(user_repos, key=lambda x: len(x.name), reverse=True):
                rname = r.name.lower()
                if len(rname) >= 3 and re.search(rf"(?<![a-z0-9_-]){re.escape(rname)}(?![a-z0-9_-])", prompt_low):
                    valid_repo_ids.append(r.id)
                    break

        # Resolve active Goal Playbook (explicit override -> workspace/repo default -> none).
        # Treat playbook_id="none"/"off" (or blank) as an explicit opt-out of the default playbook.
        active_playbook = None
        raw_pb_id = (req.playbook_id or "").strip()
        explicit_pb_opt_out = raw_pb_id.lower() in ("none", "off", "disabled")
        if raw_pb_id and not explicit_pb_opt_out:
            active_playbook = await self.db.get_goal_playbook(raw_pb_id)
            if active_playbook is None:
                raise FileNotFoundError(f"Goal playbook not found: {raw_pb_id}")
        elif req.use_default_playbook and not explicit_pb_opt_out:
            active_playbook = await self.db.get_default_goal_playbook(valid_repo_ids)

        merged_pinned: list[str] = []
        for aid in list(req.pinned_asset_ids):
            if aid and aid not in merged_pinned:
                merged_pinned.append(aid)
        if active_playbook and active_playbook.asset_id and active_playbook.asset_id not in merged_pinned:
            merged_pinned.append(active_playbook.asset_id)

        parent: GoalCampaignRecord | None = None
        parent_facts: list[GoalFactRecord] = []
        parent_intents: list[GoalIntentRecord] = []
        inherited_history: list[dict[str, Any]] = []
        if req.parent_campaign_id:
            parent = await self.db.get_goal(req.parent_campaign_id)
            if parent is None:
                raise FileNotFoundError(f"Parent goal campaign not found: {req.parent_campaign_id}")
            parent_facts = await self.db.list_goal_facts(parent.id)
            parent_intents = await self.db.list_goal_intents(parent.id)
            inherited_history = list(parent.goal_history)
            inherited_history.append(
                {
                    "phase": parent.phase,
                    "source_campaign_id": parent.id,
                    "goal_prompt": parent.goal_prompt,
                    "planner_summary": parent.planner_summary,
                    "status": parent.status,
                    "intents_total": len(parent_intents),
                    "intents_completed": sum(1 for i in parent_intents if i.status == "completed"),
                    "facts_count": len(parent_facts),
                    "report_excerpt": (parent.final_report_md or "")[:800],
                    "saved_at": parent.updated_at,
                }
            )

        campaign_id = f"goal_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        title = req.title.strip() or req.goal_prompt.strip().splitlines()[0][:72]
        cdir = self._campaign_dir(campaign_id)
        rec = GoalCampaignRecord(
            id=campaign_id,
            title=title,
            goal_prompt=req.goal_prompt.strip(),
            status="planning",
            phase=1,
            parent_campaign_id=parent.id if parent else None,
            goal_history=inherited_history,
            snapshot_path=str(cdir / "state.json"),
            target_repo_ids=valid_repo_ids,
            allowed_asset_kinds=list(req.allowed_asset_kinds),
            brain_pool=list(req.brain_pool),
            model_override=req.model_override,
            env_profile=req.env_profile,
            security_profile=req.security_profile,
            network_allowlist=list(req.network_allowlist),
            allow_edits=req.allow_edits,
            auto_approve_adaptive=req.auto_approve_adaptive,
            max_intents=req.max_intents,
            max_parallel_workers=req.max_parallel_workers,
            max_steps_per_worker=req.max_steps_per_worker,
            max_tokens_budget=req.max_tokens_budget,
            max_duration_seconds=req.max_duration_seconds,
            auto_resume=req.auto_resume,
            playbook_id=active_playbook.id if active_playbook else None,
            playbook_name=active_playbook.name if active_playbook else None,
            pinned_asset_ids=merged_pinned,
            created_at=now,
            updated_at=now,
        )
        await self.db.create_goal(rec)

        # Carry forward saved Knowledge Graph facts, traces, and workspace files from parent campaign
        inherited_traces = 0
        if parent is not None:
            for pf in parent_facts:
                await self.db.add_goal_fact(
                    GoalFactRecord(
                        id=f"fact_{uuid.uuid4().hex[:8]}",
                        campaign_id=campaign_id,
                        source_intent_id=None,
                        source_run_id=pf.source_run_id,
                        anchor=pf.anchor,
                        kind=pf.kind,
                        confidence=pf.confidence,
                        trust=pf.trust,
                        title=pf.title,
                        detail=pf.detail,
                        evidence_ref=pf.evidence_ref or f"inherited:{parent.id}",
                        created_at=now,
                    )
                )
            plan_lines = [
                f"#{it.seq} {it.title} ({it.status}): {it.result_summary or it.objective}"
                for it in parent_intents
            ]
            summary_detail = "\n".join(
                [
                    f"Prior Goal ({parent.id}): {parent.goal_prompt}",
                    "Prior Execution Plan:",
                    *(plan_lines[:15] or ["(no steps)"]),
                    *(
                        ["", "Prior Report Excerpt:", parent.final_report_md[:900]]
                        if parent.final_report_md
                        else []
                    ),
                ]
            )
            await self.db.add_goal_fact(
                GoalFactRecord(
                    id=f"fact_{uuid.uuid4().hex[:8]}",
                    campaign_id=campaign_id,
                    anchor=f"lineage:{parent.id}",
                    kind="verified_fact",
                    confidence="high",
                    title=f"Carried forward saved state from '{parent.title}'",
                    detail=summary_detail[:1500],
                    evidence_ref=f"parent:{parent.id}",
                    created_at=now,
                )
            )
            parent_dir = (self.config.runs_dir / "goals" / parent.id).resolve()
            parent_traces = parent_dir / "traces"
            if parent_traces.is_dir():
                for tf in sorted(parent_traces.glob("*.log")):
                    try:
                        shutil.copy2(tf, cdir / "traces" / f"parent_{tf.name}")
                        inherited_traces += 1
                    except OSError:
                        pass
            parent_ws = parent_dir / "workspace"
            if parent_ws.is_dir():
                for item in parent_ws.iterdir():
                    dest = cdir / "workspace" / item.name
                    try:
                        if item.is_dir():
                            shutil.copytree(item, dest, dirs_exist_ok=True)
                        else:
                            shutil.copy2(item, dest)
                    except OSError:
                        pass

        pool, _ = await self._build_pool_for_campaign(rec)
        act = _ActiveCampaign(campaign_id=campaign_id, pool=pool)
        self._active[campaign_id] = act
        assets = await self.db.list_assets()
        detail_msg = f"Catalog: {len(all_repos)} repo(s), {len(assets)} agent/skill/CLI capability(ies) · Pool size: {len(pool.brains)}"
        if active_playbook is not None:
            detail_msg += f" · Active Playbook: {active_playbook.name} ({len(active_playbook.stages)} stage(s))"
        if parent is not None:
            detail_msg += f" · Inherited {len(parent_facts)} fact(s) & {inherited_traces} trace(s) from {parent.id}"
        await self._emit_event(
            campaign_id,
            "planner",
            "Goal created — Strategist Planner generating Execution Plan",
            detail_msg,
        )
        await self._save_campaign_snapshot(campaign_id)
        self._spawn_task(
            self._run_planning_pass(campaign_id, preserve_title=bool(req.title.strip())),
            name=f"goal-plan-{campaign_id}",
        )
        return rec

    async def continue_campaign(
        self, campaign_id: str, req: GoalContinueRequest
    ) -> GoalCampaignRecord:
        """Save current phase state/execution plan and continue toward a further goal (append or fork)."""
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        if campaign.status in ("running", "planning"):
            raise ValueError(
                f"Campaign is currently '{campaign.status}'. Wait for it to finish or pause it before continuing to a further goal."
            )

        # 1. Always snapshot the current phase immutably before moving forward
        cp = await self._save_campaign_snapshot(
            campaign_id, checkpoint_label=f"phase-{campaign.phase}-{campaign.status}"
        )

        # 2. Fork mode: branch a brand-new campaign seeded with this campaign's saved state
        if req.mode == "fork":
            new_req = GoalCreateRequest(
                title=(req.title or "").strip(),
                goal_prompt=req.next_goal_prompt.strip(),
                parent_campaign_id=campaign.id,
                target_repo_ids=list(campaign.target_repo_ids),
                allowed_asset_kinds=list(campaign.allowed_asset_kinds),
                brain_pool=list(req.brain_pool) if req.brain_pool is not None else list(campaign.brain_pool),
                model_override=campaign.model_override,
                env_profile=campaign.env_profile,
                security_profile=req.security_profile or campaign.security_profile,
                network_allowlist=list(campaign.network_allowlist),
                allow_edits=req.allow_edits if req.allow_edits is not None else campaign.allow_edits,
                auto_approve_adaptive=campaign.auto_approve_adaptive,
                max_intents=campaign.max_intents,
                max_parallel_workers=campaign.max_parallel_workers,
                max_steps_per_worker=campaign.max_steps_per_worker,
            )
            return await self.create_campaign(new_req)

        # 3. Append mode: archive current phase into goal_history & plan Phase N+1 in-place
        intents = await self.db.list_goal_intents(campaign_id)
        facts = await self.db.list_goal_facts(campaign_id)
        await self.db.delete_proposed_intents(campaign_id)

        phase_entry = {
            "phase": campaign.phase,
            "goal_prompt": campaign.goal_prompt,
            "planner_summary": campaign.planner_summary,
            "status": campaign.status,
            "intents_total": sum(
                1
                for i in intents
                if i.phase == campaign.phase and not (i.status == "skipped" and not (i.result_summary or "").strip())
            ),
            "intents_completed": sum(1 for i in intents if i.phase == campaign.phase and i.status == "completed"),
            "facts_count": len(facts),
            "report_excerpt": (campaign.final_report_md or "")[:800],
            "snapshot_file": cp.snapshot_file if cp else None,
            "plan_file": cp.plan_file if cp else None,
            "saved_at": utc_now_iso(),
        }
        new_history = [*campaign.goal_history, phase_entry]
        next_phase = campaign.phase + 1
        next_max_intents = min(100, max(campaign.max_intents, len(intents) + 8))

        update_fields: dict[str, Any] = {
            "goal_prompt": req.next_goal_prompt.strip(),
            "phase": next_phase,
            "goal_history": new_history,
            "status": "planning",
            "max_intents": next_max_intents,
            "error_message": None,
            "finished_at": None,
            "updated_at": utc_now_iso(),
        }
        if req.title and req.title.strip():
            update_fields["title"] = req.title.strip()
        if req.allow_edits is not None:
            update_fields["allow_edits"] = req.allow_edits
        if req.brain_pool is not None:
            update_fields["brain_pool"] = list(req.brain_pool)
        if req.security_profile is not None:
            update_fields["security_profile"] = req.security_profile

        updated = await self.db.update_goal(campaign_id, **update_fields)
        assert updated is not None

        # Refresh active campaign handle & pool
        pool, _ = await self._build_pool_for_campaign(updated)
        act = self._active.get(campaign_id)
        if act is None:
            act = _ActiveCampaign(campaign_id=campaign_id, pool=pool)
            self._active[campaign_id] = act
        else:
            act.pool = pool
            act.paused = False
            act.cancelled = False

        await self._emit_event(
            campaign_id,
            "replan",
            f"Saved Phase {campaign.phase} state & planning Phase {next_phase} follow-up goal",
            req.next_goal_prompt.strip(),
            {
                "previous_phase": campaign.phase,
                "next_phase": next_phase,
                "checkpoint": cp.model_dump() if cp else None,
            },
        )
        await self._save_campaign_snapshot(campaign_id)
        self._publish_campaign(campaign_id, {"type": "status", "status": "planning"})
        self._spawn_task(
            self._run_planning_pass(campaign_id, preserve_title=bool(req.title and req.title.strip())),
            name=f"goal-continue-{campaign_id}",
        )
        return updated

    async def _run_planning_pass(
        self,
        campaign_id: str,
        revision_feedback: str | None = None,
        *,
        preserve_title: bool = False,
    ) -> None:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            return
        act = self._active.get(campaign_id)
        pool, env = await self._build_pool_for_campaign(campaign)
        if act is not None:
            pool = act.pool
        else:
            act = _ActiveCampaign(campaign_id=campaign_id, pool=pool)
            self._active[campaign_id] = act

        all_repos_list = await self.db.list_repos()
        cloned_root = self.config.cloned_repos_dir.resolve()
        user_repos_list = [
            r
            for r in all_repos_list
            if not str(Path(r.path).resolve()).startswith(str(cloned_root) + "/")
        ]
        target_repos = (
            [r for r in all_repos_list if r.id in set(campaign.target_repo_ids)]
            if campaign.target_repo_ids
            else user_repos_list
        )
        assets = await self.db.list_assets()
        mcp_servers = await self.db.list_mcp_servers()
        ws_knowledge = await self.db.list_workspace_knowledge(limit=15)
        existing_intents = await self.db.list_goal_intents(campaign_id)
        existing_facts = await self.db.list_goal_facts(campaign_id)
        primary_repo_id = target_repos[0].id if len(target_repos) == 1 else None
        context_pack = await build_context_pack(
            self.db,
            task=campaign.goal_prompt,
            repo_id=primary_repo_id,
            campaign_id=campaign.id,
            token_budget=2500,
            include_untrusted=False,
        )

        failover_notes: list[tuple[str, str, str]] = []

        def _on_failover(failed_id: str, next_id: str, msg: str) -> None:
            failover_notes.append((failed_id, next_id, msg))

        playbook_context: dict[str, Any] | None = None
        if campaign.playbook_id:
            pb = await self.db.get_goal_playbook(campaign.playbook_id)
            if pb is not None:
                playbook_context = resolve_playbook_for_repos(pb, target_repos, campaign.goal_prompt)
                skipped = playbook_context.get("skipped_stages") or []
                if skipped:
                    skipped_summary = ", ".join(f"{s['title']} ({s['reason']})" for s in skipped)
                    await self._emit_event(
                        campaign_id,
                        "planner",
                        f"Playbook '{pb.name}' auto-skipped {len(skipped)} already-initialized stage(s)",
                        skipped_summary,
                        {"playbook_id": pb.id, "skipped_stages": skipped},
                    )

        try:
            plan_res = await asyncio.to_thread(
                generate_goal_plan,
                self.config,
                pool,
                env,
                campaign=campaign,
                target_repos=target_repos,
                assets=assets,
                existing_intents=existing_intents,
                existing_facts=existing_facts,
                mcp_servers=mcp_servers,
                workspace_knowledge=ws_knowledge,
                context_pack=context_pack,
                all_repos=all_repos_list,
                playbook_context=playbook_context,
                revision_feedback=revision_feedback,
                on_failover=_on_failover,
            )
            for fid, nid, fmsg in failover_notes:
                await self._emit_event(
                    campaign_id,
                    "failover",
                    f"ModelPool failover: {fid} → {nid}",
                    fmsg,
                    {"from_brain": fid, "to_brain": nid},
                )

            if revision_feedback:
                await self.db.delete_proposed_intents(campaign_id)
                await self.db.delete_proposed_install_requests(campaign_id)

            created = await self._persist_planned_intents(
                campaign, plan_res.intents, is_adaptive=False, initial_status="proposed"
            )
            created_installs = await self._persist_planned_installs(
                campaign, plan_res.install_requests, plan_res.intents, created
            )
            await self.db.update_goal(
                campaign_id,
                title=campaign.title if preserve_title else (plan_res.title or campaign.title),
                status="awaiting_approval",
                planner_summary=plan_res.summary,
                total_tokens=campaign.total_tokens + plan_res.tokens_used,
                error_message=None,
                updated_at=utc_now_iso(),
            )
            install_suffix = (
                f" + {len(created_installs)} install permission request(s)" if created_installs else ""
            )
            await self._emit_event(
                campaign_id,
                "approval",
                f"Execution Plan ready ({len(created)} step(s){install_suffix}) — awaiting your permission",
                f"Planned via {plan_res.brain_used}: {plan_res.summary}",
                {
                    "brain_used": plan_res.brain_used,
                    "step_count": len(created),
                    "install_request_count": len(created_installs),
                    "phase": campaign.phase,
                },
            )
            await self._save_campaign_snapshot(campaign_id)
            self._publish_campaign(campaign_id, {"type": "status", "status": "awaiting_approval"})
            from agent_hub.notifications import send_security_notification

            asyncio.create_task(
                send_security_notification(
                    self.config,
                    event_type="goal_approval",
                    title=f"Goal Plan Ready for Approval: {campaign.title}",
                    summary=f"{len(created)} planned step(s){install_suffix}. Review & approve in Agent Hub.",
                    details={"campaign_id": campaign_id, "brain": plan_res.brain_used},
                )
            )
        except Exception as exc:
            await self.db.update_goal(
                campaign_id,
                status="failed",
                error_message=f"Planner failed: {exc}",
                updated_at=utc_now_iso(),
                finished_at=utc_now_iso(),
            )
            await self._emit_event(campaign_id, "error", "Planner failed", str(exc))
            await self._save_campaign_snapshot(campaign_id)
            self._publish_campaign(campaign_id, {"type": "status", "status": "failed"})

    async def revise_plan(self, campaign_id: str, feedback: str) -> GoalCampaignRecord:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        if campaign.status not in ("awaiting_approval", "awaiting_replan", "paused", "failed"):
            raise ValueError(f"Cannot revise plan while campaign is in status '{campaign.status}'")
        await self.db.update_goal(campaign_id, status="planning", updated_at=utc_now_iso())
        await self._emit_event(campaign_id, "replan", "User requested plan revision", feedback)
        self._spawn_task(
            self._run_planning_pass(campaign_id, revision_feedback=feedback),
            name=f"goal-revise-{campaign_id}",
        )
        updated = await self.db.get_goal(campaign_id)
        assert updated is not None
        return updated

    async def update_intent(
        self, campaign_id: str, intent_id: str, req: GoalIntentUpdateRequest
    ) -> GoalIntentRecord:
        intent = await self.db.get_goal_intent(intent_id)
        if intent is None or intent.campaign_id != campaign_id:
            raise FileNotFoundError(f"Intent not found: {intent_id}")
        if intent.status not in ("proposed", "approved", "skipped"):
            raise ValueError(f"Cannot edit intent while in status '{intent.status}'")
        fields: dict[str, Any] = {}
        if req.title is not None:
            fields["title"] = req.title.strip()
        if req.objective is not None:
            fields["objective"] = req.objective.strip()
        if req.status is not None:
            fields["status"] = req.status
        if req.allow_edits is not None:
            campaign = await self.db.get_goal(campaign_id)
            if campaign and not campaign.allow_edits and req.allow_edits:
                raise ValueError("Campaign scope forbids repository edits (read-only mode).")
            fields["allow_edits"] = req.allow_edits
        updated = await self.db.update_goal_intent(intent_id, **fields)
        assert updated is not None
        return updated

    async def _ensure_campaign_worktrees(self, campaign: GoalCampaignRecord) -> dict[str, dict[str, str]]:
        """Create 1 shared isolated Git worktree per Git repo referenced by approved mutating intents."""
        wt_map = dict(campaign.campaign_worktrees)
        if not campaign.allow_edits:
            return wt_map
        all_repos = {r.id: r for r in await self.db.list_repos()}
        intents = await self.db.list_goal_intents(campaign.id)
        needed_repo_ids: list[str] = []
        for it in intents:
            if (
                it.allow_edits
                and it.status in ("approved", "queued", "running")
                and it.target_repo_id
                and it.target_repo_id not in needed_repo_ids
            ):
                needed_repo_ids.append(it.target_repo_id)
        changed = False
        for rid in needed_repo_ids:
            if rid in wt_map and Path(wt_map[rid]["worktree_path"]).is_dir():
                continue
            repo = all_repos.get(rid)
            if repo is None:
                continue
            rpath = Path(repo.path).resolve()
            if is_git_repo(rpath) and has_commits(rpath):
                wt_key = f"{campaign.id}_{repo.name}"
                wt_path, wt_branch = create_worktree(rpath, self.config.worktrees_dir, wt_key)
                wt_map[rid] = {
                    "repo_id": rid,
                    "repo_name": repo.name,
                    "target_path": str(rpath),
                    "worktree_path": str(wt_path),
                    "worktree_branch": wt_branch,
                }
                changed = True
        if changed:
            await self.db.update_goal(campaign.id, campaign_worktrees=wt_map, updated_at=utc_now_iso())
        return wt_map

    async def approve_and_start(
        self, campaign_id: str, req: GoalApproveRequest | None = None
    ) -> GoalCampaignRecord:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        if campaign.status not in ("awaiting_approval", "awaiting_replan", "paused"):
            raise ValueError(f"Campaign cannot be approved from status '{campaign.status}'")

        if req and req.auto_approve_adaptive is not None:
            await self.db.update_goal(
                campaign_id, auto_approve_adaptive=req.auto_approve_adaptive, updated_at=utc_now_iso()
            )
            campaign = await self.db.get_goal(campaign_id)
            assert campaign is not None

        # Enforce explicit install permission gate before executing any Worker steps
        pending_installs = [
            ir for ir in await self.db.list_goal_install_requests(campaign_id) if ir.status == "proposed"
        ]
        if pending_installs:
            unvetted_pending = [ir for ir in pending_installs if not is_vetted_install_request(ir)]
            if unvetted_pending:
                names = ", ".join(
                    f"{ir.name} ({ir.source_repo or ir.search_query or ir.package_name or ir.install_kind})"
                    for ir in unvetted_pending
                )
                raise ValueError(
                    f"Unvetted GitHub repo clone(s) or package install(s) require individual approval / typed confirmation before executing: {names}"
                )
            approved_ids = set(req.approve_install_ids) if (req and req.approve_install_ids) else set()
            to_install = (
                pending_installs
                if (req and req.install_all_proposed)
                else [ir for ir in pending_installs if ir.id in approved_ids]
            )
            for ir in to_install:
                await self.approve_install_request(campaign_id, ir.id)
            still_pending = [
                ir for ir in await self.db.list_goal_install_requests(campaign_id) if ir.status == "proposed"
            ]
            if still_pending:
                names = ", ".join(ir.name for ir in still_pending)
                raise ValueError(
                    f"Approve or reject pending agent/skill installation request(s) first: {names}"
                )
            campaign = await self.db.get_goal(campaign_id)
            assert campaign is not None

        intents = await self.db.list_goal_intents(campaign_id)
        filter_ids = set(req.intent_ids) if (req and req.intent_ids) else None
        approved_count = 0
        for it in intents:
            if it.status == "proposed":
                if filter_ids is None or it.id in filter_ids:
                    await self.db.update_goal_intent(it.id, status="approved")
                    approved_count += 1
                else:
                    await self.db.update_goal_intent(it.id, status="skipped")

        await self._ensure_campaign_worktrees(campaign)
        await self.db.update_goal(campaign_id, status="running", updated_at=utc_now_iso())

        act = self._active.get(campaign_id)
        if act is None:
            pool, _ = await self._build_pool_for_campaign(campaign)
            act = _ActiveCampaign(campaign_id=campaign_id, pool=pool)
            self._active[campaign_id] = act
        act.paused = False
        act.cancelled = False

        await self._emit_event(
            campaign_id,
            "approval",
            f"Permission granted ({approved_count} step(s) approved) — executing autonomously",
            f"Security profile: {campaign.security_profile} · Max parallel workers: {campaign.max_parallel_workers}",
        )
        await self._save_campaign_snapshot(campaign_id)
        self._publish_campaign(campaign_id, {"type": "status", "status": "running"})

        if act.loop_task is None or act.loop_task.done():
            act.loop_task = asyncio.create_task(self._campaign_loop(campaign_id))
        else:
            act.wake_ev.set()

        updated = await self.db.get_goal(campaign_id)
        assert updated is not None
        return updated

    async def pause_campaign(self, campaign_id: str) -> GoalCampaignRecord:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        act = self._active.get(campaign_id)
        if act is not None:
            act.paused = True
            act.wake_ev.set()
        await self.db.update_goal(campaign_id, status="paused", updated_at=utc_now_iso())
        await self._emit_event(campaign_id, "planner", "Campaign paused by user", "")
        await self._save_campaign_snapshot(campaign_id, checkpoint_label=f"phase-{campaign.phase}-paused")
        updated = await self.db.get_goal(campaign_id)
        assert updated is not None
        return updated

    async def resume_campaign(self, campaign_id: str) -> GoalCampaignRecord:
        return await self.approve_and_start(campaign_id)

    async def cancel_campaign(self, campaign_id: str) -> GoalCampaignRecord:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        act = self._active.get(campaign_id)
        if act is not None:
            act.cancelled = True
            act.wake_ev.set()
            for rid in list(act.active_run_ids):
                try:
                    await self.run_orchestrator.cancel_run(rid, reason="Goal campaign cancelled by user")
                except Exception:
                    pass
            for t in list(act.worker_tasks.values()):
                t.cancel()
        await self.db.update_goal(
            campaign_id, status="cancelled", updated_at=utc_now_iso(), finished_at=utc_now_iso()
        )
        await self._emit_event(campaign_id, "error", "Goal campaign cancelled by user", "")
        await self._save_campaign_snapshot(campaign_id)
        updated = await self.db.get_goal(campaign_id)
        assert updated is not None
        return updated

    async def _campaign_loop(self, campaign_id: str) -> None:
        """ARTEX Graph-Driven Wake-Up Loop."""
        act = self._active.get(campaign_id)
        if act is None:
            return
        try:
            while not act.cancelled:
                campaign = await self.db.get_goal(campaign_id)
                if campaign is None or campaign.status in ("cancelled", "succeeded", "failed"):
                    return
                if act.paused or campaign.status in ("paused", "awaiting_replan", "awaiting_approval"):
                    act.wake_ev.clear()
                    await act.wake_ev.wait()
                    continue

                # Clean finished worker task refs
                for iid, task in list(act.worker_tasks.items()):
                    if task.done():
                        act.worker_tasks.pop(iid, None)

                # Enforce campaign token / wall-clock budget before dispatching new work
                budget_msg = self._check_budget_exceeded(campaign)
                if budget_msg and not act.worker_tasks:
                    await self.db.update_goal(campaign_id, status="paused", updated_at=utc_now_iso())
                    await self._emit_event(
                        campaign_id,
                        "budget",
                        "Campaign budget reached — paused for review",
                        budget_msg,
                    )
                    await self._save_campaign_snapshot(
                        campaign_id, checkpoint_label=f"phase-{campaign.phase}-budget"
                    )
                    self._publish_campaign(campaign_id, {"type": "status", "status": "paused"})
                    continue

                intents = await self.db.list_goal_intents(campaign_id)
                by_id = {it.id: it for it in intents}
                completed_or_skipped = {
                    it.id for it in intents if it.status in ("completed", "skipped")
                }

                # 1. Dispatch ready approved intents up to max_parallel_workers (with durable DB lease)
                slots = 0 if budget_msg else max(0, campaign.max_parallel_workers - len(act.worker_tasks))
                dispatched_any = False
                for it in intents:
                    if slots <= 0:
                        break
                    if it.status != "approved" or it.id in act.worker_tasks:
                        continue
                    # Check all dependencies satisfied
                    if any(dep_id not in completed_or_skipped for dep_id in it.depends_on if dep_id in by_id):
                        continue
                    claim_ts = utc_now_iso()
                    lease_exp = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
                    await self.db.update_goal_intent(
                        it.id, status="queued", claimed_at=claim_ts, lease_expires_at=lease_exp
                    )
                    act.worker_tasks[it.id] = self._spawn_task(
                        self._execute_intent_worker(campaign_id, it.id),
                        name=f"goal-worker-{it.id}",
                    )
                    slots -= 1
                    dispatched_any = True

                # 2. If a Worker finished & committed new facts, wake Strategist Planner
                if act.needs_wakeup_eval and not act.cancelled:
                    act.needs_wakeup_eval = False
                    should_stop = await self._run_planner_wakeup(campaign_id)
                    if should_stop:
                        return
                    continue

                # 3. Check if nothing is running and nothing is left approved
                if not act.worker_tasks and not dispatched_any:
                    intents = await self.db.list_goal_intents(campaign_id)
                    still_approved = [it for it in intents if it.status == "approved"]
                    still_proposed = [it for it in intents if it.status == "proposed"]
                    if still_proposed:
                        await self.db.update_goal(
                            campaign_id, status="awaiting_replan", updated_at=utc_now_iso()
                        )
                        self._publish_campaign(campaign_id, {"type": "status", "status": "awaiting_replan"})
                        continue
                    if still_approved:
                        # Remaining approved intents are deadlocked on failed dependencies — skip cleanly
                        for blocked in still_approved:
                            await self.db.update_goal_intent(
                                blocked.id,
                                status="skipped",
                                result_summary="Skipped: upstream dependency failed.",
                                finished_at=utc_now_iso(),
                            )
                        still_approved = []
                    if not still_approved:
                        # Final Planner evaluation & report synthesis
                        should_stop = await self._run_planner_wakeup(campaign_id)
                        if should_stop:
                            return
                        # Safety net: if planner returned "continue" with 0 remaining tasks, finalize cleanly
                        campaign = await self.db.get_goal(campaign_id)
                        if campaign and campaign.status == "running":
                            facts = await self.db.list_goal_facts(campaign_id)
                            from agent_hub.runner.goal_planner import _build_fallback_report

                            rep = _build_fallback_report(campaign, intents, facts)
                            await self.db.update_goal(
                                campaign_id,
                                status="succeeded",
                                final_report_md=rep,
                                updated_at=utc_now_iso(),
                                finished_at=utc_now_iso(),
                            )
                            await self._emit_event(campaign_id, "complete", "Goal achieved", "All steps completed.")
                            await self._index_campaign_knowledge(campaign_id)
                            await self._save_campaign_snapshot(
                                campaign_id, checkpoint_label=f"phase-{campaign.phase}-complete"
                            )
                            self._publish_campaign(campaign_id, {"type": "status", "status": "succeeded"})
                            return

                act.wake_ev.clear()
                try:
                    await asyncio.wait_for(act.wake_ev.wait(), timeout=2.0)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            return
        except Exception as exc:
            await self.db.update_goal(
                campaign_id,
                status="failed",
                error_message=str(exc),
                updated_at=utc_now_iso(),
                finished_at=utc_now_iso(),
            )
            await self._emit_event(campaign_id, "error", "Orchestrator loop error", str(exc))

    async def _run_planner_wakeup(self, campaign_id: str) -> bool:
        """Wake Stateless Planner on Dual-Graph state change. Returns True if campaign reached terminal/paused state."""
        campaign = await self.db.get_goal(campaign_id)
        act = self._active.get(campaign_id)
        if campaign is None or act is None:
            return True

        _, env = await self._build_pool_for_campaign(campaign)
        all_repos_list = await self.db.list_repos()
        cloned_root = self.config.cloned_repos_dir.resolve()
        user_repos_list = [
            r
            for r in all_repos_list
            if not str(Path(r.path).resolve()).startswith(str(cloned_root) + "/")
        ]
        target_repos = (
            [r for r in all_repos_list if r.id in set(campaign.target_repo_ids)]
            if campaign.target_repo_ids
            else user_repos_list
        )
        assets = await self.db.list_assets()
        intents = await self.db.list_goal_intents(campaign_id)
        facts = await self.db.list_goal_facts(campaign_id)
        primary_repo_id = target_repos[0].id if len(target_repos) == 1 else None
        wakeup_pack = await build_context_pack(
            self.db,
            task=campaign.goal_prompt,
            repo_id=primary_repo_id,
            campaign_id=campaign.id,
            token_budget=2000,
            include_untrusted=False,
        )

        failovers: list[tuple[str, str, str]] = []

        def _on_failover(fid: str, nid: str, msg: str) -> None:
            failovers.append((fid, nid, msg))

        res = await asyncio.to_thread(
            evaluate_graph_wakeup,
            self.config,
            act.pool,
            env,
            campaign=campaign,
            target_repos=target_repos,
            assets=assets,
            intents=intents,
            facts=facts,
            context_pack=wakeup_pack,
            on_failover=_on_failover,
        )
        for fid, nid, fmsg in failovers:
            await self._emit_event(
                campaign_id,
                "failover",
                f"ModelPool failover: {fid} → {nid}",
                fmsg,
                {"from_brain": fid, "to_brain": nid},
            )

        if res.tokens_used:
            await self.db.update_goal(
                campaign_id,
                total_tokens=campaign.total_tokens + res.tokens_used,
                updated_at=utc_now_iso(),
            )

        for skip_id in res.skip_intent_ids:
            it = await self.db.get_goal_intent(skip_id)
            if it and it.campaign_id == campaign_id and it.status in ("proposed", "approved"):
                await self.db.update_goal_intent(skip_id, status="skipped")

        if res.action == "spawn_intents" and res.new_intents:
            has_untrusted_facts = any(f.trust == "untrusted" for f in facts)
            can_auto_approve = bool(campaign.auto_approve_adaptive and not has_untrusted_facts)
            init_st = "approved" if can_auto_approve else "proposed"
            created = await self._persist_planned_intents(
                campaign, res.new_intents, is_adaptive=True, initial_status=init_st
            )
            if created:
                if can_auto_approve:
                    await self._emit_event(
                        campaign_id,
                        "replan",
                        f"Planner auto-spawned {len(created)} adaptive follow-up step(s)",
                        res.reasoning,
                    )
                    return False
                await self.db.update_goal(
                    campaign_id, status="awaiting_replan", updated_at=utc_now_iso()
                )
                reason_prefix = (
                    "Security guard paused adaptive auto-approve because Knowledge Graph includes untrusted external/web content. "
                    if (campaign.auto_approve_adaptive and has_untrusted_facts)
                    else ""
                )
                await self._emit_event(
                    campaign_id,
                    "approval",
                    f"Planner proposed {len(created)} adaptive step(s) — awaiting your permission",
                    f"{reason_prefix}{res.reasoning}".strip(),
                    {"untrusted_guard_triggered": bool(campaign.auto_approve_adaptive and has_untrusted_facts)},
                )
                await self._save_campaign_snapshot(campaign_id)
                self._publish_campaign(campaign_id, {"type": "status", "status": "awaiting_replan"})
                return False

        if res.action == "complete":
            # Only finalize when no workers are still running and no approved intents remain
            refreshed = await self.db.list_goal_intents(campaign_id)
            if any(it.status in ("approved", "queued", "running") for it in refreshed):
                await self._emit_event(
                    campaign_id, "planner", "Planner wake-up evaluated graph", res.reasoning
                )
                return False
            await self.db.update_goal(
                campaign_id,
                status="succeeded",
                final_report_md=res.final_report_md,
                updated_at=utc_now_iso(),
                finished_at=utc_now_iso(),
            )
            await self._emit_event(
                campaign_id,
                "complete",
                f"Phase {campaign.phase} goal achieved — state & synthesis report saved",
                res.reasoning,
                {"brain_used": res.brain_used, "phase": campaign.phase},
            )
            await self._index_campaign_knowledge(campaign_id)
            await self._save_campaign_snapshot(
                campaign_id, checkpoint_label=f"phase-{campaign.phase}-complete"
            )
            self._publish_campaign(campaign_id, {"type": "status", "status": "succeeded"})
            return True

        if res.action == "fail":
            await self.db.update_goal(
                campaign_id,
                status="failed",
                error_message=res.reasoning or "Planner reported an unrecoverable blocker.",
                updated_at=utc_now_iso(),
                finished_at=utc_now_iso(),
            )
            await self._emit_event(campaign_id, "error", "Goal failed", res.reasoning)
            await self._save_campaign_snapshot(
                campaign_id, checkpoint_label=f"phase-{campaign.phase}-failed"
            )
            self._publish_campaign(campaign_id, {"type": "status", "status": "failed"})
            return True

        await self._emit_event(
            campaign_id,
            "planner",
            f"Planner wake-up ({res.brain_used}): continuing execution",
            res.reasoning,
        )
        return False

    async def _execute_intent_worker(self, campaign_id: str, intent_id: str) -> None:
        """Isolated Tactician Worker: executes 1 approved intent inside Safe Sandbox, distills facts, wakes Planner."""
        act = self._active.get(campaign_id)
        campaign = await self.db.get_goal(campaign_id)
        intent = await self.db.get_goal_intent(intent_id)
        if act is None or campaign is None or intent is None:
            return

        # Ensure worktree exists if this mutating intent targets a repo added during adaptive planning
        if intent.allow_edits and intent.target_repo_id and intent.target_repo_id not in campaign.campaign_worktrees:
            await self._ensure_campaign_worktrees(campaign)

        # Serialize mutating intents on the same repo/workspace;
        # read-only intents run concurrently without waiting for the write lock!
        lock_key = intent.target_repo_id or "__goal_workspace__"
        repo_lock = act.repo_write_locks.setdefault(lock_key, asyncio.Lock())
        if intent.allow_edits:
            async with repo_lock:
                await self._run_worker_body(act, campaign, intent)
        else:
            await self._run_worker_body(act, campaign, intent)

    async def _run_worker_body(
        self,
        act: _ActiveCampaign,
        campaign: GoalCampaignRecord,
        intent: GoalIntentRecord,
    ) -> None:
        cdir = self._campaign_dir(campaign.id)
        traces_dir = cdir / "traces"
        scratch_ws = cdir / "workspace"

        # Tiered Executor: fast direct MCP tool invocation (zero heavy coding-CLI overhead)
        if intent.assigned_asset_id and intent.assigned_asset_id.startswith("mcp:"):
            parts = intent.assigned_asset_id.split(":", 2)
            if len(parts) == 3:
                _, srv_id, tool_name = parts
                await self.db.update_goal_intent(intent.id, status="running", brain_used="mcp-direct")
                await self._emit_event(
                    campaign.id,
                    "worker",
                    f"Step #{intent.seq} invoked MCP tool '{tool_name}'",
                    intent.objective[:240],
                    {"intent_id": intent.id, "mcp_server_id": srv_id, "tool_name": tool_name},
                )
                mcp_failed = False
                try:
                    srv = await self.db.get_mcp_server(srv_id)
                    if srv is None:
                        raise FileNotFoundError(f"MCP server not found: {srv_id}")
                    output_text, is_err = await asyncio.to_thread(
                        call_mcp_tool, self.config, srv, tool_name, {"query": intent.objective}
                    )
                    trace_file = traces_dir / f"step_{intent.seq:02d}_{intent.id}_mcp.log"
                    trace_file.write_text(output_text, encoding="utf-8")
                    is_untrusted = bool(srv.network_allowlist or srv.transport == "http")
                    fact = GoalFactRecord(
                        id=f"fact_{uuid.uuid4().hex[:8]}",
                        campaign_id=campaign.id,
                        source_intent_id=intent.id,
                        anchor=intent.anchor,
                        kind="blocker" if is_err else "verified_fact",
                        confidence="high",
                        trust="untrusted" if is_untrusted else "trusted",
                        title=f"MCP {srv.name}/{tool_name}: {'error' if is_err else 'completed'}",
                        detail=output_text[:1200],
                        evidence_ref=f"mcp:{srv.id}/{tool_name}",
                        created_at=utc_now_iso(),
                    )
                    await self.db.add_goal_fact(fact)
                    ver_st, ver_notes = verify_intent_outcome(
                        intent=intent,
                        run_status="failed" if is_err else "succeeded",
                        exit_code=1 if is_err else 0,
                        artifacts=[],
                        diff_files=[],
                        facts=[fact],
                        summary_line=output_text.splitlines()[0][:240] if output_text else tool_name,
                    )
                    final_st = "failed" if (is_err or ver_st == "failed") else "completed"
                    mcp_failed = final_st == "failed"
                    await self.db.update_goal_intent(
                        intent.id,
                        status=final_st,
                        verification_status=ver_st,
                        verification_notes=ver_notes,
                        claimed_at=None,
                        lease_expires_at=None,
                        result_summary=(output_text.splitlines()[0] if output_text else "MCP tool finished")[:240],
                        finished_at=utc_now_iso(),
                    )
                    await self._emit_event(
                        campaign.id,
                        "fact",
                        f"Step #{intent.seq} {final_st} via MCP ({ver_st})",
                        ver_notes,
                        {"intent_id": intent.id, "verification_status": ver_st},
                    )
                    await self._save_campaign_snapshot(campaign.id)
                except Exception as exc:
                    mcp_failed = True
                    await self.db.update_goal_intent(
                        intent.id,
                        status="failed",
                        verification_status="failed",
                        verification_notes=str(exc)[:400],
                        claimed_at=None,
                        lease_expires_at=None,
                        result_summary=f"MCP error: {exc}"[:240],
                        finished_at=utc_now_iso(),
                    )
                    await self._emit_event(campaign.id, "error", f"Step #{intent.seq} MCP call failed", str(exc))
                finally:
                    if campaign.auto_approve_adaptive or mcp_failed:
                        act.needs_wakeup_eval = True
                    act.wake_ev.set()
                return

        # Refresh campaign for shared worktree info (if this intent targets a Git repo)
        latest_campaign = await self.db.get_goal(campaign.id) or campaign
        wt_info = (
            latest_campaign.campaign_worktrees.get(intent.target_repo_id)
            if intent.target_repo_id
            else None
        )
        shared_wt_path = Path(wt_info["worktree_path"]) if (wt_info and Path(wt_info["worktree_path"]).is_dir()) else None
        shared_wt_branch = wt_info["worktree_branch"] if wt_info else None
        use_target_repo_id = intent.target_repo_id or None
        use_target_path = None if use_target_repo_id else str(scratch_ws)
        use_isolation = "worktree" if (use_target_repo_id and shared_wt_path is not None) else "direct"

        # Pick healthiest brain from ModelPool + prepare fallback chain for mid-loop 429 failover.
        # For edit-enabled skill/subagent/coding tasks (not CLI engines) without an explicit user brain_pool,
        # prefer a sandbox-compatible coding CLI (one with file-based credentials such as claude/gemini/codex,
        # skipping OS-keyring-only CLIs like agy inside bwrap safe_sandbox) before falling back to model-api.
        prefer_coding_cli = bool(
            intent.allow_edits
            and not campaign.brain_pool
            and intent.assigned_asset_kind != "cli-engine"
            and not intent.cli_command
        )
        worker_env, _ = build_run_env(
            self.config,
            run_id=campaign.id,
            target_path=cdir,
            artifact_dir=cdir,
            env_profile=campaign.env_profile,
        )
        primary_brain = _select_worker_brain(
            act.pool,
            prefer_coding_cli=prefer_coding_cli,
            security_profile=campaign.security_profile,
            explicit_brain_pool=bool(campaign.brain_pool),
            env=worker_env,
        )
        # Consult Always-On Control Plane LLM Quota Governor before dispatching worker call
        if primary_brain is not None and self.llm_governor is not None:
            try:
                in_strict_sb = campaign.security_profile in ("safe_sandbox", "airgapped")
                cand_ids: list[str] = []
                for b in act.pool.brains:
                    if not act.pool.is_healthy(b.id):
                        continue
                    if (
                        b.kind == "coding-cli"
                        and in_strict_sb
                        and not campaign.brain_pool
                        and not _cli_has_sandbox_auth(
                            b.coding_cli_id, worker_env, security_profile=campaign.security_profile
                        )
                    ):
                        continue
                    cand_ids.append(b.id)
                admit = await self.llm_governor.admit_brain_call(
                    requested_brain_id=primary_brain.id,
                    candidate_brain_ids=cand_ids,
                    priority="background",
                    allow_reroute=not bool(campaign.brain_pool),
                    record_action=True,
                    prefer_coding_cli=prefer_coding_cli,
                )
                if not admit.allowed:
                    await self._emit_event(
                        campaign.id,
                        "failover",
                        f"Step #{intent.seq} deferred by LLM Quota Governor",
                        admit.reason,
                        {"intent_id": intent.id, "blocked_brain": primary_brain.id},
                    )
                    primary_brain = None
                elif admit.rerouted and admit.selected_brain_id and admit.selected_brain_id != primary_brain.id:
                    rerouted_brain = next(
                        (b for b in act.pool.brains if b.id == admit.selected_brain_id), None
                    )
                    if rerouted_brain is not None:
                        await self._emit_event(
                            campaign.id,
                            "failover",
                            f"LLM Quota Governor rerouted Step #{intent.seq}: {primary_brain.id} -> {rerouted_brain.id}",
                            admit.reason,
                            {"from_brain": primary_brain.id, "to_brain": rerouted_brain.id},
                        )
                        primary_brain = rerouted_brain
            except Exception:
                pass
        fallback_brains: list[dict[str, Any]] = []
        if primary_brain is not None and primary_brain.kind == "model-api":
            for b in act.pool.brains:
                if b.id != primary_brain.id and b.kind == "model-api" and b.base_url:
                    fallback_brains.append(
                        {
                            "id": b.id,
                            "provider": b.provider,
                            "base_url": b.base_url,
                            "model": b.model,
                            "env_var": b.env_var,
                            "api_host": b.api_host,
                        }
                    )

        # Build bounded, trust-fenced Context Pack combining Asset Graph, SARIF findings,
        # learned rules, and anchor-relevant verified facts (filtering out untrusted facts)
        worker_pack = await build_context_pack(
            self.db,
            task=intent.objective,
            repo_id=intent.target_repo_id,
            anchor=intent.anchor,
            campaign_id=campaign.id,
            token_budget=2000,
            include_untrusted=False,
        )
        context_block = (
            f"{worker_pack['rendered_prompt']}\n\n"
            if worker_pack.get("rendered_prompt")
            else ""
        )
        worker_prompt = (
            f"{context_block}Assigned Objective (Step #{intent.seq} — {intent.title}):\n{intent.objective}\n\n"
            f"Exploration Anchor: {intent.anchor}"
        )

        # Merge vetted declared network hosts for approved built-in capabilities (e.g. web-search-agent)
        # unless the campaign explicitly enforces airgapped zero-network isolation.
        step_network_allowlist = list(campaign.network_allowlist)
        if campaign.security_profile != "airgapped" and intent.assigned_asset_id:
            cap_slug = intent.assigned_asset_id.removeprefix("engine_")
            cap_spec = CAPABILITY_BY_ID.get(cap_slug)
            if cap_spec and cap_spec.network_hosts:
                for host in cap_spec.network_hosts:
                    if host not in step_network_allowlist:
                        step_network_allowlist.append(host)

        # When a non-empty allowlist is applied to an agent-mode worker, keep the worker's
        # own LLM brain API host (e.g. 127.0.0.1:11434 for Ollama) inside the mandate allowlist
        # so the agent can reach its inference backend while outbound traffic stays strictly scoped.
        is_direct_cli = bool(
            intent.run_mode == "direct"
            and intent.assigned_asset_id
            and intent.assigned_asset_kind == "cli-engine"
        )
        if (
            step_network_allowlist
            and not is_direct_cli
            and primary_brain is not None
            and campaign.security_profile != "airgapped"
        ):
            from urllib.parse import urlparse

            brain_hosts: list[str] = []
            if primary_brain.api_host:
                brain_hosts.append(primary_brain.api_host)
            if primary_brain.base_url:
                parsed_u = urlparse(primary_brain.base_url)
                if parsed_u.hostname:
                    brain_hosts.append(parsed_u.hostname)
                    if parsed_u.port:
                        brain_hosts.append(f"{parsed_u.hostname}:{parsed_u.port}")
            if primary_brain.kind == "coding-cli":
                from agent_hub.runner.proxy import DEFAULT_LLM_ALLOWLIST

                brain_hosts.extend(DEFAULT_LLM_ALLOWLIST)
            for bh in brain_hosts:
                if bh and bh not in step_network_allowlist:
                    step_network_allowlist.append(bh)

        step_mandate = {
            "title": f"{campaign.title} — Step #{intent.seq}: {intent.title}"[:96],
            "reason": f"Approved Goal Campaign {campaign.id} ({intent.anchor})",
            "allow_edits": bool(intent.allow_edits and campaign.allow_edits),
            "allowed_domains": list(step_network_allowlist),
            "max_tokens": campaign.max_tokens_budget,
            "max_duration_seconds": campaign.max_duration_seconds,
            "security_profile": campaign.security_profile,
        }

        # Determine RunRequest adapter/mode cleanly
        if intent.run_mode == "direct" and intent.assigned_asset_id and intent.assigned_asset_kind == "cli-engine":
            run_req = RunRequest(
                asset_id=intent.assigned_asset_id,
                adapter="cli-engine",
                run_mode="direct",
                allow_edits=bool(intent.allow_edits and campaign.allow_edits),
                target_repo_id=use_target_repo_id,
                target_path=use_target_path,
                isolation_mode=use_isolation,
                exec_mode="stream",
                env_profile=campaign.env_profile,
                security_profile=campaign.security_profile,
                network_allowlist=list(step_network_allowlist),
                mandate=step_mandate,
            )
            chosen_brain_id = "direct-cli"
        else:
            if primary_brain is None:
                await self.db.update_goal_intent(
                    intent.id,
                    status="failed",
                    result_summary="No healthy model brain available in ModelPool.",
                    finished_at=utc_now_iso(),
                )
                act.needs_wakeup_eval = True
                act.wake_ev.set()
                return
            chosen_brain_id = primary_brain.id
            use_cli_agent = primary_brain.kind == "model-api" or intent.assigned_asset_kind == "cli-engine" or bool(intent.cli_command)
            run_req = RunRequest(
                asset_id=intent.assigned_asset_id,
                adapter="cli-agent" if use_cli_agent else "coding-cli",
                run_mode="agent",
                runner_cli=primary_brain.coding_cli_id if not use_cli_agent else None,
                brain_id=primary_brain.id,
                model=campaign.model_override,
                cli_command=intent.cli_command,
                companion_clis=list(intent.companion_clis),
                allow_edits=bool(intent.allow_edits and campaign.allow_edits),
                max_steps=campaign.max_steps_per_worker,
                target_repo_id=use_target_repo_id,
                target_path=use_target_path,
                prompt=worker_prompt,
                isolation_mode=use_isolation,
                exec_mode="stream",
                env_profile=campaign.env_profile,
                auto_approve=True,
                keep_session_open=False,
                security_profile=campaign.security_profile,
                network_allowlist=list(step_network_allowlist),
                mandate=step_mandate,
            )

        await self.db.update_goal_intent(
            intent.id, status="running", brain_used=chosen_brain_id
        )
        await self._emit_event(
            campaign.id,
            "worker",
            f"Worker started Step #{intent.seq}: {intent.title}",
            f"Capability: {intent.assigned_asset_name} · Brain: {chosen_brain_id} · Anchor: {intent.anchor}",
            {"intent_id": intent.id, "brain_id": chosen_brain_id},
        )

        worker_failed = False
        pre_wt_state = (
            _snapshot_worktree_state(shared_wt_path, shared_wt_branch)
            if (shared_wt_path and shared_wt_path.is_dir())
            else {}
        )
        try:
            run_rec = await self.run_orchestrator.start_run(
                run_req,
                shared_worktree_path=shared_wt_path,
                shared_worktree_branch=shared_wt_branch,
                extra_campaign_ro_dirs=[traces_dir],
                campaign_context={
                    "goal_campaign_id": campaign.id,
                    "traces_dir": str(traces_dir),
                    "fallback_brains": fallback_brains,
                },
            )
            act.active_run_ids.add(run_rec.id)
            await self.db.update_goal_intent(intent.id, run_id=run_rec.id)

            # Wait for worker run to finish
            final_run = run_rec
            paused_for_input = False
            while not act.cancelled:
                cur = await self.db.get_run(run_rec.id)
                if cur is None:
                    break
                final_run = cur
                if cur.status in ("succeeded", "failed", "cancelled", "timed_out"):
                    break
                if cur.status == "awaiting_input":
                    # Auto-complete worker turn so campaign stays autonomous, but flag
                    # paused_for_input so the Verifier does not false-green an unanswered ask_user.
                    paused_for_input = True
                    final_run = await self.run_orchestrator.finish_session(run_rec.id)
                    break
                await asyncio.sleep(0.2)

            act.active_run_ids.discard(run_rec.id)

            # Mirror Worker trace log into RO sibling traces dir for cross-worker search
            lp = Path(final_run.log_path)
            raw_log_tail = ""
            if lp.is_file():
                trace_dest = traces_dir / f"step_{intent.seq:02d}_{intent.id}_{run_rec.id}.log"
                try:
                    shutil.copy2(lp, trace_dest)
                except OSError:
                    pass
                try:
                    raw_log_tail = lp.read_text(encoding="utf-8", errors="replace")[-4096:]
                except OSError:
                    raw_log_tail = ""

            # Distill noisy terminal output into structured Knowledge Graph facts.
            # Compute per-intent delta_diff_files so earlier stages' edits never mask a no-op step.
            artifacts = self.run_orchestrator.list_artifacts(final_run)
            diff_files: list[str] = []
            delta_diff_files: list[str] | None = None
            if shared_wt_path and shared_wt_path.is_dir():
                post_wt_state = _snapshot_worktree_state(shared_wt_path, shared_wt_branch)
                diff_files = sorted(post_wt_state.keys())
                delta_diff_files = sorted(
                    rel for rel, fp_hash in post_wt_state.items() if pre_wt_state.get(rel) != fp_hash
                )
            effective_step_diffs = delta_diff_files if delta_diff_files is not None else diff_files

            worker_is_untrusted = (
                intent.assigned_asset_id in ("engine_web-search-agent", "engine_httpie-client")
                or any(
                    kw in (intent.assigned_asset_name or "").lower()
                    for kw in ("web search", "web fetch", "scraper", "httpie")
                )
                or bool(campaign.network_allowlist)
            )
            facts, summary_line = distill_worker_run_to_facts(
                campaign_id=campaign.id,
                intent=intent,
                run=final_run,
                artifacts=artifacts,
                diff_files=effective_step_diffs,
                now_iso=utc_now_iso(),
                trust="untrusted" if worker_is_untrusted else "trusted",
            )
            for fact in facts:
                await self.db.add_goal_fact(fact)

            ver_status, ver_notes = verify_intent_outcome(
                intent=intent,
                run_status=final_run.status,
                exit_code=final_run.exit_code,
                artifacts=artifacts,
                diff_files=diff_files,
                facts=facts,
                summary_line=summary_line,
                delta_diff_files=delta_diff_files,
                paused_for_input=paused_for_input,
                log_tail=raw_log_tail,
            )
            intent_status = "completed" if ver_status != "failed" else "failed"
            worker_failed = intent_status == "failed"
            if ver_status == "failed" and final_run.status == "succeeded":
                blocker_fact = GoalFactRecord(
                    id=f"fact_{uuid.uuid4().hex[:8]}",
                    campaign_id=campaign.id,
                    source_intent_id=intent.id,
                    source_run_id=final_run.id,
                    anchor=intent.anchor,
                    kind="blocker",
                    confidence="high",
                    trust="trusted",
                    title=f"{intent.title}: verification failed",
                    detail=ver_notes[:1000],
                    evidence_ref=f"verify:{final_run.id}",
                    created_at=utc_now_iso(),
                )
                await self.db.add_goal_fact(blocker_fact)
                facts.append(blocker_fact)
            if worker_failed and chosen_brain_id != "direct-cli":
                err_probe = f"{summary_line} {' '.join(f.detail for f in facts[:2])} {raw_log_tail[-2048:]}"
                if _looks_like_auth_failure(err_probe):
                    nxt_b, fail_msg = act.pool.mark_failed(
                        chosen_brain_id, "Authentication failed inside sandbox", rate_limited=False
                    )
                    await self._emit_event(
                        campaign.id,
                        "failover",
                        f"Brain '{chosen_brain_id}' auth failed inside sandbox — failing over",
                        fail_msg + (f" (next: {nxt_b.id})" if nxt_b else ""),
                        {"failed_brain": chosen_brain_id, "next_brain": nxt_b.id if nxt_b else None},
                    )
            try:
                await self.db.insert_learning_episode(
                    LearningEpisodeRecord(
                        id=f"ep_{uuid.uuid4().hex[:12]}",
                        run_id=final_run.id,
                        campaign_id=campaign.id,
                        repo_id=intent.target_repo_id,
                        task_signature=intent.title,
                        injected_memory_ids=list(worker_pack.get("injected_memory_ids") or []),
                        outcome_status=intent_status,
                        created_at=utc_now_iso(),
                    )
                )
            except Exception:
                pass
            try:
                used_brain = final_run.brain_id or (primary_brain.id if primary_brain else "")
                if used_brain:
                    sec_inc = int(final_run.security_alerts_count or 0) + (
                        1 if final_run.exit_code == -9 else 0
                    )
                    await record_routing_outcome(
                        self.db,
                        task_text=f"{intent.title} {intent.objective}",
                        brain_id=used_brain,
                        succeeded=(intent_status == "completed"),
                        repo_id=intent.target_repo_id,
                        asset_id=intent.assigned_asset_id,
                        security_incidents=sec_inc,
                        cost_usd=float(final_run.total_cost_usd or 0.0),
                    )
            except Exception:
                pass
            await self.db.update_goal_intent(
                intent.id,
                status=intent_status,
                verification_status=ver_status,
                verification_notes=ver_notes,
                claimed_at=None,
                lease_expires_at=None,
                result_summary=summary_line,
                finished_at=utc_now_iso(),
            )
            if final_run.total_tokens:
                cur_g = await self.db.get_goal(campaign.id)
                if cur_g:
                    await self.db.update_goal(
                        campaign.id,
                        total_tokens=cur_g.total_tokens + int(final_run.total_tokens),
                        updated_at=utc_now_iso(),
                    )
            await self._emit_event(
                campaign.id,
                "verify" if ver_status == "failed" else "fact",
                f"Step #{intent.seq} {intent_status} ({ver_status}) — {len(facts)} fact(s) committed",
                f"{ver_notes} | {summary_line}"[:500],
                {
                    "intent_id": intent.id,
                    "run_id": final_run.id,
                    "facts_added": len(facts),
                    "verification_status": ver_status,
                },
            )
            await self._save_campaign_snapshot(campaign.id)
        except Exception as exc:
            worker_failed = True
            await self.db.update_goal_intent(
                intent.id,
                status="failed",
                result_summary=f"Worker error: {exc}",
                finished_at=utc_now_iso(),
            )
            await self._emit_event(
                campaign.id,
                "error",
                f"Step #{intent.seq} worker failed",
                str(exc),
                {"intent_id": intent.id},
            )
        finally:
            # Only wake Strategist mid-flight when adaptive auto-approval is enabled or a step failed;
            # otherwise let approved steps finish and run the single final synthesis wake-up cleanly.
            if latest_campaign.auto_approve_adaptive or worker_failed:
                act.needs_wakeup_eval = True
            act.wake_ev.set()

    async def get_detail(self, campaign_id: str) -> GoalDetailResponse:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        intents = await self.db.list_goal_intents(campaign_id)
        facts = await self.db.list_goal_facts(campaign_id)
        events = await self.db.list_goal_events(campaign_id)
        install_requests = await self.db.list_goal_install_requests(campaign_id)

        act = self._active.get(campaign_id)
        if act is not None:
            pool_status = act.pool.status_snapshot()
        else:
            pool, _ = await self._build_pool_for_campaign(campaign)
            pool_status = pool.status_snapshot()
        pool_status = await self._enrich_pool_status_with_quotas(pool_status)

        diffs = self._compute_worktree_diffs(campaign)
        checkpoints = self.list_checkpoints(campaign_id)

        return GoalDetailResponse(
            campaign=campaign,
            intents=intents,
            facts=facts,
            events=events,
            install_requests=install_requests,
            brain_pool_status=pool_status,
            worktree_diffs=diffs,
            checkpoints=checkpoints,
        )

    async def search_traces(self, campaign_id: str, query: str) -> list[GoalTraceMatch]:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        q = query.strip().lower()
        if not q:
            return []
        intents = await self.db.list_goal_intents(campaign_id)
        matches: list[GoalTraceMatch] = []
        for it in intents:
            if not it.run_id:
                continue
            run = await self.db.get_run(it.run_id)
            if run is None:
                continue
            lp = Path(run.log_path)
            if not lp.is_file():
                continue
            lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
            for idx, ln in enumerate(lines, start=1):
                if q in ln.lower():
                    matches.append(
                        GoalTraceMatch(
                            intent_id=it.id,
                            intent_title=it.title,
                            run_id=it.run_id,
                            line_number=idx,
                            snippet=ln[:260],
                        )
                    )
                    if len(matches) >= 50:
                        return matches
        return matches

    async def apply_campaign_worktrees(self, campaign_id: str) -> dict[str, list[str]]:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        applied: dict[str, list[str]] = {}
        for _rid, wt in campaign.campaign_worktrees.items():
            wt_p = Path(wt["worktree_path"])
            tgt_p = Path(wt["target_path"])
            if wt_p.is_dir() and tgt_p.is_dir():
                files = apply_worktree_changes(tgt_p, wt_p)
                applied[wt.get("repo_name", _rid)] = files
        await self._emit_event(
            campaign_id,
            "complete",
            "Applied campaign worktree changes to target repositories",
            ", ".join(f"{k}: {len(v)} file(s)" for k, v in applied.items()),
        )
        return applied

    async def discard_campaign_worktrees(self, campaign_id: str) -> bool:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        for _rid, wt in campaign.campaign_worktrees.items():
            wt_p = Path(wt["worktree_path"])
            tgt_p = Path(wt["target_path"])
            if wt_p.exists() and tgt_p.is_dir():
                discard_worktree(tgt_p, wt_p, wt.get("worktree_branch"))
        await self.db.update_goal(campaign_id, campaign_worktrees={}, updated_at=utc_now_iso())
        return True

    async def shutdown(self) -> None:
        for cid in list(self._active.keys()):
            act = self._active[cid]
            act.cancelled = True
            act.wake_ev.set()
            if act.loop_task and not act.loop_task.done():
                act.loop_task.cancel()
        for t in list(self._background_tasks):
            if not t.done():
                t.cancel()
        self._background_tasks.clear()
