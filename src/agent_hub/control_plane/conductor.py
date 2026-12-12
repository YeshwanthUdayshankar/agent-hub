"""Always-On Control Plane Conductor (Main Orchestrator Agent).

Runs continuously inside the Agent Hub daemon:
  1. Executes deterministic, $0-token telemetry probes on every heartbeat (LLM Quota Governor +
     Health & Failure Sentinel) so the always-on loop never burns LLM quota while idle.
  2. Evaluates expandable Core Goals in priority order.
  3. Escalates to LLM reasoning ONLY when anomalies, new custom goals, or upgrade decisions
     arise — and ONLY if the LLM Quota Governor admits a healthy/local brain above soft reserve.
  4. Delegates App Upgrades to `agent_app_upgrader`, which launches an isolated-worktree Goal
     Campaign requiring `./scripts/verify_all.sh` and gates final merge in Human Attention Inbox.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.control_plane.llm_governor import LLMGovernor
from agent_hub.control_plane.permissions import (
    HUMAN_ONLY_FORBIDDEN_ACTIONS,
    PERMISSION_TIER_CATALOG,
    authorize_agent_action,
    build_policy_for_tier,
    compile_agent_permission_policy,
    compile_execution_mandate_for_agent,
    infer_default_tier,
)
from agent_hub.control_plane.probes import (
    BUILTIN_PROBES,
    SPECIALIST_BLUEPRINTS,
    execute_deterministic_probes,
)
from agent_hub.control_plane.upgrade_evaluator import (
    discover_goal_upgrade_candidates,
    evaluate_upgrade_proposal,
)
from agent_hub.db import HubDatabase
from agent_hub.models import (
    ControlPlaneActionRecord,
    ControlPlaneActionResolveRequest,
    ControlPlaneAgentCreateRequest,
    ControlPlaneAgentRecord,
    ControlPlaneAgentUpdateRequest,
    ControlPlaneConfigUpdateRequest,
    ControlPlaneGoalCreateRequest,
    ControlPlaneGoalRecord,
    ControlPlaneGoalUpdateRequest,
    ControlPlaneOverviewResponse,
    ControlPlanePermissionCheckRequest,
    ControlPlaneStateRecord,
    ControlPlaneUpgradeRequest,
    GoalCreateRequest,
    UpgradeReasoningScorecard,
)
from agent_hub.policy import load_policy
from agent_hub.runner.goal_orchestrator import GoalOrchestrator

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:48] or f"goal-{uuid.uuid4().hex[:6]}"


CORE_AGENTS_SEED: list[dict[str, Any]] = [
    {
        "id": "agent_conductor",
        "name": "Main Control Plane Orchestrator",
        "role": "conductor",
        "description": (
            "Always-on supervisor agent that evaluates Core Goals, delegates to specialist agents, "
            "prevents quota exhaustion, and decides when to spawn new agents or propose app upgrades."
        ),
        "execution_mode": "hybrid",
        "brain_preference": "local-first",
        "trigger_mode": "every_tick",
        "interval_minutes": 1,
        "autonomy_level": "propose_upgrade",
        "permission_tier": "L3_delegator",
        "capabilities": ["orchestrate", "delegate", "spawn_agents", "propose_upgrades"],
        "is_builtin": True,
    },
    {
        "id": "agent_llm_governor",
        "name": "LLM Quota & Budget Governor",
        "role": "llm_governor",
        "description": (
            "Continuously monitors configured LLM quotas (live agy usage windows, API rate limits, "
            "5h/24h token & USD spend), soft-rerouting at 25% remaining and hard-reserving at 15%."
        ),
        "execution_mode": "deterministic",
        "brain_preference": "deterministic",
        "trigger_mode": "every_tick",
        "interval_minutes": 1,
        "autonomy_level": "observe",
        "permission_tier": "L1_advisor",
        "capabilities": ["quota_probe", "soft_reroute", "hard_reserve", "failover"],
        "is_builtin": True,
    },
    {
        "id": "agent_app_upgrader",
        "name": "App Upgrade & Evolution Agent",
        "role": "app_upgrader",
        "description": (
            "Implements approved/proposed Agent Hub upgrades in isolated worktree branches, runs "
            "./scripts/verify_all.sh, and submits verified proposals to Human Attention Inbox."
        ),
        "execution_mode": "llm",
        "brain_preference": "auto",
        "trigger_mode": "on_failure",
        "interval_minutes": 60,
        "autonomy_level": "propose_upgrade",
        "permission_tier": "L2_sandboxed_executor",
        "capabilities": ["worktree_upgrade", "verify_all", "pr_proposal"],
        "is_builtin": True,
    },
    {
        "id": "agent_reliability",
        "name": "Health & Failure Sentinel",
        "role": "reliability",
        "description": (
            "Detects recurring run/goal failures, stale workspaces, and security incidents, "
            "recommending targeted upgrades or specialist agents to the Main Orchestrator."
        ),
        "execution_mode": "deterministic",
        "brain_preference": "deterministic",
        "trigger_mode": "every_tick",
        "interval_minutes": 1,
        "autonomy_level": "observe",
        "permission_tier": "L0_observer",
        "capabilities": ["failure_cluster_scan", "health_check", "anomaly_detection"],
        "is_builtin": True,
    },
]

CORE_GOALS_SEED: list[dict[str, Any]] = [
    {
        "id": "cpg_preserve_llm_quota",
        "slug": "preserve-llm-quota",
        "title": "Preserve LLM Quota Headroom & Prevent Exhaustion",
        "description": (
            "Continuously monitor every configured LLM provider and coding CLI. Soft-reroute to "
            "healthier or local brains at 25% remaining and enforce a 15% hard reserve floor for background calls."
        ),
        "category": "quota_governance",
        "priority": 10,
        "assigned_agent_id": "agent_llm_governor",
        "is_core": True,
    },
    {
        "id": "cpg_maintain_reliability",
        "slug": "maintain-reliability",
        "title": "Detect Recurring Failures & Keep Workspaces Healthy",
        "description": (
            "Scan recent runs and goal campaigns for repeated failures or sandbox auth/network issues, "
            "escalating actionable remediation proposals to the Main Orchestrator."
        ),
        "category": "reliability",
        "priority": 20,
        "assigned_agent_id": "agent_reliability",
        "is_core": True,
    },
    {
        "id": "cpg_evolve_agent_hub",
        "slug": "evolve-agent-hub",
        "title": "Continuously Propose & Verify Agent Hub Upgrades",
        "description": (
            "When recurring gaps or new core goals require app improvements, spin up an isolated "
            "worktree upgrade branch, run ./scripts/verify_all.sh, and queue human review in Attention Inbox."
        ),
        "category": "app_upgrade",
        "priority": 30,
        "assigned_agent_id": "agent_app_upgrader",
        "is_core": True,
    },
]


class ControlPlaneConductor:
    """Always-on Main Orchestrator that supervises specialist agents and Core Goals."""

    def __init__(
        self,
        config: HubConfig,
        db: HubDatabase,
        goal_orchestrator: GoalOrchestrator,
        *,
        on_event: Any = None,
    ) -> None:
        self.config = config
        self.db = db
        self.goal_orchestrator = goal_orchestrator
        self._on_event = on_event
        self.governor = LLMGovernor(config, db)
        self._loop_task: asyncio.Task[None] | None = None
        self._stop_ev = asyncio.Event()
        self._wake_ev = asyncio.Event()
        self._tick_lock = asyncio.Lock()

    async def _notify_update(self, reason: str = "updated") -> None:
        if self._on_event is None:
            return
        try:
            await self._on_event({"type": "control_plane_updated", "reason": reason})
        except Exception:
            pass

    async def bootstrap(self) -> None:
        """Idempotently seed default Control Plane state, specialist agents, and Core Goals."""
        now = _utc_now()
        await self.db.get_control_plane_state()

        org_pol = load_policy(self.config)
        existing_agents = {a.id: a for a in await self.db.list_control_plane_agents()}
        for spec in CORE_AGENTS_SEED:
            prev = existing_agents.get(spec["id"])
            if prev is not None:
                # Backfill new v9/v10 contract fields on existing seeded built-in agents
                needs_perm_hash = not (prev.permission_policy and prev.permission_policy.policy_hash)
                if (
                    not prev.is_builtin
                    or needs_perm_hash
                    or (prev.execution_mode != spec["execution_mode"] and prev.role == spec["role"])
                ):
                    prev.is_builtin = True
                    prev.execution_mode = spec["execution_mode"]
                    prev.trigger_mode = spec["trigger_mode"]
                    prev.interval_minutes = spec["interval_minutes"]
                    prev.autonomy_level = spec["autonomy_level"]
                    if not prev.capabilities:
                        prev.capabilities = list(spec["capabilities"])
                    if needs_perm_hash:
                        prev.permission_policy = build_policy_for_tier(
                            spec["permission_tier"],
                            allowed_probes=[c for c in spec["capabilities"] if c in {p["id"] for p in BUILTIN_PROBES}],
                            org_policy=org_pol,
                        )
                    prev.updated_at = now
                    await self.db.upsert_control_plane_agent(prev)
                continue
            seeded_perm = build_policy_for_tier(
                spec["permission_tier"],
                allowed_probes=[c for c in spec["capabilities"] if c in {p["id"] for p in BUILTIN_PROBES}],
                org_policy=org_pol,
            )
            await self.db.upsert_control_plane_agent(
                ControlPlaneAgentRecord(
                    id=spec["id"],
                    name=spec["name"],
                    role=spec["role"],
                    description=spec["description"],
                    enabled=True,
                    status="idle",
                    execution_mode=spec["execution_mode"],
                    brain_preference=spec["brain_preference"],
                    trigger_mode=spec["trigger_mode"],
                    interval_minutes=spec["interval_minutes"],
                    autonomy_level=spec["autonomy_level"],
                    capabilities=list(spec["capabilities"]),
                    permission_policy=seeded_perm,
                    is_builtin=True,
                    created_at=now,
                    updated_at=now,
                )
            )

        existing_goals = {g.slug for g in await self.db.list_control_plane_goals()}
        for gspec in CORE_GOALS_SEED:
            if gspec["slug"] in existing_goals:
                continue
            await self.db.upsert_control_plane_goal(
                ControlPlaneGoalRecord(
                    id=gspec["id"],
                    slug=gspec["slug"],
                    title=gspec["title"],
                    description=gspec["description"],
                    category=gspec["category"],
                    priority=gspec["priority"],
                    status="active",
                    assigned_agent_id=gspec["assigned_agent_id"],
                    is_core=bool(gspec["is_core"]),
                    created_at=now,
                    updated_at=now,
                )
            )

    async def start(self) -> None:
        await self.bootstrap()
        self._stop_ev.clear()
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._run_loop(), name="control-plane-conductor")

    async def stop(self) -> None:
        self._stop_ev.set()
        self._wake_ev.set()
        if self._loop_task is not None and not self._loop_task.done():
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        self._loop_task = None

    def wake(self) -> None:
        self._wake_ev.set()

    async def _run_loop(self) -> None:
        # Initial fast probe shortly after boot so Control Plane UI has live quota data immediately
        try:
            await asyncio.sleep(1.5)
            if not self._stop_ev.is_set():
                await self.run_tick(reason="startup", probe_live_clis=True)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.debug("Control Plane startup tick failed: %s", exc)

        while not self._stop_ev.is_set():
            try:
                state = await self.db.get_control_plane_state()
                interval = max(10, int(state.tick_interval_seconds or 60))
                self._wake_ev.clear()
                try:
                    await asyncio.wait_for(self._wake_ev.wait(), timeout=float(interval))
                except TimeoutError:
                    pass
                if self._stop_ev.is_set():
                    break
                state = await self.db.get_control_plane_state()
                if state.enabled and not state.paused:
                    await self.run_tick(reason="scheduled_heartbeat", probe_live_clis=True)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Control Plane loop error: %s", exc)
                await asyncio.sleep(5.0)

    async def _touch_agent(
        self, agent_id: str, *, status: str, summary: str, increment_runs: bool = True
    ) -> None:
        ag = await self.db.get_control_plane_agent(agent_id)
        if ag is None:
            return
        now = _utc_now()
        ag.status = status  # type: ignore[assignment]
        ag.last_run_at = now
        ag.last_summary = summary[:320]
        if increment_runs:
            ag.run_count += 1
        ag.updated_at = now
        await self.db.upsert_control_plane_agent(ag)

    async def _detect_recurring_failures(self) -> list[dict[str, Any]]:
        """Deterministic $0-token scan for repeated run failures in the past 24 hours."""
        cutoff = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
        runs = await self.db.list_runs(limit=100)
        buckets: dict[str, list[Any]] = {}
        for r in runs:
            if r.status not in ("failed", "timed_out"):
                continue
            if (r.started_at or "") < cutoff:
                continue
            key = f"{r.asset_name or r.adapter}:{r.exit_code}"
            buckets.setdefault(key, []).append(r)

        anomalies: list[dict[str, Any]] = []
        for key, group in buckets.items():
            if len(group) >= 2:
                timestamps = sorted((r.started_at or "") for r in group)
                anomalies.append(
                    {
                        "signature": key,
                        "count": len(group),
                        "sample_run_ids": [r.id for r in group[:3]],
                        "asset_name": group[0].asset_name,
                        "exit_code": group[0].exit_code,
                        "latest_failure_at": timestamps[-1] if timestamps else "",
                        "failure_timestamps": timestamps,
                    }
                )
        return anomalies

    async def _sync_pending_upgrade_campaigns(self) -> None:
        """Refresh upgrade proposal status/branch/verification from linked Goal Campaigns."""
        pending = await self.db.list_control_plane_actions(
            limit=25, action_kind="upgrade_proposal", status="running"
        )
        for act in pending:
            if not act.campaign_id:
                continue
            camp = await self.db.get_goal(act.campaign_id)
            if camp is None:
                continue
            branch = act.worktree_branch
            if not branch and camp.campaign_worktrees:
                first_wt = next(iter(camp.campaign_worktrees.values()), None)
                if isinstance(first_wt, dict) and first_wt.get("worktree_branch"):
                    branch = str(first_wt["worktree_branch"])
            if camp.status == "completed":
                await self.db.update_control_plane_action(
                    act.id,
                    status="pending_approval",
                    worktree_branch=branch,
                    verification_status="verified",
                    detail=(
                        f"{act.detail}\n\nCampaign {camp.id} completed on branch '{branch or 'worktree'}'. "
                        "Ready for human review & merge."
                    )[:2000],
                )
            elif camp.status in ("failed", "cancelled"):
                await self.db.update_control_plane_action(
                    act.id,
                    status="failed",
                    worktree_branch=branch,
                    verification_status="failed",
                )

    async def run_tick(
        self,
        *,
        reason: str = "manual",
        probe_live_clis: bool = True,
        force_live_probe: bool = False,
    ) -> dict[str, Any]:
        """Execute one Main Orchestrator heartbeat cycle (hybrid: $0 deterministic first)."""
        async with self._tick_lock:
            await self.bootstrap()
            now = _utc_now()
            state = await self.db.get_control_plane_state()
            decisions: list[str] = []

            # 1. Delegate to LLM Quota Governor ($0 tokens)
            quotas = await self.governor.refresh_quotas(
                probe_live_clis=probe_live_clis,
                force_live_probe=force_live_probe,
            )
            soft_list = [q for q in quotas if q.state == "soft_reroute"]
            hard_list = [q for q in quotas if q.state in ("hard_reserved", "cooldown")]
            healthy_list = [q for q in quotas if q.state in ("healthy", "unlimited")]

            gov_summary = (
                f"{len(healthy_list)} healthy/unlimited, {len(soft_list)} soft-reroute, "
                f"{len(hard_list)} hard-reserved across {len(quotas)} configured brain(s)."
            )
            await self._touch_agent(
                "agent_llm_governor",
                status="throttled" if hard_list else "idle",
                summary=gov_summary,
            )
            decisions.append(f"LLM Governor: {gov_summary}")

            # 2. Delegate to Health & Failure Sentinel ($0 tokens)
            anomalies = await self._detect_recurring_failures()
            rel_summary = (
                f"Detected {len(anomalies)} recurring failure cluster(s) in last 24h."
                if anomalies
                else "All recent runs healthy (0 recurring failure clusters)."
            )
            await self._touch_agent("agent_reliability", status="idle", summary=rel_summary)
            decisions.append(f"Health Sentinel: {rel_summary}")

            # 3. Refresh any running App Upgrade campaigns
            await self._sync_pending_upgrade_campaigns()

            # 3b. Run due custom specialist agents according to their trigger_mode
            all_agents = await self.db.list_control_plane_agents()
            now_dt = datetime.now(UTC)
            for custom_ag in all_agents:
                if custom_ag.is_builtin or not custom_ag.enabled:
                    continue
                is_due = False
                if custom_ag.trigger_mode == "every_tick":
                    is_due = True
                elif custom_ag.trigger_mode == "on_failure" and anomalies:
                    is_due = True
                elif custom_ag.trigger_mode == "interval":
                    if not custom_ag.last_run_at:
                        is_due = True
                    else:
                        try:
                            last_dt = datetime.fromisoformat(custom_ag.last_run_at)
                            if (now_dt - last_dt) >= timedelta(minutes=max(1, custom_ag.interval_minutes)):
                                is_due = True
                        except Exception:
                            is_due = True
                if is_due:
                    try:
                        run_res = await self._execute_specialist_agent(custom_ag, reason="scheduled_heartbeat")
                        decisions.append(f"{custom_ag.name}: {run_res['summary']}")
                    except Exception as exc:
                        logger.debug("Custom specialist agent %s failed: %s", custom_ag.id, exc)

            # 4. Evaluate active Core Goals in priority order
            goals = await self.db.list_control_plane_goals()
            for g in goals:
                if g.status != "active":
                    continue
                if g.category == "quota_governance":
                    g.last_evaluated_at = now
                    g.last_outcome = gov_summary
                    g.updated_at = now
                    await self.db.upsert_control_plane_goal(g)
                elif g.category == "reliability":
                    g.last_evaluated_at = now
                    g.last_outcome = rel_summary
                    g.updated_at = now
                    await self.db.upsert_control_plane_goal(g)
                elif g.category == "app_upgrade":
                    all_recent_up = await self.db.list_control_plane_actions(
                        limit=100, action_kind="upgrade_proposal"
                    )
                    pending_up = [a for a in all_recent_up if a.status == "pending_approval"]
                    running_up = [a for a in all_recent_up if a.status == "running"]
                    # Auto-propose a verified upgrade if a genuinely NEW recurring failure anomaly is detected
                    # (never re-propose a failure signature that was already approved/rejected unless >= 2 new
                    # failures occurred strictly AFTER the prior resolution timestamp).
                    if (
                        anomalies
                        and state.auto_spawn_upgrades
                        and (len(pending_up) + len(running_up)) < state.max_concurrent_upgrades
                    ):
                        chosen_anomaly: dict[str, Any] | None = None
                        for cand in anomalies:
                            sig = cand["signature"]
                            prior_matches = [
                                a
                                for a in all_recent_up
                                if (a.metadata or {}).get("anomaly_signature") == sig
                                or sig in (a.detail or "")
                            ]
                            if any(a.status in ("pending_approval", "running") for a in prior_matches):
                                continue
                            if prior_matches:
                                watermark = max(
                                    (a.resolved_at or a.created_at or "") for a in prior_matches
                                )
                                new_after = [
                                    ts for ts in (cand.get("failure_timestamps") or []) if ts > watermark
                                ]
                                if len(new_after) < 2:
                                    continue
                            chosen_anomaly = cand
                            break

                        if chosen_anomaly is not None:
                            admit = await self.governor.admit_brain_call(
                                requested_brain_id="auto",
                                priority="control_plane",
                                allow_reroute=True,
                            )
                            # Only throttle deterministic $0 proposal creation when configured LLM
                            # quotas exist AND are exhausted; headless/fresh setups (no brains yet)
                            # should still surface reviewable proposals.
                            if admit.allowed or not quotas:
                                prop = await self.propose_app_upgrade(
                                    ControlPlaneUpgradeRequest(
                                        title=f"Auto-remediate recurring failure: {chosen_anomaly['asset_name'] or chosen_anomaly['signature']}"[:180],
                                        objective=(
                                            f"Investigate recurring failure '{chosen_anomaly['signature']}' "
                                            f"({chosen_anomaly['count']} failures in 24h; sample runs: {', '.join(chosen_anomaly['sample_run_ids'])}). "
                                            "Implement a targeted fix with regression tests in an isolated worktree branch "
                                            "and verify with ./scripts/verify_all.sh."
                                        ),
                                        goal_id=g.id,
                                        launch_campaign=False,
                                    ),
                                    triggered_by="agent_conductor",
                                    extra_metadata={
                                        "anomaly_signature": chosen_anomaly["signature"],
                                        "latest_failure_at": chosen_anomaly.get("latest_failure_at", ""),
                                        "sample_run_ids": list(chosen_anomaly.get("sample_run_ids") or []),
                                    },
                                )
                                decisions.append(f"App Upgrader: evaluated proposal '{prop.title}' -> {prop.status}.")

                    # Also scan User Goals & Custom Core Goals for capability gaps (deterministic $0 pass)
                    if state.auto_spawn_upgrades and (len(pending_up) + len(running_up)) < state.max_concurrent_upgrades:
                        disc = await self.discover_goal_upgrades(use_llm_critic=False, max_new=1)
                        for cr in disc["created"]:
                            decisions.append(
                                f"Goal Upgrade Discovery: '{cr['title']}' -> {cr['status']} "
                                f"({cr['reasoning']['total_score']}/100, {cr['reasoning']['recommended_layer']})."
                            )
                    g.last_evaluated_at = now
                    g.last_outcome = (
                        f"{len(pending_up)} pending approval, {len(running_up)} running upgrade(s)."
                    )
                    g.updated_at = now
                    await self.db.upsert_control_plane_goal(g)
                else:
                    # Custom expandable Core Goal: evaluate against assigned specialist agent
                    g.last_evaluated_at = now
                    if not g.last_outcome:
                        g.last_outcome = "Active — monitored by Main Orchestrator."
                    g.updated_at = now
                    await self.db.upsert_control_plane_goal(g)

            # Record concise heartbeat decision summary
            summary_line = " | ".join(decisions)[:400]
            state.tick_count += 1
            state.last_tick_at = now
            state.last_decision_summary = summary_line
            state.status = (
                "paused"
                if state.paused
                else ("degraded" if (hard_list and not healthy_list) else "running")
            )
            state.updated_at = now
            await self.db.upsert_control_plane_state(state)
            await self._touch_agent(
                "agent_conductor",
                status="idle" if not state.paused else "throttled",
                summary=f"Tick #{state.tick_count} ({reason}): {summary_line}",
            )

            # Log notable heartbeat or manual tick to action feed
            if reason == "manual" or hard_list or anomalies:
                await self.db.insert_control_plane_action(
                    ControlPlaneActionRecord(
                        id=f"cpa_{uuid.uuid4().hex[:10]}",
                        agent_id="agent_conductor",
                        action_kind="heartbeat",
                        severity="warning" if (hard_list or anomalies) else "info",
                        title=f"Conductor Heartbeat #{state.tick_count} ({reason})",
                        detail=summary_line,
                        status="completed",
                        metadata={
                            "healthy_brains": len(healthy_list),
                            "soft_reroute_brains": len(soft_list),
                            "hard_reserved_brains": len(hard_list),
                            "recurring_anomalies": len(anomalies),
                        },
                        created_at=now,
                    )
                )

            await self._notify_update(reason=f"tick:{reason}")
            return {
                "state": state.model_dump(),
                "decisions": decisions,
                "quotas": [q.model_dump() for q in quotas],
                "anomalies": anomalies,
            }

    async def update_config(
        self, req: ControlPlaneConfigUpdateRequest
    ) -> ControlPlaneStateRecord:
        await self.bootstrap()
        state = await self.db.get_control_plane_state()
        fs = req.model_fields_set
        if "enabled" in fs and req.enabled is not None:
            state.enabled = req.enabled
        if "paused" in fs and req.paused is not None:
            state.paused = req.paused
        if "tick_interval_seconds" in fs and req.tick_interval_seconds is not None:
            state.tick_interval_seconds = int(req.tick_interval_seconds)
        if "soft_reserve_pct" in fs and req.soft_reserve_pct is not None:
            state.soft_reserve_pct = float(req.soft_reserve_pct)
        if "hard_reserve_pct" in fs and req.hard_reserve_pct is not None:
            state.hard_reserve_pct = float(req.hard_reserve_pct)
        if state.hard_reserve_pct > state.soft_reserve_pct:
            state.hard_reserve_pct = state.soft_reserve_pct
        if "auto_spawn_upgrades" in fs and req.auto_spawn_upgrades is not None:
            state.auto_spawn_upgrades = req.auto_spawn_upgrades
        if "max_concurrent_upgrades" in fs and req.max_concurrent_upgrades is not None:
            state.max_concurrent_upgrades = int(req.max_concurrent_upgrades)
        state.status = "paused" if (state.paused or not state.enabled) else "running"
        state.updated_at = _utc_now()
        await self.db.upsert_control_plane_state(state)
        self.wake()
        return state

    async def create_goal(self, req: ControlPlaneGoalCreateRequest) -> ControlPlaneGoalRecord:
        await self.bootstrap()
        now = _utc_now()
        base_slug = _slugify(req.title)
        slug = base_slug
        if await self.db.get_control_plane_goal_by_slug(slug) is not None:
            slug = f"{base_slug}-{uuid.uuid4().hex[:4]}"
        assigned = req.assigned_agent_id
        if not assigned:
            role_default = {
                "quota_governance": "agent_llm_governor",
                "app_upgrade": "agent_app_upgrader",
                "reliability": "agent_reliability",
            }
            assigned = role_default.get(req.category, "agent_conductor")
        rec = ControlPlaneGoalRecord(
            id=f"cpg_{uuid.uuid4().hex[:10]}",
            slug=slug,
            title=req.title.strip(),
            description=req.description.strip(),
            category=req.category,
            priority=req.priority,
            status="active",
            assigned_agent_id=assigned,
            config=dict(req.config),
            is_core=False,
            created_at=now,
            updated_at=now,
        )
        await self.db.upsert_control_plane_goal(rec)
        await self.db.insert_control_plane_action(
            ControlPlaneActionRecord(
                id=f"cpa_{uuid.uuid4().hex[:10]}",
                agent_id="agent_conductor",
                goal_id=rec.id,
                action_kind="heartbeat",
                severity="info",
                title=f"Added Core Goal: {rec.title}",
                detail=f"Assigned to {assigned} (priority {rec.priority}, category {rec.category}).",
                status="completed",
                created_at=now,
            )
        )
        self.wake()
        return rec

    async def update_goal(
        self, goal_id: str, req: ControlPlaneGoalUpdateRequest
    ) -> ControlPlaneGoalRecord | None:
        cur = await self.db.get_control_plane_goal(goal_id)
        if cur is None:
            return None
        fs = req.model_fields_set
        if "title" in fs and req.title is not None:
            cur.title = req.title.strip()
        if "description" in fs and req.description is not None:
            cur.description = req.description.strip()
        if "category" in fs and req.category is not None:
            cur.category = req.category
        if "priority" in fs and req.priority is not None:
            cur.priority = int(req.priority)
        if "status" in fs and req.status is not None:
            cur.status = req.status
        if "assigned_agent_id" in fs:
            cur.assigned_agent_id = req.assigned_agent_id
        if "config" in fs and req.config is not None:
            cur.config = dict(req.config)
        cur.updated_at = _utc_now()
        await self.db.upsert_control_plane_goal(cur)
        self.wake()
        return cur

    async def _record_permission_denial(
        self,
        *,
        agent_id: str,
        action: str,
        rule_id: str,
        reason: str,
        policy_hash: str = "",
        extra_meta: dict[str, Any] | None = None,
    ) -> ControlPlaneActionRecord:
        now = _utc_now()
        sev = "high" if rule_id in ("RULE_L4_HUMAN_ONLY", "RULE_DELEGATION_ESCALATION", "RULE_SANDBOX_REQUIRED") else "warning"
        rec = ControlPlaneActionRecord(
            id=f"cpa_{uuid.uuid4().hex[:10]}",
            agent_id=agent_id,
            action_kind="permission_denied",
            severity=sev,  # type: ignore[arg-type]
            title=f"Permission denied ({rule_id}): {action}",
            detail=reason[:1200],
            status="rejected",
            metadata={
                "rule_id": rule_id,
                "action": action,
                "policy_hash": policy_hash,
                **(extra_meta or {}),
            },
            created_at=now,
            resolved_at=now,
        )
        await self.db.insert_control_plane_action(rec)
        return rec

    async def _count_agent_runs_24h(self, agent_id: str) -> int:
        cutoff = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
        recent = await self.db.list_control_plane_actions(limit=200)
        return sum(
            1
            for a in recent
            if a.agent_id == agent_id
            and a.action_kind in ("health_check", "upgrade_proposal", "quota_probe")
            and (a.created_at or "") >= cutoff
        )

    def _effective_agent_view(self, agent: ControlPlaneAgentRecord) -> ControlPlaneAgentRecord:
        """Apply the live filesystem `policy.yaml` ceiling to an agent's effective boundary."""
        org_pol = load_policy(self.config)
        eff = compile_agent_permission_policy(agent.permission_policy, org_policy=org_pol)
        if eff.policy_hash != agent.permission_policy.policy_hash:
            return agent.model_copy(update={"permission_policy": eff})
        return agent

    async def spawn_agent(
        self, req: ControlPlaneAgentCreateRequest
    ) -> ControlPlaneAgentRecord:
        await self.bootstrap()
        now = _utc_now()
        org_pol = load_policy(self.config)
        exec_mode = req.execution_mode
        brain_pref = "deterministic" if exec_mode == "deterministic" else req.brain_preference
        clean_caps = list(dict.fromkeys(c.strip() for c in req.capabilities if c.strip()))
        clean_assets = list(dict.fromkeys(a.strip() for a in req.bound_asset_ids if a.strip()))
        clean_repos = list(dict.fromkeys(r.strip() for r in req.target_repo_ids if r.strip()))
        known_probes = {p["id"] for p in BUILTIN_PROBES}
        derived_probes = [c for c in clean_caps if c in known_probes]

        if req.permission_policy is not None:
            raw_pol = req.permission_policy.model_copy(
                update={
                    "allowed_asset_ids": req.permission_policy.allowed_asset_ids or clean_assets,
                    "allowed_repo_ids": req.permission_policy.allowed_repo_ids or clean_repos,
                    "allowed_probes": req.permission_policy.allowed_probes or derived_probes,
                }
            )
            eff_policy = compile_agent_permission_policy(raw_pol, org_policy=org_pol)
        else:
            tier = req.permission_tier or infer_default_tier(
                role=req.role,
                execution_mode=exec_mode,
                autonomy_level=req.autonomy_level,
            )
            eff_policy = build_policy_for_tier(
                tier,
                allowed_probes=derived_probes,
                allowed_asset_ids=clean_assets,
                allowed_repo_ids=clean_repos,
                org_policy=org_pol,
            )

        # If spawned by another Control Plane agent, enforce monotonic privilege attenuation (child <= parent)
        if req.spawned_by_agent_id:
            parent = await self.db.get_control_plane_agent(req.spawned_by_agent_id)
            if parent is None:
                raise ValueError(f"Spawning parent agent not found: {req.spawned_by_agent_id}")
            dec = authorize_agent_action(
                parent,
                "spawn_agent",
                org_policy=org_pol,
                child_policy=eff_policy,
            )
            if not dec.allowed:
                await self._record_permission_denial(
                    agent_id=parent.id,
                    action="spawn_agent",
                    rule_id=dec.rule_id,
                    reason=dec.reason,
                    policy_hash=dec.policy_hash,
                    extra_meta={"requested_child_name": req.name.strip(), "requested_child_tier": eff_policy.tier},
                )
                raise PermissionError(dec.reason)

        rec = ControlPlaneAgentRecord(
            id=f"agent_{_slugify(req.name).replace('-', '_')}_{uuid.uuid4().hex[:4]}",
            name=req.name.strip(),
            role=req.role,
            description=req.description.strip(),
            enabled=True,
            status="idle",
            execution_mode=exec_mode,
            brain_preference=brain_pref,  # type: ignore[arg-type]
            trigger_mode=req.trigger_mode,
            interval_minutes=int(req.interval_minutes),
            autonomy_level=req.autonomy_level,
            capabilities=clean_caps,
            bound_asset_ids=clean_assets,
            target_repo_ids=clean_repos,
            permission_policy=eff_policy,
            is_builtin=False,
            created_at=now,
            updated_at=now,
        )
        await self.db.upsert_control_plane_agent(rec)
        await self.db.insert_control_plane_action(
            ControlPlaneActionRecord(
                id=f"cpa_{uuid.uuid4().hex[:10]}",
                agent_id=req.spawned_by_agent_id or "agent_conductor",
                action_kind="agent_spawn",
                severity="info",
                title=f"Spawned specialist agent: {rec.name}",
                detail=(
                    f"Tier: {eff_policy.tier} (policy:{eff_policy.policy_hash[:10]}) · "
                    f"Mode: {rec.execution_mode} · Trigger: {rec.trigger_mode} · "
                    f"Capabilities: {', '.join(rec.capabilities) or 'custom'}"
                )[:400],
                status="completed",
                metadata={
                    "spawned_agent_id": rec.id,
                    "permission_tier": eff_policy.tier,
                    "policy_hash": eff_policy.policy_hash,
                },
                created_at=now,
            )
        )
        return rec

    async def update_agent(
        self, agent_id: str, req: ControlPlaneAgentUpdateRequest
    ) -> ControlPlaneAgentRecord | None:
        cur = await self.db.get_control_plane_agent(agent_id)
        if cur is None:
            return None
        org_pol = load_policy(self.config)
        fs = req.model_fields_set
        if "name" in fs and req.name is not None:
            cur.name = req.name.strip()
        if "description" in fs and req.description is not None:
            cur.description = req.description.strip()
        if "enabled" in fs and req.enabled is not None:
            cur.enabled = req.enabled
        if "execution_mode" in fs and req.execution_mode is not None:
            cur.execution_mode = req.execution_mode
            if cur.execution_mode == "deterministic":
                cur.brain_preference = "deterministic"
        if "brain_preference" in fs and req.brain_preference is not None:
            cur.brain_preference = req.brain_preference
        if "trigger_mode" in fs and req.trigger_mode is not None:
            cur.trigger_mode = req.trigger_mode
        if "interval_minutes" in fs and req.interval_minutes is not None:
            cur.interval_minutes = int(req.interval_minutes)
        if "autonomy_level" in fs and req.autonomy_level is not None:
            cur.autonomy_level = req.autonomy_level
        if "capabilities" in fs and req.capabilities is not None:
            cur.capabilities = list(dict.fromkeys(c.strip() for c in req.capabilities if c.strip()))
        if "bound_asset_ids" in fs and req.bound_asset_ids is not None:
            cur.bound_asset_ids = list(dict.fromkeys(a.strip() for a in req.bound_asset_ids if a.strip()))
        if "target_repo_ids" in fs and req.target_repo_ids is not None:
            cur.target_repo_ids = list(dict.fromkeys(r.strip() for r in req.target_repo_ids if r.strip()))

        known_probes = {p["id"] for p in BUILTIN_PROBES}
        derived_probes = [c for c in cur.capabilities if c in known_probes]
        if "permission_policy" in fs and req.permission_policy is not None:
            cur.permission_policy = compile_agent_permission_policy(
                req.permission_policy, org_policy=org_pol
            )
        elif "permission_tier" in fs and req.permission_tier is not None:
            cur.permission_policy = build_policy_for_tier(
                req.permission_tier,
                allowed_probes=derived_probes,
                allowed_asset_ids=cur.bound_asset_ids,
                allowed_repo_ids=cur.target_repo_ids,
                org_policy=org_pol,
            )
        else:
            # Keep policy repo/asset/probe allowlists synced when scope changes
            updated_pol = cur.permission_policy.model_copy(
                update={
                    "allowed_repo_ids": list(cur.target_repo_ids)
                    if "target_repo_ids" in fs
                    else list(cur.permission_policy.allowed_repo_ids),
                    "allowed_asset_ids": list(cur.bound_asset_ids)
                    if "bound_asset_ids" in fs
                    else list(cur.permission_policy.allowed_asset_ids),
                    "allowed_probes": derived_probes
                    if "capabilities" in fs
                    else list(cur.permission_policy.allowed_probes),
                }
            )
            cur.permission_policy = compile_agent_permission_policy(updated_pol, org_policy=org_pol)
        cur.updated_at = _utc_now()
        return await self.db.upsert_control_plane_agent(cur)

    async def check_agent_permission(
        self, agent_id: str, req: ControlPlanePermissionCheckRequest
    ) -> dict[str, Any] | None:
        await self.bootstrap()
        ag = await self.db.get_control_plane_agent(agent_id)
        if ag is None:
            return None
        org_pol = load_policy(self.config)
        runs_24h = await self._count_agent_runs_24h(ag.id)
        child_pol = (
            build_policy_for_tier(req.child_tier, org_policy=org_pol) if req.child_tier is not None else None
        )
        decision = authorize_agent_action(
            ag,
            req.action,
            org_policy=org_pol,
            repo_id=req.repo_id,
            probe_id=req.probe_id,
            asset_id=req.asset_id,
            domains=req.domains,
            allow_edits=req.allow_edits,
            security_profile=req.security_profile,
            runs_today=runs_24h,
            estimated_tokens=req.estimated_tokens,
            estimated_cost_usd=req.estimated_cost_usd,
            child_policy=child_pol,
        )
        compiled_mandate = compile_execution_mandate_for_agent(
            ag,
            title=f"Preview mandate: {ag.name} ({req.action})",
            org_policy=org_pol,
            allow_edits_override=req.allow_edits,
        )
        eff_pol = compile_agent_permission_policy(ag.permission_policy, org_policy=org_pol)
        return {
            "decision": decision.model_dump(),
            "effective_policy": eff_pol.model_dump(),
            "compiled_mandate": compiled_mandate.model_dump(),
            "runs_today": runs_24h,
        }

    async def delete_agent(self, agent_id: str) -> bool:
        cur = await self.db.get_control_plane_agent(agent_id)
        if cur is None:
            return False
        if cur.is_builtin:
            raise ValueError("Built-in Control Plane agents cannot be deleted; disable them instead.")
        return await self.db.delete_control_plane_agent(agent_id)

    async def _execute_specialist_agent(
        self,
        agent: ControlPlaneAgentRecord,
        *,
        reason: str = "manual",
    ) -> dict[str, Any]:
        """Run a custom specialist agent through the deterministic Permission PEP,
        using its allowlisted probes, repo scope, and compiled ExecutionMandate bounds."""
        now = _utc_now()
        org_pol = load_policy(self.config)
        runs_24h = await self._count_agent_runs_24h(agent.id)

        # 1. Fail-closed PEP gate before executing probes
        probe_gate = authorize_agent_action(
            agent,
            "run_probe",
            org_policy=org_pol,
            runs_today=runs_24h,
        )
        if not probe_gate.allowed:
            denial = await self._record_permission_denial(
                agent_id=agent.id,
                action="run_probe",
                rule_id=probe_gate.rule_id,
                reason=probe_gate.reason,
                policy_hash=probe_gate.policy_hash,
            )
            await self._touch_agent(agent.id, status="throttled", summary=f"Blocked: {probe_gate.reason}")
            return {
                "agent_id": agent.id,
                "agent_name": agent.name,
                "execution_mode": agent.execution_mode,
                "probes_run": [],
                "findings": [],
                "summary": f"Permission denied ({probe_gate.rule_id}): {probe_gate.reason}",
                "action": denial.model_dump(),
                "permission_denied": True,
            }

        eff_pol = compile_agent_permission_policy(agent.permission_policy, org_policy=org_pol)
        allowed_caps: list[str] = []
        for cap in agent.capabilities:
            cap_dec = authorize_agent_action(agent, "run_probe", org_policy=org_pol, probe_id=cap)
            if cap_dec.allowed:
                allowed_caps.append(cap)
            else:
                await self._record_permission_denial(
                    agent_id=agent.id,
                    action="run_probe",
                    rule_id=cap_dec.rule_id,
                    reason=cap_dec.reason,
                    policy_hash=cap_dec.policy_hash,
                    extra_meta={"probe_id": cap},
                )

        scoped_repos = list(eff_pol.allowed_repo_ids or agent.target_repo_ids) or None
        probe_res = await execute_deterministic_probes(
            config=self.config,
            db=self.db,
            capabilities=allowed_caps,
            target_repo_ids=scoped_repos,
        )
        findings: list[dict[str, Any]] = list(probe_res["findings"])
        summary: str = str(probe_res["summary"])
        severity: str = str(probe_res["highest_severity"])
        created_action: ControlPlaneActionRecord | None = None

        # 2. Act on findings ONLY if authorized by the agent's deterministic permission boundary
        if findings and agent.autonomy_level in ("propose_upgrade", "run_goal"):
            prop_dec = authorize_agent_action(
                agent,
                "propose_upgrade",
                org_policy=org_pol,
                repo_id=scoped_repos[0] if scoped_repos else None,
            )
            if not prop_dec.allowed:
                await self._record_permission_denial(
                    agent_id=agent.id,
                    action="propose_upgrade",
                    rule_id=prop_dec.rule_id,
                    reason=prop_dec.reason,
                    policy_hash=prop_dec.policy_hash,
                )
                summary = f"{summary} · Proposal skipped ({prop_dec.rule_id})."
            else:
                sig = f"{agent.id}:{findings[0]['probe']}:{findings[0]['title']}"
                recent_props = await self.db.list_control_plane_actions(
                    limit=50, action_kind="upgrade_proposal"
                )
                already = any(
                    (a.metadata or {}).get("anomaly_signature") == sig
                    and a.status in ("pending_approval", "running", "approved", "rejected")
                    for a in recent_props
                )
                if not already:
                    detail_lines = [
                        f"Specialist agent '{agent.name}' ({agent.execution_mode}, {eff_pol.tier}) detected {len(findings)} finding(s):"
                    ]
                    for f in findings:
                        detail_lines.append(f"- [{f['severity']}] {f['title']}: {f['detail']}")
                    if agent.bound_asset_ids:
                        detail_lines.append(f"Bound Library assets: {', '.join(agent.bound_asset_ids)}")

                    wants_launch = agent.autonomy_level == "run_goal" and agent.execution_mode != "deterministic"
                    launch_now = False
                    if wants_launch:
                        goal_dec = authorize_agent_action(
                            agent,
                            "launch_goal",
                            org_policy=org_pol,
                            repo_id=scoped_repos[0] if scoped_repos else None,
                            allow_edits=eff_pol.allow_edits,
                            security_profile=eff_pol.security_profile,
                            runs_today=runs_24h,
                        )
                        if goal_dec.allowed and not goal_dec.requires_human_approval:
                            launch_now = True
                        elif not goal_dec.allowed:
                            await self._record_permission_denial(
                                agent_id=agent.id,
                                action="launch_goal",
                                rule_id=goal_dec.rule_id,
                                reason=goal_dec.reason,
                                policy_hash=goal_dec.policy_hash,
                            )
                    created_action = await self.propose_app_upgrade(
                        ControlPlaneUpgradeRequest(
                            title=f"[{agent.name}] {findings[0]['title']}"[:180],
                            objective="\n".join(detail_lines),
                            target_repo_id=scoped_repos[0] if scoped_repos else None,
                            launch_campaign=launch_now,
                        ),
                        triggered_by=agent.id,
                        extra_metadata={
                            "anomaly_signature": sig,
                            "probes_run": probe_res["probes_run"],
                            "agent_policy_hash": eff_pol.policy_hash,
                        },
                    )
                    summary = f"{summary} · Queued proposal ({created_action.status})."

        if created_action is None and (reason == "manual" or findings):
            created_action = await self.db.insert_control_plane_action(
                ControlPlaneActionRecord(
                    id=f"cpa_{uuid.uuid4().hex[:10]}",
                    agent_id=agent.id,
                    action_kind="health_check",
                    severity=severity,  # type: ignore[arg-type]
                    title=f"{agent.name} ({reason}): {'findings detected' if findings else 'clean'}",
                    detail=summary,
                    status="completed",
                    metadata={
                        "execution_mode": agent.execution_mode,
                        "probes_run": probe_res["probes_run"],
                        "findings_count": len(findings),
                        "bound_asset_ids": list(agent.bound_asset_ids),
                    },
                    created_at=now,
                )
            )

        await self._touch_agent(agent.id, status="idle", summary=summary)
        return {
            "agent_id": agent.id,
            "agent_name": agent.name,
            "execution_mode": agent.execution_mode,
            "probes_run": probe_res["probes_run"],
            "findings": findings,
            "summary": summary,
            "action": created_action.model_dump() if created_action else None,
        }

    async def run_agent(self, agent_id: str, *, reason: str = "manual") -> dict[str, Any] | None:
        """Execute any built-in or custom Control Plane agent immediately (`Run Now`)."""
        await self.bootstrap()
        ag = await self.db.get_control_plane_agent(agent_id)
        if ag is None:
            return None
        if ag.role == "conductor":
            tick = await self.run_tick(reason="manual", probe_live_clis=True, force_live_probe=True)
            return {
                "agent_id": ag.id,
                "agent_name": ag.name,
                "execution_mode": ag.execution_mode,
                "summary": tick["state"]["last_decision_summary"],
                "decisions": tick["decisions"],
            }
        if ag.role == "llm_governor":
            quotas = await self.governor.refresh_quotas(probe_live_clis=True, force_live_probe=True)
            healthy = sum(1 for q in quotas if q.state in ("healthy", "unlimited"))
            summary = f"Refreshed {len(quotas)} LLM brain(s): {healthy} healthy/unlimited."
            await self._touch_agent(ag.id, status="idle", summary=summary)
            return {
                "agent_id": ag.id,
                "agent_name": ag.name,
                "execution_mode": ag.execution_mode,
                "summary": summary,
                "quotas": [q.model_dump() for q in quotas],
            }
        if ag.role == "reliability":
            anomalies = await self._detect_recurring_failures()
            summary = f"Scanned 24h runs: {len(anomalies)} recurring failure cluster(s) detected."
            await self._touch_agent(ag.id, status="idle", summary=summary)
            return {
                "agent_id": ag.id,
                "agent_name": ag.name,
                "execution_mode": ag.execution_mode,
                "summary": summary,
                "anomalies": anomalies,
            }
        if ag.role == "app_upgrader":
            await self._sync_pending_upgrade_campaigns()
            pending = await self.db.list_control_plane_actions(
                limit=15, action_kind="upgrade_proposal", status="pending_approval"
            )
            summary = f"Synced upgrade campaigns: {len(pending)} proposal(s) awaiting human approval."
            await self._touch_agent(ag.id, status="idle", summary=summary)
            return {
                "agent_id": ag.id,
                "agent_name": ag.name,
                "execution_mode": ag.execution_mode,
                "summary": summary,
                "pending_count": len(pending),
            }
        return await self._execute_specialist_agent(ag, reason=reason)

    async def get_catalog(self) -> dict[str, Any]:
        """Return 1-click Specialist Blueprints, built-in deterministic probes, Library assets,
        and tracked repos for the Spawn/Edit Agent builder."""
        assets = await self.db.list_assets()
        repos = await self.db.list_repos()
        seen_names: set[tuple[str, str]] = set()
        library_assets: list[dict[str, Any]] = []
        for a in assets:
            if a.kind not in ("skill", "subagent", "cli-engine"):
                continue
            key = (a.kind, a.name)
            if key in seen_names:
                continue
            seen_names.add(key)
            library_assets.append(
                {
                    "id": a.id,
                    "name": a.name,
                    "kind": a.kind,
                    "description": (a.description or "")[:140],
                }
            )
        org_pol = load_policy(self.config)
        return {
            "blueprints": SPECIALIST_BLUEPRINTS,
            "probes": BUILTIN_PROBES,
            "library_assets": library_assets[:80],
            "repos": [{"id": r.id, "name": r.name} for r in repos],
            "permission_tiers": PERMISSION_TIER_CATALOG,
            "human_only_actions": [
                {"action": k, "reason": v} for k, v in HUMAN_ONLY_FORBIDDEN_ACTIONS.items()
            ],
            "permission_ceiling": org_pol.control_plane.model_dump(),
        }

    async def _find_self_repo_id(self) -> str | None:
        """Locate the tracked `agent-hub` repository in the workspace if registered."""
        repos = await self.db.list_repos()
        pkg_root = Path(__file__).resolve().parents[3]
        for r in repos:
            try:
                if Path(r.path).resolve() == pkg_root:
                    return r.id
            except OSError:
                continue
        for r in repos:
            if r.name.lower() in ("agent-hub", "agent_hub"):
                return r.id
        return None

    async def evaluate_upgrade(
        self,
        req: ControlPlaneUpgradeRequest,
        *,
        goal_evidence: list[str] | None = None,
    ) -> UpgradeReasoningScorecard:
        """Dry-run the strict 4-criterion Upgrade Reasoning Gate without persisting an action."""
        await self.bootstrap()
        admit = await self.governor.admit_brain_call(
            requested_brain_id="auto",
            priority="control_plane",
            allow_reroute=True,
            record_action=False,
        )
        quotas = await self.db.list_control_plane_quotas()
        healthy_cnt = sum(1 for q in quotas if q.state in ("healthy", "unlimited"))
        quota_headroom_ok = True if not quotas else admit.allowed
        return await evaluate_upgrade_proposal(
            config=self.config,
            db=self.db,
            title=req.title,
            objective=req.objective,
            goal_evidence=goal_evidence,
            quota_allowed=quota_headroom_ok,
            healthy_brains_count=max(healthy_cnt, 1 if quota_headroom_ok else 0),
            use_llm_critic=req.use_llm_critic,
        )

    async def discover_goal_upgrades(
        self,
        *,
        use_llm_critic: bool = False,
        max_new: int = 3,
    ) -> dict[str, Any]:
        """Inspect User Goals & custom Core Goals to discover capability gaps and pass each
        candidate through the 4-criterion Upgrade Reasoning Gate."""
        await self.bootstrap()
        candidates = await discover_goal_upgrade_candidates(config=self.config, db=self.db)
        all_recent_up = await self.db.list_control_plane_actions(
            limit=100, action_kind="upgrade_proposal"
        )
        created: list[dict[str, Any]] = []
        skipped = 0
        for cand in candidates:
            if len(created) >= max(1, max_new):
                break
            sig = cand["signature"]
            prior = [
                a
                for a in all_recent_up
                if (a.metadata or {}).get("anomaly_signature") == sig
                or sig in (a.detail or "")
            ]
            if prior:
                if any(a.status in ("pending_approval", "running") for a in prior):
                    skipped += 1
                    continue
                watermark = max((a.resolved_at or a.created_at or "") for a in prior)
                if (cand.get("latest_event_at") or "") <= watermark:
                    skipped += 1
                    continue

            prop = await self.propose_app_upgrade(
                ControlPlaneUpgradeRequest(
                    title=cand["title"],
                    objective=cand["objective"],
                    target_repo_id=cand.get("target_repo_id"),
                    launch_campaign=False,
                    use_llm_critic=use_llm_critic,
                ),
                triggered_by="agent_conductor",
                goal_evidence=list(cand.get("goal_evidence") or []),
                extra_metadata={
                    "anomaly_signature": sig,
                    "source": "goal_discovery",
                    "latest_event_at": cand.get("latest_event_at", ""),
                },
            )
            all_recent_up.insert(0, prop)
            created.append(
                {
                    "id": prop.id,
                    "title": prop.title,
                    "status": prop.status,
                    "reasoning": (prop.metadata or {}).get("reasoning", {}),
                }
            )
        return {
            "candidates_scanned": len(candidates),
            "created": created,
            "skipped_duplicates": skipped,
        }

    async def propose_app_upgrade(
        self,
        req: ControlPlaneUpgradeRequest,
        *,
        triggered_by: str = "agent_app_upgrader",
        goal_evidence: list[str] | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> ControlPlaneActionRecord:
        """Evaluate a candidate App Upgrade through the strict 4-criterion Reasoning Gate.
        Only proposals passing the acceptance bar (score >= 75 and zero policy vetoes, or
        explicit non-vetoed human `force_queue`) enter `pending_approval` / Attention Inbox."""
        await self.bootstrap()
        now = _utc_now()

        # Respect LLM Quota Governor before launching an upgrade campaign
        admit = await self.governor.admit_brain_call(
            requested_brain_id="auto",
            priority="control_plane",
            allow_reroute=True,
            record_action=True,
        )
        quotas = await self.db.list_control_plane_quotas()
        healthy_cnt = sum(1 for q in quotas if q.state in ("healthy", "unlimited"))
        quota_headroom_ok = True if not quotas else admit.allowed

        scorecard = await evaluate_upgrade_proposal(
            config=self.config,
            db=self.db,
            title=req.title,
            objective=req.objective,
            goal_evidence=goal_evidence,
            quota_allowed=quota_headroom_ok,
            healthy_brains_count=max(healthy_cnt, 1 if quota_headroom_ok else 0),
            use_llm_critic=req.use_llm_critic,
        )

        target_repo_id = req.target_repo_id or await self._find_self_repo_id()
        campaign_id: str | None = None
        branch_name = f"agent-hub/cp-upgrade-{uuid.uuid4().hex[:6]}"
        ver_status = "pending"
        detail_parts = [
            req.objective.strip(),
            (
                f"[Reasoning Gate: {scorecard.total_score}/100 · {scorecard.verdict.upper()} · "
                f"Layer: {scorecard.recommended_layer}] {scorecard.critic_summary}"
            ),
        ]

        # Enforce acceptance bar strictly (hard policy vetoes can NEVER be force-queued)
        if scorecard.policy_veto:
            action_status = "rejected"
            ver_status = "vetoed"
            severity_lvl = "high"
        elif scorecard.verdict == "rejected" and not req.force_queue:
            action_status = "rejected"
            ver_status = "rejected_by_gate"
            severity_lvl = "info"
        elif scorecard.verdict == "deferred" and not req.force_queue:
            action_status = "deferred"
            ver_status = "deferred_by_gate"
            severity_lvl = "info"
        else:
            action_status = "pending_approval"
            severity_lvl = "warning"
            if req.launch_campaign and admit.allowed and target_repo_id:
                org_pol = load_policy(self.config)
                upgrader_agent = (
                    await self.db.get_control_plane_agent(triggered_by)
                    or await self.db.get_control_plane_agent("agent_app_upgrader")
                )
                compiled_mandate = (
                    compile_execution_mandate_for_agent(
                        upgrader_agent,
                        title=f"[Upgrade] {req.title.strip()}",
                        org_policy=org_pol,
                    )
                    if upgrader_agent is not None
                    else None
                )
                if upgrader_agent is not None:
                    launch_dec = authorize_agent_action(
                        upgrader_agent,
                        "launch_goal",
                        org_policy=org_pol,
                        repo_id=target_repo_id,
                        allow_edits=compiled_mandate.allow_edits if compiled_mandate else True,
                        security_profile=compiled_mandate.security_profile if compiled_mandate else "safe_sandbox",
                    )
                    if not launch_dec.allowed:
                        await self._record_permission_denial(
                            agent_id=upgrader_agent.id,
                            action="launch_goal",
                            rule_id=launch_dec.rule_id,
                            reason=launch_dec.reason,
                            policy_hash=launch_dec.policy_hash,
                        )
                        detail_parts.append(
                            f"Campaign auto-launch blocked by Permission PEP ({launch_dec.rule_id}): {launch_dec.reason}"
                        )
                        compiled_mandate = None
                        upgrader_agent = None
                if upgrader_agent is not None:
                    upgrade_prompt = (
                        f"[Control Plane App Upgrade Proposal — Isolated Branch '{branch_name}']\n"
                        f"Title: {req.title.strip()}\n"
                        f"Recommended Layer: {scorecard.recommended_layer}\n\n"
                        f"Objective:\n{req.objective.strip()}\n\n"
                        "Mandatory Guardrails (AGENTS.md):\n"
                        "- Work strictly inside the isolated campaign worktree branch (NEVER push to main or tag v*).\n"
                        "- Update behavioral tests in tests/ and UI E2E if applicable.\n"
                        "- Run `./scripts/verify_all.sh` and record verification status before finishing.\n"
                        "- Leave final merge approval to the human via Human Attention Inbox."
                    )
                    try:
                        camp = await self.goal_orchestrator.create_goal(
                            GoalCreateRequest(
                                title=f"[Upgrade] {req.title.strip()}"[:140],
                                goal_prompt=upgrade_prompt,
                                target_repo_ids=[target_repo_id],
                                allow_edits=compiled_mandate.allow_edits if compiled_mandate else True,
                                security_profile=compiled_mandate.security_profile if compiled_mandate else "safe_sandbox",
                                network_allowlist=list(compiled_mandate.allowed_domains) if compiled_mandate else [],
                                max_tokens_budget=compiled_mandate.max_tokens if compiled_mandate else None,
                                max_duration_seconds=compiled_mandate.max_duration_seconds if compiled_mandate else None,
                                brain_pool=[admit.selected_brain_id] if admit.selected_brain_id else [],
                            )
                        )
                        campaign_id = camp.id
                        action_status = "running"
                        mandate_note = (
                            f", mandate:{compiled_mandate.mandate_hash[:10]}" if compiled_mandate else ""
                        )
                        detail_parts.append(
                            f"Launched isolated-worktree Goal Campaign '{camp.id}' "
                            f"(brain: {admit.selected_brain_id or 'auto'}{mandate_note}, requires human approval before execution & merge)."
                        )
                    except Exception as exc:
                        detail_parts.append(f"Deferred campaign launch ({exc}); queued as proposal for human review.")
            elif req.launch_campaign and not admit.allowed:
                detail_parts.append(
                    f"Deferred campaign execution due to LLM Quota Governor: {admit.reason}"
                )

        action = ControlPlaneActionRecord(
            id=f"cpa_{uuid.uuid4().hex[:10]}",
            agent_id=triggered_by,
            goal_id=req.goal_id or "cpg_evolve_agent_hub",
            action_kind="upgrade_proposal",
            severity=severity_lvl,  # type: ignore[arg-type]
            title=req.title.strip()[:180],
            detail="\n".join(detail_parts)[:2000],
            status=action_status,  # type: ignore[arg-type]
            campaign_id=campaign_id,
            worktree_branch=branch_name if action_status in ("pending_approval", "running") else None,
            verification_status=ver_status,
            metadata={
                "target_repo_id": target_repo_id,
                "selected_brain_id": admit.selected_brain_id,
                "quota_allowed": admit.allowed,
                "reasoning": scorecard.model_dump(),
                **(extra_metadata or {}),
            },
            created_at=now,
            resolved_at=now if action_status in ("rejected", "deferred") else None,
        )
        await self.db.insert_control_plane_action(action)
        await self._touch_agent(
            "agent_app_upgrader",
            status="running" if campaign_id else "idle",
            summary=f"Evaluated '{action.title}': {scorecard.total_score}/100 ({action.status}).",
        )
        await self._notify_update(reason="upgrade_proposed")
        return action

    async def resolve_action(
        self, action_id: str, req: ControlPlaneActionResolveRequest
    ) -> ControlPlaneActionRecord | None:
        cur = await self.db.get_control_plane_action(action_id)
        if cur is None:
            return None
        # Idempotency guard: already resolved actions are never re-launched or double-applied
        if cur.status in ("approved", "rejected"):
            return cur
        now = _utc_now()
        notes = (req.notes or "").strip()
        detail_parts = [cur.detail]
        launched_campaign_id = cur.campaign_id
        new_meta = dict(cur.metadata or {})

        # When approving a drafted upgrade proposal that has no Goal Campaign yet, launch
        # an isolated-worktree Goal Campaign (respecting LLM Quota Governor & AGENTS.md).
        if (
            req.decision == "approved"
            and cur.action_kind == "upgrade_proposal"
            and not cur.campaign_id
            and req.launch_campaign
        ):
            target_repo_id = new_meta.get("target_repo_id") or await self._find_self_repo_id()
            if target_repo_id:
                admit = await self.governor.admit_brain_call(
                    requested_brain_id="auto",
                    priority="control_plane",
                    allow_reroute=True,
                    record_action=True,
                )
                if admit.allowed:
                    branch_name = cur.worktree_branch or f"agent-hub/cp-upgrade-{uuid.uuid4().hex[:6]}"
                    upgrade_prompt = (
                        f"[Approved Control Plane Upgrade — Isolated Branch '{branch_name}']\n"
                        f"Title: {cur.title}\n\n"
                        f"Objective:\n{cur.detail}\n\n"
                        "Mandatory Guardrails (AGENTS.md):\n"
                        "- Work strictly inside the isolated campaign worktree branch (NEVER push to main or tag v*).\n"
                        "- Update behavioral tests in tests/ and UI E2E if applicable.\n"
                        "- Run `./scripts/verify_all.sh` and record verification status before finishing."
                    )
                    org_pol = load_policy(self.config)
                    upgrader = await self.db.get_control_plane_agent("agent_app_upgrader")
                    compiled_mandate = (
                        compile_execution_mandate_for_agent(
                            upgrader,
                            title=f"[Upgrade] {cur.title}",
                            org_policy=org_pol,
                        )
                        if upgrader is not None
                        else None
                    )
                    try:
                        camp = await self.goal_orchestrator.create_goal(
                            GoalCreateRequest(
                                title=f"[Upgrade] {cur.title}"[:140],
                                goal_prompt=upgrade_prompt,
                                target_repo_ids=[str(target_repo_id)],
                                allow_edits=compiled_mandate.allow_edits if compiled_mandate else True,
                                security_profile=compiled_mandate.security_profile if compiled_mandate else "safe_sandbox",
                                network_allowlist=list(compiled_mandate.allowed_domains) if compiled_mandate else [],
                                max_tokens_budget=compiled_mandate.max_tokens if compiled_mandate else None,
                                max_duration_seconds=compiled_mandate.max_duration_seconds if compiled_mandate else None,
                                brain_pool=[admit.selected_brain_id] if admit.selected_brain_id else [],
                            )
                        )
                        launched_campaign_id = camp.id
                        new_meta["launched_on_approve"] = True
                        new_meta["selected_brain_id"] = admit.selected_brain_id
                        if compiled_mandate is not None:
                            new_meta["mandate_hash"] = compiled_mandate.mandate_hash
                            new_meta["mandate_security_profile"] = compiled_mandate.security_profile
                        detail_parts.append(
                            f"[Approved] Launched isolated-worktree Goal Campaign '{camp.id}' "
                            f"(brain: {admit.selected_brain_id or 'auto'}"
                            f"{f', mandate:{compiled_mandate.mandate_hash[:10]}' if compiled_mandate else ''})."
                        )
                    except Exception as exc:
                        detail_parts.append(f"[Approved] Campaign launch deferred: {exc}")
                else:
                    detail_parts.append(
                        f"[Approved] Deferred campaign launch due to LLM Quota Governor: {admit.reason}"
                    )

        if notes:
            detail_parts.append(f"[Human {req.decision}]: {notes}")
        new_detail = "\n\n".join(p for p in detail_parts if p)
        updated = await self.db.update_control_plane_action(
            action_id,
            status=req.decision,
            detail=new_detail[:2000],
            campaign_id=launched_campaign_id,
            metadata=new_meta,
            resolved_at=now,
        )
        await self._notify_update(reason=f"action_{req.decision}")
        return updated

    async def get_overview(self) -> ControlPlaneOverviewResponse:
        await self.bootstrap()
        state = await self.db.get_control_plane_state()
        quotas = await self.db.list_control_plane_quotas()
        if not quotas:
            quotas = await self.governor.refresh_quotas(probe_live_clis=False)
        goals = await self.db.list_control_plane_goals()
        agents = [self._effective_agent_view(a) for a in await self.db.list_control_plane_agents()]
        actions = await self.db.list_control_plane_actions(limit=40)
        all_upgrades = await self.db.list_control_plane_actions(
            limit=40, action_kind="upgrade_proposal"
        )
        pending_upgrades = [
            a for a in all_upgrades if a.status in ("pending_approval", "running")
        ]
        evaluated_upgrades = [
            a for a in all_upgrades if a.status in ("deferred", "rejected", "approved")
        ][:20]
        org_pol = load_policy(self.config)
        summary = {
            "total_brains": len(quotas),
            "healthy_brains": sum(1 for q in quotas if q.state in ("healthy", "unlimited")),
            "soft_reroute_brains": sum(1 for q in quotas if q.state == "soft_reroute"),
            "hard_reserved_brains": sum(1 for q in quotas if q.state in ("hard_reserved", "cooldown")),
            "active_goals": sum(1 for g in goals if g.status == "active"),
            "active_agents": sum(1 for a in agents if a.enabled),
            "pending_upgrades": len(pending_upgrades),
            "deferred_upgrades": sum(1 for a in all_upgrades if a.status == "deferred"),
            "rejected_upgrades": sum(1 for a in all_upgrades if a.status == "rejected"),
            "permission_denials": sum(1 for a in actions if a.action_kind == "permission_denied"),
            "max_agent_tier_ceiling": org_pol.control_plane.max_agent_tier,
            "lowest_remaining_pct": min((q.effective_remaining_pct for q in quotas), default=100.0),
        }
        return ControlPlaneOverviewResponse(
            state=state,
            quotas=quotas,
            goals=goals,
            agents=agents,
            actions=actions,
            pending_upgrades=pending_upgrades,
            evaluated_upgrades=evaluated_upgrades,
            summary=summary,
        )
