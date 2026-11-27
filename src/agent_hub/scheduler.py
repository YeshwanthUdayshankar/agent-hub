from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from agent_hub.db import HubDatabase
from agent_hub.models import RunRecord, RunRequest, ScheduleCreateRequest, ScheduleRecord
from agent_hub.runner.orchestrator import RunOrchestrator

logger = logging.getLogger(__name__)

CRON_ALIASES: dict[str, str] = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
}


def _parse_cron_field(field: str, min_val: int, max_val: int, *, is_dow: bool = False) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Empty cron field segment in '{field}'")
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            try:
                step = int(step_str)
            except ValueError as exc:
                raise ValueError(f"Invalid cron step '{step_str}'") from exc
            if step <= 0:
                raise ValueError("Cron step must be > 0")
        else:
            base = part

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            s_str, e_str = base.split("-", 1)
            try:
                start, end = int(s_str), int(e_str)
            except ValueError as exc:
                raise ValueError(f"Invalid cron range '{base}'") from exc
        else:
            try:
                val = int(base)
            except ValueError as exc:
                raise ValueError(f"Invalid cron value '{base}'") from exc
            if is_dow and val == 7:
                val = 0
            start, end = val, val

        if is_dow and end == 7:
            # Handle ranges like 5-7 (Fri-Sun)
            for v in range(start, 7, step):
                if v < min_val or v > max_val:
                    raise ValueError(f"Cron value {v} out of range [{min_val}, {max_val}]")
                values.add(v)
            if (7 - start) % step == 0:
                values.add(0)
            continue

        if start < min_val or end > max_val or start > end:
            raise ValueError(f"Cron range {start}-{end} out of bounds [{min_val}, {max_val}]")
        for v in range(start, end + 1, step):
            values.add(v)

    if not values:
        raise ValueError(f"Cron field '{field}' matched no values")
    return values


class CronSchedule:
    """Standard 5-field cron evaluator (minute hour day-of-month month day-of-week)."""

    def __init__(self, expr: str) -> None:
        raw = expr.strip()
        resolved = CRON_ALIASES.get(raw.lower(), raw)
        parts = resolved.split()
        if len(parts) != 5:
            raise ValueError(
                f"Cron expression must have 5 fields (min hour dom month dow) or an alias (@hourly/@daily/@weekly), got: '{expr}'"
            )
        self.raw = raw
        self.minutes = _parse_cron_field(parts[0], 0, 59)
        self.hours = _parse_cron_field(parts[1], 0, 23)
        self.doms = _parse_cron_field(parts[2], 1, 31)
        self.months = _parse_cron_field(parts[3], 1, 12)
        self.dows = _parse_cron_field(parts[4], 0, 6, is_dow=True)
        self.dom_wildcard = parts[2] == "*"
        self.dow_wildcard = parts[4] == "*"

    def matches(self, dt: datetime) -> bool:
        if dt.month not in self.months:
            return False
        if dt.hour not in self.hours or dt.minute not in self.minutes:
            return False
        # Convert Python weekday (Mon=0..Sun=6) to cron weekday (Sun=0, Mon=1..Sat=6)
        cron_dow = (dt.weekday() + 1) % 7
        dom_match = dt.day in self.doms
        dow_match = cron_dow in self.dows
        if self.dom_wildcard and self.dow_wildcard:
            return True
        if self.dom_wildcard:
            return dow_match
        if self.dow_wildcard:
            return dom_match
        return dom_match or dow_match

    def next_after(self, after: datetime) -> datetime:
        """Compute next matching local/aware datetime strictly after `after` (within 2 years)."""
        candidate = (after.replace(second=0, microsecond=0)) + timedelta(minutes=1)
        limit = candidate + timedelta(days=366 * 2)
        while candidate < limit:
            if candidate.month not in self.months:
                # Jump to first day of next month
                year = candidate.year + (1 if candidate.month == 12 else 0)
                month = 1 if candidate.month == 12 else candidate.month + 1
                candidate = candidate.replace(year=year, month=month, day=1, hour=0, minute=0)
                continue
            cron_dow = (candidate.weekday() + 1) % 7
            dom_ok = candidate.day in self.doms
            dow_ok = cron_dow in self.dows
            day_ok = (
                True
                if (self.dom_wildcard and self.dow_wildcard)
                else dow_ok
                if self.dom_wildcard
                else dom_ok
                if self.dow_wildcard
                else (dom_ok or dow_ok)
            )
            if not day_ok:
                candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
                continue
            if candidate.hour not in self.hours:
                candidate = (candidate + timedelta(hours=1)).replace(minute=0)
                continue
            if candidate.minute in self.minutes:
                return candidate
            candidate += timedelta(minutes=1)
        raise ValueError(f"No matching run time found within 2 years for cron '{self.raw}'")


def local_now() -> datetime:
    return datetime.now().astimezone()


def compute_next_run_iso(cron_expr: str, after: datetime | None = None) -> str:
    cron = CronSchedule(cron_expr)
    ref = after or local_now()
    return cron.next_after(ref).isoformat()


def validate_cron(cron_expr: str) -> str:
    """Validate cron expression and return the next run ISO timestamp."""
    return compute_next_run_iso(cron_expr)


class ScheduleRunner:
    def __init__(
        self,
        db: HubDatabase,
        orchestrator: RunOrchestrator,
        *,
        poll_interval_seconds: float = 5.0,
    ) -> None:
        self.db = db
        self.orchestrator = orchestrator
        self.poll_interval_seconds = poll_interval_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="agent-hub-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def create(self, req: ScheduleCreateRequest) -> ScheduleRecord:
        next_iso = compute_next_run_iso(req.cron_expr)
        now_iso = local_now().isoformat()
        tpl = await self.db.get_template(req.template_id) if req.template_id else None
        rec = ScheduleRecord(
            id=f"sch_{uuid.uuid4().hex[:10]}",
            name=req.name.strip(),
            cron_expr=req.cron_expr.strip(),
            enabled=req.enabled,
            template_id=tpl.id if tpl else req.template_id,
            asset_id=req.asset_id if req.asset_id is not None else (tpl.asset_id if tpl else None),
            adapter=req.adapter if req.asset_id is not None or not tpl else tpl.adapter,
            runner_cli=req.runner_cli if req.runner_cli is not None else (tpl.runner_cli if tpl else None),
            target_repo_id=req.target_repo_id if req.target_repo_id is not None else (tpl.target_repo_id if tpl else None),
            target_path=req.target_path if req.target_path is not None else (tpl.target_path if tpl else None),
            prompt=req.prompt if req.prompt else (tpl.prompt if tpl else ""),
            inputs=req.inputs if req.inputs else (dict(tpl.inputs) if tpl else {}),
            ephemeral_asset_ids=req.ephemeral_asset_ids if req.ephemeral_asset_ids else (list(tpl.ephemeral_asset_ids) if tpl else []),
            isolation_mode=req.isolation_mode if req.isolation_mode is not None else (tpl.isolation_mode if tpl else None),
            env_profile=req.env_profile if req.env_profile is not None else (tpl.env_profile if tpl else None),
            load_target_dotenv=req.load_target_dotenv or (tpl.load_target_dotenv if tpl else False),
            auto_approve=req.auto_approve or (tpl.auto_approve if tpl else False),
            next_run_at=next_iso if req.enabled else None,
            created_at=now_iso,
            updated_at=now_iso,
        )
        await self.db.create_schedule(rec)
        return rec

    async def trigger_schedule(self, schedule: ScheduleRecord) -> RunRecord:
        # If linked to a template, pull latest template definition while respecting schedule-level target overrides
        tpl = await self.db.get_template(schedule.template_id) if schedule.template_id else None
        if tpl is not None:
            merged_inputs = {**tpl.inputs, **schedule.inputs} if schedule.inputs else dict(tpl.inputs)
            run_req = RunRequest(
                asset_id=tpl.asset_id,
                adapter=tpl.adapter,
                runner_cli=tpl.runner_cli,
                target_repo_id=schedule.target_repo_id or tpl.target_repo_id,
                target_path=schedule.target_path or tpl.target_path,
                prompt=schedule.prompt or tpl.prompt,
                inputs=merged_inputs,
                ephemeral_asset_ids=list(tpl.ephemeral_asset_ids),
                isolation_mode=schedule.isolation_mode or tpl.isolation_mode,
                exec_mode="stream",
                env_profile=schedule.env_profile or tpl.env_profile,
                load_target_dotenv=schedule.load_target_dotenv or tpl.load_target_dotenv,
                auto_approve=schedule.auto_approve or tpl.auto_approve,
            )
        else:
            run_req = RunRequest(
                asset_id=schedule.asset_id,
                adapter=schedule.adapter,
                runner_cli=schedule.runner_cli,
                target_repo_id=schedule.target_repo_id,
                target_path=schedule.target_path,
                prompt=schedule.prompt,
                inputs=schedule.inputs,
                ephemeral_asset_ids=schedule.ephemeral_asset_ids,
                isolation_mode=schedule.isolation_mode,
                exec_mode="stream",
                env_profile=schedule.env_profile,
                load_target_dotenv=schedule.load_target_dotenv,
                auto_approve=schedule.auto_approve,
            )
        run = await self.orchestrator.start_run(run_req)
        now = local_now()
        next_iso = compute_next_run_iso(schedule.cron_expr, after=now) if schedule.enabled else None
        await self.db.update_schedule(
            schedule.id,
            last_run_id=run.id,
            last_run_at=now.isoformat(),
            next_run_at=next_iso,
            run_count=schedule.run_count + 1,
            updated_at=now.isoformat(),
        )
        return run

    async def trigger_now(self, schedule_id: str) -> RunRecord:
        sched = await self.db.get_schedule(schedule_id)
        if sched is None:
            raise FileNotFoundError(f"Schedule not found: {schedule_id}")
        return await self.trigger_schedule(sched)

    async def tick_once(self, now: datetime | None = None) -> list[RunRecord]:
        """Evaluate all enabled schedules and trigger any that are due."""
        current = now or local_now()
        launched: list[RunRecord] = []
        schedules = await self.db.list_schedules()
        for sched in schedules:
            if not sched.enabled:
                continue
            if not sched.next_run_at:
                next_iso = compute_next_run_iso(sched.cron_expr, after=current)
                await self.db.update_schedule(sched.id, next_run_at=next_iso)
                continue
            try:
                due_at = datetime.fromisoformat(sched.next_run_at)
            except ValueError:
                next_iso = compute_next_run_iso(sched.cron_expr, after=current)
                await self.db.update_schedule(sched.id, next_run_at=next_iso)
                continue

            if current >= due_at:
                try:
                    logger.info("Triggering scheduled action '%s' (%s)", sched.name, sched.id)
                    run = await self.trigger_schedule(sched)
                    launched.append(run)
                except Exception as exc:
                    logger.error("Scheduled action '%s' failed to launch: %s", sched.name, exc)
                    # Advance next_run_at so a broken schedule does not tight-loop
                    next_iso = compute_next_run_iso(sched.cron_expr, after=current)
                    await self.db.update_schedule(
                        sched.id, next_run_at=next_iso, updated_at=current.isoformat()
                    )
        return launched

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.tick_once()
            except Exception as exc:
                logger.error("Scheduler loop error: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_interval_seconds)
            except TimeoutError:
                continue
