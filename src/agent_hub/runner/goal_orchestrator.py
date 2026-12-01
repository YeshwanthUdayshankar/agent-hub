from __future__ import annotations

import asyncio
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.models import (
    GoalApproveRequest,
    GoalCampaignRecord,
    GoalCreateRequest,
    GoalDetailResponse,
    GoalEventRecord,
    GoalIntentRecord,
    GoalIntentUpdateRequest,
    GoalTraceMatch,
    RunRequest,
)
from agent_hub.runner.env_redactor import build_run_env
from agent_hub.runner.goal_planner import (
    PlannedIntentSpec,
    compute_dedup_key,
    distill_worker_run_to_facts,
    evaluate_graph_wakeup,
    generate_goal_plan,
)
from agent_hub.runner.orchestrator import RunOrchestrator
from agent_hub.runner.providers import ModelPool, resolve_brain_pool
from agent_hub.runner.worktree import (
    apply_worktree_changes,
    create_worktree,
    discard_worktree,
    get_worktree_diff,
    has_commits,
    is_git_repo,
)
from agent_hub.scanner import utc_now_iso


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
        self._active: dict[str, _ActiveCampaign] = {}
        self._global_listeners: set[asyncio.Queue[dict[str, Any]]] = set()

    @property
    def active_count(self) -> int:
        return sum(1 for c in self._active.values() if c.loop_task and not c.loop_task.done())

    def _campaign_dir(self, campaign_id: str) -> Path:
        d = (self.config.runs_dir / "goals" / campaign_id).resolve()
        d.mkdir(parents=True, exist_ok=True)
        (d / "traces").mkdir(parents=True, exist_ok=True)
        (d / "workspace").mkdir(parents=True, exist_ok=True)
        return d

    def subscribe(self, campaign_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        act = self._active.get(campaign_id)
        if act is not None:
            act.subscribers.add(q)
        return q

    def unsubscribe(self, campaign_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        act = self._active.get(campaign_id)
        if act is not None:
            act.subscribers.discard(q)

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
        if act is not None:
            act.publish({"type": "goal_event", "event": ev.model_dump()})
        await self.run_orchestrator._notify_global(campaign_id, f"goal:{kind}")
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
        pool = resolve_brain_pool(
            self.config,
            brain_ids=campaign.brain_pool,
            env=env,
            env_profile=campaign.env_profile,
            model_override=campaign.model_override,
        )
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
            )
            if is_adaptive and dkey in existing_dedups:
                continue
            existing_dedups.add(dkey)

            intent_id = f"int_{uuid.uuid4().hex[:8]}"
            ref_to_id[spec.ref_id] = intent_id
            asset = all_assets.get(spec.assigned_asset_id) if spec.assigned_asset_id else None
            repo = all_repos.get(spec.target_repo_id) if spec.target_repo_id else None

            deps = [ref_to_id[d] for d in spec.depends_on_refs if d in ref_to_id]
            rec = GoalIntentRecord(
                id=intent_id,
                campaign_id=campaign.id,
                seq=next_seq,
                title=spec.title,
                objective=spec.objective,
                anchor=spec.anchor,
                dedup_key=dkey,
                depends_on=deps,
                assigned_asset_id=asset.id if asset else None,
                assigned_asset_name=asset.name if asset else (spec.cli_command or "Workspace Agent"),
                assigned_asset_kind=asset.kind if asset else ("cli-agent" if spec.cli_command else "coding-cli"),
                cli_command=spec.cli_command,
                companion_clis=list(spec.companion_clis),
                run_mode="direct" if spec.run_mode == "direct" else "agent",
                target_repo_id=repo.id if repo else None,
                target_repo_name=repo.name if repo else "Isolated Workspace",
                allow_edits=bool(spec.allow_edits and campaign.allow_edits),
                is_adaptive=is_adaptive,
                status=initial_status,  # type: ignore[arg-type]
                created_at=now,
            )
            await self.db.add_goal_intent(rec)
            created.append(rec)
            next_seq += 1
        return created

    async def create_campaign(self, req: GoalCreateRequest) -> GoalCampaignRecord:
        all_repos = {r.id: r for r in await self.db.list_repos()}
        valid_repo_ids = [rid for rid in req.target_repo_ids if rid in all_repos]

        campaign_id = f"goal_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        title = req.title.strip() or req.goal_prompt.strip().splitlines()[0][:72]
        rec = GoalCampaignRecord(
            id=campaign_id,
            title=title,
            goal_prompt=req.goal_prompt.strip(),
            status="planning",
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
            created_at=now,
            updated_at=now,
        )
        await self.db.create_goal(rec)
        pool, _ = await self._build_pool_for_campaign(rec)
        act = _ActiveCampaign(campaign_id=campaign_id, pool=pool)
        self._active[campaign_id] = act
        assets = await self.db.list_assets()
        await self._emit_event(
            campaign_id,
            "planner",
            "Goal created — Strategist Planner generating Execution Plan",
            f"Catalog: {len(all_repos)} repo(s), {len(assets)} agent/skill/CLI capability(ies) · Pool size: {len(pool.brains)}",
        )
        asyncio.create_task(self._run_planning_pass(campaign_id))
        return rec

    async def _run_planning_pass(self, campaign_id: str, revision_feedback: str | None = None) -> None:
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
        target_repos = (
            [r for r in all_repos_list if r.id in set(campaign.target_repo_ids)]
            if campaign.target_repo_ids
            else all_repos_list
        )
        assets = await self.db.list_assets()
        existing_intents = await self.db.list_goal_intents(campaign_id)
        existing_facts = await self.db.list_goal_facts(campaign_id)

        failover_notes: list[tuple[str, str, str]] = []

        def _on_failover(failed_id: str, next_id: str, msg: str) -> None:
            failover_notes.append((failed_id, next_id, msg))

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

            created = await self._persist_planned_intents(
                campaign, plan_res.intents, is_adaptive=False, initial_status="proposed"
            )
            await self.db.update_goal(
                campaign_id,
                title=plan_res.title or campaign.title,
                status="awaiting_approval",
                planner_summary=plan_res.summary,
                total_tokens=campaign.total_tokens + plan_res.tokens_used,
                error_message=None,
                updated_at=utc_now_iso(),
            )
            await self._emit_event(
                campaign_id,
                "approval",
                f"Execution Plan ready ({len(created)} step(s)) — awaiting your permission",
                f"Planned via {plan_res.brain_used}: {plan_res.summary}",
                {"brain_used": plan_res.brain_used, "step_count": len(created)},
            )
            act.publish({"type": "status", "status": "awaiting_approval"})
        except Exception as exc:
            await self.db.update_goal(
                campaign_id,
                status="failed",
                error_message=f"Planner failed: {exc}",
                updated_at=utc_now_iso(),
                finished_at=utc_now_iso(),
            )
            await self._emit_event(campaign_id, "error", "Planner failed", str(exc))
            act.publish({"type": "status", "status": "failed"})

    async def revise_plan(self, campaign_id: str, feedback: str) -> GoalCampaignRecord:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        if campaign.status not in ("awaiting_approval", "awaiting_replan", "paused", "failed"):
            raise ValueError(f"Cannot revise plan while campaign is in status '{campaign.status}'")
        await self.db.update_goal(campaign_id, status="planning", updated_at=utc_now_iso())
        await self._emit_event(campaign_id, "replan", "User requested plan revision", feedback)
        asyncio.create_task(self._run_planning_pass(campaign_id, revision_feedback=feedback))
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
        """Create 1 shared isolated Git worktree per Git repo referenced by approved intents."""
        wt_map = dict(campaign.campaign_worktrees)
        all_repos = {r.id: r for r in await self.db.list_repos()}
        intents = await self.db.list_goal_intents(campaign.id)
        needed_repo_ids: list[str] = list(campaign.target_repo_ids)
        for it in intents:
            if it.status in ("approved", "queued", "running") and it.target_repo_id and it.target_repo_id not in needed_repo_ids:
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
        act.publish({"type": "status", "status": "running"})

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

                intents = await self.db.list_goal_intents(campaign_id)
                by_id = {it.id: it for it in intents}
                completed_or_skipped = {
                    it.id for it in intents if it.status in ("completed", "skipped")
                }

                # 1. Dispatch ready approved intents up to max_parallel_workers
                slots = max(0, campaign.max_parallel_workers - len(act.worker_tasks))
                dispatched_any = False
                for it in intents:
                    if slots <= 0:
                        break
                    if it.status != "approved" or it.id in act.worker_tasks:
                        continue
                    # Check all dependencies satisfied
                    if any(dep_id not in completed_or_skipped for dep_id in it.depends_on if dep_id in by_id):
                        continue
                    await self.db.update_goal_intent(it.id, status="queued")
                    act.worker_tasks[it.id] = asyncio.create_task(
                        self._execute_intent_worker(campaign_id, it.id)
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
                        act.publish({"type": "status", "status": "awaiting_replan"})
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
                            act.publish({"type": "status", "status": "succeeded"})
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
        target_repos = (
            [r for r in all_repos_list if r.id in set(campaign.target_repo_ids)]
            if campaign.target_repo_ids
            else all_repos_list
        )
        assets = await self.db.list_assets()
        intents = await self.db.list_goal_intents(campaign_id)
        facts = await self.db.list_goal_facts(campaign_id)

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
            init_st = "approved" if campaign.auto_approve_adaptive else "proposed"
            created = await self._persist_planned_intents(
                campaign, res.new_intents, is_adaptive=True, initial_status=init_st
            )
            if created:
                if campaign.auto_approve_adaptive:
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
                await self._emit_event(
                    campaign_id,
                    "approval",
                    f"Planner proposed {len(created)} adaptive step(s) — awaiting your permission",
                    res.reasoning,
                )
                act.publish({"type": "status", "status": "awaiting_replan"})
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
                "Goal achieved — final synthesis report generated",
                res.reasoning,
                {"brain_used": res.brain_used},
            )
            act.publish({"type": "status", "status": "succeeded"})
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
            act.publish({"type": "status", "status": "failed"})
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

        # Ensure worktree exists if this intent targets a repo added during adaptive planning
        if intent.target_repo_id and intent.target_repo_id not in campaign.campaign_worktrees:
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
        use_isolation = "worktree" if use_target_repo_id else "direct"

        # Pick healthiest brain from ModelPool + prepare fallback chain for mid-loop 429 failover
        primary_brain = act.pool.next_healthy(prefer_kind="model-api")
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

        # Build concise contextual prompt including relevant verified facts on the same anchor/repo
        existing_facts = await self.db.list_goal_facts(campaign.id)
        fact_lines = [
            f"- [{f.kind}] ({f.anchor}) {f.title}: {f.detail[:220]}"
            for f in existing_facts[-12:]
        ]
        context_block = (
            "Verified Knowledge Graph Facts from prior steps:\n" + "\n".join(fact_lines) + "\n\n"
            if fact_lines
            else ""
        )
        worker_prompt = (
            f"{context_block}Assigned Objective (Step #{intent.seq} — {intent.title}):\n{intent.objective}\n\n"
            f"Exploration Anchor: {intent.anchor}"
        )

        # Determine RunRequest adapter/mode cleanly
        if intent.run_mode == "direct" and intent.assigned_asset_id and intent.assigned_asset_kind == "cli-engine":
            run_req = RunRequest(
                asset_id=intent.assigned_asset_id,
                adapter="cli-engine",
                run_mode="direct",
                target_repo_id=use_target_repo_id,
                target_path=use_target_path,
                isolation_mode=use_isolation,
                exec_mode="stream",
                env_profile=campaign.env_profile,
                security_profile=campaign.security_profile,
                network_allowlist=list(campaign.network_allowlist),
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
                allow_edits=intent.allow_edits,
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
                network_allowlist=list(campaign.network_allowlist),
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
            while not act.cancelled:
                cur = await self.db.get_run(run_rec.id)
                if cur is None:
                    break
                final_run = cur
                if cur.status in ("succeeded", "failed", "cancelled", "timed_out"):
                    break
                if cur.status == "awaiting_input":
                    # Auto-complete worker turn so campaign stays autonomous
                    final_run = await self.run_orchestrator.finish_session(run_rec.id)
                    break
                await asyncio.sleep(0.2)

            act.active_run_ids.discard(run_rec.id)

            # Mirror Worker trace log into RO sibling traces dir for cross-worker search
            lp = Path(final_run.log_path)
            if lp.is_file():
                trace_dest = traces_dir / f"step_{intent.seq:02d}_{intent.id}_{run_rec.id}.log"
                try:
                    shutil.copy2(lp, trace_dest)
                except OSError:
                    pass

            # Distill noisy terminal output into structured Knowledge Graph facts
            artifacts = self.run_orchestrator.list_artifacts(final_run)
            diff_files: list[str] = []
            if shared_wt_path and shared_wt_path.is_dir():
                try:
                    dinfo = get_worktree_diff(run_rec.id, shared_wt_path, shared_wt_branch)
                    diff_files = list(dinfo.files)
                except Exception:
                    pass

            facts, summary_line = distill_worker_run_to_facts(
                campaign_id=campaign.id,
                intent=intent,
                run=final_run,
                artifacts=artifacts,
                diff_files=diff_files,
                now_iso=utc_now_iso(),
            )
            for fact in facts:
                await self.db.add_goal_fact(fact)

            intent_status = "completed" if final_run.status == "succeeded" else "failed"
            await self.db.update_goal_intent(
                intent.id,
                status=intent_status,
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
                "fact",
                f"Step #{intent.seq} {intent_status} — {len(facts)} fact(s) committed to Knowledge Graph",
                summary_line,
                {"intent_id": intent.id, "run_id": final_run.id, "facts_added": len(facts)},
            )
        except Exception as exc:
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
            act.needs_wakeup_eval = True
            act.wake_ev.set()

    async def get_detail(self, campaign_id: str) -> GoalDetailResponse:
        campaign = await self.db.get_goal(campaign_id)
        if campaign is None:
            raise FileNotFoundError(f"Goal campaign not found: {campaign_id}")
        intents = await self.db.list_goal_intents(campaign_id)
        facts = await self.db.list_goal_facts(campaign_id)
        events = await self.db.list_goal_events(campaign_id)

        act = self._active.get(campaign_id)
        if act is not None:
            pool_status = act.pool.status_snapshot()
        else:
            pool, _ = await self._build_pool_for_campaign(campaign)
            pool_status = pool.status_snapshot()

        diffs: list[dict[str, Any]] = []
        for rid, wt in campaign.campaign_worktrees.items():
            wt_p = Path(wt["worktree_path"])
            if wt_p.is_dir():
                try:
                    dinfo = get_worktree_diff(campaign_id, wt_p, wt.get("worktree_branch"))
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

        return GoalDetailResponse(
            campaign=campaign,
            intents=intents,
            facts=facts,
            events=events,
            brain_pool_status=pool_status,
            worktree_diffs=diffs,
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
