from __future__ import annotations

import asyncio
import fcntl
import json
import os
import pty
import shlex
import signal
import struct
import termios
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.models import ArtifactItem, AssetInfo, RunEvent, RunRecord, RunRequest
from agent_hub.runner.adapters import (
    ExecutionPlan,
    build_cli_engine_plan,
    build_coding_cli_followup_plan,
    build_coding_cli_plan,
)
from agent_hub.runner.env_redactor import (
    SecretRedactor,
    build_langfuse_session_url,
    build_run_env,
)
from agent_hub.runner.stream_formatter import StreamOutputFormatter
from agent_hub.runner.worktree import (
    apply_worktree_changes,
    create_worktree,
    discard_worktree,
    get_worktree_diff,
    has_commits,
    is_git_dirty,
    is_git_repo,
    stage_ephemeral_assets,
)
from agent_hub.scanner import utc_now_iso


def _describe_exit_code(code: int | None) -> str | None:
    if code is None or code == 0:
        return None
    if code < 0:
        sig_num = -code
        try:
            sig_name = signal.Signals(sig_num).name
        except ValueError:
            sig_name = f"SIG{sig_num}"
        return f"Terminated by signal {sig_name} ({sig_num})"
    hints = {
        2: "CLI argument / usage error or syntax error (exit 2)",
        124: "Run exceeded its configured timeout (exit 124)",
        126: "Command found but not executable / permission denied (exit 126)",
        127: "Command or executable not found on PATH (exit 127)",
        130: "Interrupted by SIGINT (exit 130)",
        137: "Killed by SIGKILL — possibly out-of-memory (OOM) or forced stop (exit 137)",
        143: "Terminated by SIGTERM — cancelled or server restarted (exit 143)",
    }
    if code in hints:
        return hints[code]
    if 128 < code < 192:
        sig_num = code - 128
        try:
            sig_name = signal.Signals(sig_num).name
            return f"Exited due to signal {sig_name} (exit {code})"
        except ValueError:
            pass
    return f"Process exited with non-zero status {code}"


def _format_command_preview(argv: list[str]) -> str:
    preview: list[str] = []
    for tok in argv:
        if len(tok) > 240:
            preview.append(tok[:237] + "...")
        else:
            preview.append(tok)
    return shlex.join(preview)


def _redact_obj(value: Any, redactor: SecretRedactor | None) -> Any:
    if redactor is None:
        return value
    if isinstance(value, str):
        return redactor.redact(value)
    if isinstance(value, list):
        return [_redact_obj(v, redactor) for v in value]
    if isinstance(value, dict):
        return {k: _redact_obj(v, redactor) for k, v in value.items()}
    return value


def _events_file_for(log_path: str | Path) -> Path:
    return Path(log_path).parent / "events.jsonl"


@dataclass
class ActiveRun:
    run_id: str
    exec_mode: str
    events_path: Path
    turn: int = 1
    next_seq: int = 1
    pid: int | None = None
    master_fd: int | None = None
    subscribers: set[asyncio.Queue[dict[str, Any] | None]] = field(default_factory=set)
    task: asyncio.Task[None] | None = None
    cancelled: bool = False
    cancel_reason: str | None = None
    log_chars_written: int = 0
    process_output_chars: int = 0

    def publish(self, event: dict[str, Any] | None) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def emit_output(self, log_fh: Any, text: str, *, from_process: bool = False) -> None:
        if not text:
            return
        log_fh.write(text)
        log_fh.flush()
        self.log_chars_written += len(text)
        if from_process:
            self.process_output_chars += len(text)
        self.publish(
            {
                "type": "output",
                "data": text,
                "end_offset": self.log_chars_written,
            }
        )

    def emit_event(
        self,
        events_fh: Any,
        kind: str,
        text: str,
        *,
        data: dict[str, Any] | None = None,
        redactor: SecretRedactor | None = None,
    ) -> dict[str, Any]:
        ev = {
            "seq": self.next_seq,
            "ts": utc_now_iso(),
            "turn": self.turn,
            "kind": kind,
            "text": redactor.redact(text) if redactor else text,
            "data": _redact_obj(data or {}, redactor),
        }
        self.next_seq += 1
        events_fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        events_fh.flush()
        self.publish({"type": "event", "event": ev})
        return ev


class RunOrchestrator:
    def __init__(
        self,
        config: HubConfig,
        db: HubDatabase,
        *,
        on_run_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self._on_run_event = on_run_event
        self._active: dict[str, ActiveRun] = {}
        self._semaphore = asyncio.Semaphore(config.max_concurrent_runs)

    @property
    def active_count(self) -> int:
        return len(self._active)

    def get_active(self, run_id: str) -> ActiveRun | None:
        return self._active.get(run_id)

    async def _notify_global(self, run_id: str, status: str) -> None:
        if self._on_run_event is None:
            return
        try:
            await self._on_run_event({"type": "run_updated", "run_id": run_id, "status": status})
        except Exception:
            pass

    async def reconcile_orphaned_runs(self) -> int:
        """Mark runs left in running/queued state after an unexpected server restart as cancelled."""
        runs = await self.db.list_runs(limit=200)
        reconciled = 0
        now_iso = utc_now_iso()
        for run in runs:
            if run.status in ("running", "queued") and run.id not in self._active:
                msg = (
                    "\n[agent-hub error] Run interrupted: Agent Hub server stopped or restarted "
                    "before this turn completed.\n"
                )
                lp = Path(run.log_path)
                try:
                    lp.parent.mkdir(parents=True, exist_ok=True)
                    with lp.open("a", encoding="utf-8") as fh:
                        fh.write(msg)
                except OSError:
                    pass
                self._append_static_event(
                    lp,
                    turn=run.turn_count,
                    kind="error",
                    text="Run interrupted because Agent Hub server stopped or restarted before completion.",
                )
                await self.db.update_run(
                    run.id,
                    status="cancelled",
                    finished_at=now_iso,
                )
                reconciled += 1
        return reconciled

    def _append_static_event(
        self,
        log_path: str | Path,
        *,
        turn: int,
        kind: str,
        text: str,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ep = _events_file_for(log_path)
        seq = 1
        if ep.is_file():
            try:
                existing_lines = [ln for ln in ep.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
                seq = len(existing_lines) + 1
            except OSError:
                pass
        ev = {
            "seq": seq,
            "ts": utc_now_iso(),
            "turn": turn,
            "kind": kind,
            "text": text,
            "data": data or {},
        }
        try:
            ep.parent.mkdir(parents=True, exist_ok=True)
            with ep.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return ev

    def read_events(self, run: RunRecord) -> list[RunEvent]:
        ep = _events_file_for(run.log_path)
        if not ep.is_file():
            return []
        events: list[RunEvent] = []
        for raw_line in ep.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                events.append(RunEvent.model_validate_json(line))
            except Exception:
                continue
        return events

    def _build_transcript_context(self, run: RunRecord) -> str:
        events = self.read_events(run)
        if not events:
            return ""
        snippets: list[str] = []
        for ev in events:
            if ev.kind == "user":
                snippets.append(f"[User Turn #{ev.turn}]: {ev.text}")
            elif ev.kind == "assistant":
                snippets.append(f"[Assistant Turn #{ev.turn}]: {ev.text[:1500]}")
            elif ev.kind == "error":
                snippets.append(f"[Error Turn #{ev.turn}]: {ev.text[:600]}")
        joined = "\n\n".join(snippets[-12:])
        return joined[-8000:]

    async def start_run(self, req: RunRequest) -> RunRecord:
        run_id = f"run_{uuid.uuid4().hex[:10]}"
        asset: AssetInfo | None = None
        if req.asset_id:
            asset = await self.db.get_asset(req.asset_id)
            if asset is None:
                raise FileNotFoundError(f"Asset not found: {req.asset_id}")

        # Resolve target repo path
        target_repo_id = req.target_repo_id
        if target_repo_id:
            repo = await self.db.get_repo(target_repo_id)
            if repo is None:
                raise FileNotFoundError(f"Target repository not found: {target_repo_id}")
            target_path = Path(repo.path).resolve()
        elif req.target_path:
            target_path = Path(req.target_path).expanduser().resolve()
            if not target_path.is_dir():
                raise FileNotFoundError(f"Target path is not a directory: {target_path}")
        elif asset and asset.repo_id:
            repo = await self.db.get_repo(asset.repo_id)
            if repo is None:
                raise FileNotFoundError("Could not resolve default repository for asset")
            target_repo_id = repo.id
            target_path = Path(repo.path).resolve()
        else:
            raise ValueError("A target repository or target_path must be specified")

        # Resolve ephemeral assets
        ephemeral_assets: list[AssetInfo] = []
        for aid in req.ephemeral_asset_ids:
            ep = await self.db.get_asset(aid)
            if ep is not None:
                ephemeral_assets.append(ep)

        run_dir = (self.config.runs_dir / run_id).resolve()
        artifact_dir = run_dir / "artifacts"
        run_dir.mkdir(parents=True, exist_ok=True)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        log_path = run_dir / "output.log"
        log_path.touch()
        events_path = _events_file_for(log_path)
        events_path.touch()

        # Determine adapter
        adapter_kind = "cli-engine" if (asset and asset.kind == "cli-engine") else req.adapter

        # Decide isolation & build plan
        prelim_isolation = req.isolation_mode
        if prelim_isolation is None:
            if adapter_kind == "cli-engine" and asset is not None:
                prelim_isolation = asset.metadata.get("execution", {}).get(
                    "default_isolation", "direct"
                )
            else:
                prelim_isolation = "worktree"

        worktree_path: Path | None = None
        worktree_branch: str | None = None
        effective_target = target_path
        startup_notes: list[str] = []

        if prelim_isolation == "worktree":
            if is_git_repo(target_path) and has_commits(target_path):
                if is_git_dirty(target_path):
                    startup_notes.append(
                        "Target repo has uncommitted changes; isolated worktree branched cleanly from HEAD."
                    )
                worktree_path, worktree_branch = create_worktree(
                    target_path, self.config.worktrees_dir, run_id
                )
                effective_target = worktree_path
                to_stage: list[AssetInfo] = list(ephemeral_assets)
                if asset and asset.kind in ("skill", "subagent") and asset.id not in {a.id for a in to_stage}:
                    to_stage.insert(0, asset)
                if to_stage:
                    stage_ephemeral_assets(worktree_path, to_stage)
            else:
                prelim_isolation = "direct"
                startup_notes.append(
                    f"Target '{target_path}' is not a Git repository with commits; running in direct mode."
                )

        if adapter_kind == "cli-engine":
            if asset is None:
                raise ValueError("cli-engine adapter requires an asset_id")
            plan = build_cli_engine_plan(
                asset,
                req,
                target_path=effective_target,
                run_id=run_id,
                artifact_dir=artifact_dir,
            )
            plan.isolation_mode = prelim_isolation
        else:
            plan = build_coding_cli_plan(
                self.config,
                asset,
                ephemeral_assets,
                req,
                work_dir=effective_target,
                artifact_dir=artifact_dir,
            )
            plan.isolation_mode = prelim_isolation

        env, redactor = build_run_env(
            self.config,
            run_id=run_id,
            engine_cwd=plan.engine_cwd,
            target_path=target_path,
            artifact_dir=artifact_dir,
            load_engine_dotenv=plan.load_engine_dotenv,
            load_target_dotenv=plan.load_target_dotenv,
            env_profile=req.env_profile,
        )

        langfuse_url = build_langfuse_session_url(self.config.langfuse_base_url, run_id)
        record = RunRecord(
            id=run_id,
            asset_id=asset.id if asset else None,
            asset_name=plan.asset_name,
            adapter=plan.adapter,
            runner_cli=plan.runner_cli,
            target_repo_id=target_repo_id,
            target_path=str(target_path),
            isolation_mode=plan.isolation_mode,
            worktree_path=str(worktree_path) if worktree_path else None,
            worktree_branch=worktree_branch,
            exec_mode=plan.exec_mode,
            status="queued",
            command_argv=plan.command_argv,
            inputs=plan.resolved_inputs,
            env_profile=req.env_profile,
            log_path=str(log_path),
            artifact_dir=str(artifact_dir),
            langfuse_url=langfuse_url,
            turn_count=1,
            started_at=utc_now_iso(),
        )
        await self.db.create_run(record)
        await self._notify_global(run_id, "queued")

        active = ActiveRun(run_id=run_id, exec_mode=plan.exec_mode, events_path=events_path, turn=1)
        self._active[run_id] = active
        active.task = asyncio.create_task(
            self._execute_turn(
                active,
                record,
                plan.command_argv,
                plan.cwd,
                env,
                redactor,
                log_path,
                timeout_seconds=plan.timeout_seconds,
                stream_format=plan.stream_format,
                keep_session_open=plan.keep_session_open,
                banner_text=self._build_startup_banner(record, plan, redactor, startup_notes),
                user_turn_text=plan.initial_prompt_display if plan.adapter == "coding-cli" else None,
            )
        )
        return record

    async def send_input(
        self,
        run_id: str,
        message: str,
        *,
        auto_approve: bool | None = None,
    ) -> RunRecord:
        """Send interactive user input to an active PTY run OR launch a context-preserving follow-up turn."""
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")

        clean_msg = message.strip()
        if not clean_msg:
            raise ValueError("Input message cannot be empty")

        active = self._active.get(run_id)
        if active is not None:
            if active.exec_mode == "pty" and active.master_fd is not None:
                ok = self.write_pty_input(run_id, clean_msg + "\n")
                if not ok:
                    raise ValueError("Unable to write to PTY stdin")
                self._append_static_event(run.log_path, turn=active.turn, kind="user", text=clean_msg)
                return run
            raise ValueError("Run is currently executing a turn; wait for it to pause/finish or cancel it first.")

        if run.adapter != "coding-cli":
            raise ValueError("Follow-up multi-turn input is supported for coding-agent runs and active PTY sessions.")
        if not run.runner_cli:
            raise ValueError("Run has no coding CLI runner associated.")

        target_path = Path(run.target_path).resolve()
        effective_work_dir = target_path
        resume_notes: list[str] = []
        if run.worktree_path:
            wt = Path(run.worktree_path)
            if wt.is_dir():
                effective_work_dir = wt
            else:
                resume_notes.append(
                    f"Previous worktree ({wt}) is no longer present; continuing directly in {target_path}."
                )

        # Collect external asset + artifact dirs so follow-up turns keep read/write access
        extra_dirs: list[Path] = []
        if run.asset_id:
            asset = await self.db.get_asset(run.asset_id)
            if asset is not None:
                extra_dirs.append(Path(asset.path))
        artifact_dir = Path(run.artifact_dir)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        extra_dirs.append(artifact_dir)

        effective_auto_approve = (
            auto_approve if auto_approve is not None else bool(run.inputs.get("auto_approve", False))
        )
        model = str(run.inputs.get("model")) if run.inputs.get("model") else None
        transcript_ctx = "" if run.session_id else self._build_transcript_context(run)

        argv, stream_format, used_native_resume = build_coding_cli_followup_plan(
            self.config,
            runner_cli=run.runner_cli,
            message=clean_msg,
            work_dir=effective_work_dir,
            session_id=run.session_id,
            auto_approve=effective_auto_approve,
            model=model,
            extra_dirs=extra_dirs,
            transcript_context=transcript_ctx,
        )

        env, redactor = build_run_env(
            self.config,
            run_id=run.id,
            target_path=target_path,
            artifact_dir=artifact_dir,
            load_target_dotenv=False,
            env_profile=run.env_profile,
        )

        next_turn = run.turn_count + 1
        log_path = Path(run.log_path)
        events_path = _events_file_for(log_path)
        existing_log_len = len(log_path.read_text(encoding="utf-8", errors="replace")) if log_path.is_file() else 0
        existing_events = self.read_events(run)
        next_seq = (existing_events[-1].seq + 1) if existing_events else 1

        await self.db.update_run(
            run_id,
            status="running",
            turn_count=next_turn,
            clear_finished_at=True,
            clear_awaiting_input_prompt=True,
            command_argv=argv,
        )
        updated = await self.db.get_run(run_id)
        assert updated is not None
        await self._notify_global(run_id, "running")

        mode_desc = (
            f"native session resume ({run.session_id})"
            if used_native_resume
            else "transcript context carry (no native session_id)"
        )
        banner_lines = [
            "",
            "=" * 72,
            f"[agent-hub] Turn #{next_turn} started at {utc_now_iso()} | Context: {mode_desc}",
            f"[agent-hub] Working dir: {effective_work_dir}",
            f"[agent-hub] Command: {_format_command_preview(argv)}",
            *(f"[agent-hub] Note: {n}" for n in resume_notes),
            f"[user Turn #{next_turn}] {clean_msg}",
            "-" * 72,
        ]
        banner_text = redactor.redact("\n".join(banner_lines) + "\n")

        keep_open = bool(run.inputs.get("keep_session_open", True))
        active = ActiveRun(
            run_id=run_id,
            exec_mode="stream",
            events_path=events_path,
            turn=next_turn,
            next_seq=next_seq,
            log_chars_written=existing_log_len,
        )
        self._active[run_id] = active
        active.task = asyncio.create_task(
            self._execute_turn(
                active,
                updated,
                argv,
                effective_work_dir,
                env,
                redactor,
                log_path,
                timeout_seconds=1800,
                stream_format=stream_format,
                keep_session_open=keep_open,
                banner_text=banner_text,
                user_turn_text=clean_msg,
            )
        )
        return updated

    async def finish_session(self, run_id: str) -> RunRecord:
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")
        if run.id in self._active:
            raise ValueError("Cannot mark an actively executing turn complete; cancel or wait for it first.")
        if run.status != "awaiting_input":
            return run
        now_iso = utc_now_iso()
        lp = Path(run.log_path)
        try:
            with lp.open("a", encoding="utf-8") as fh:
                fh.write("\n[agent-hub] Session marked complete by user.\n")
        except OSError:
            pass
        self._append_static_event(
            lp, turn=run.turn_count, kind="lifecycle", text="Session marked complete by user."
        )
        await self.db.update_run(
            run_id,
            status="succeeded",
            clear_awaiting_input_prompt=True,
            finished_at=now_iso,
        )
        await self._notify_global(run_id, "succeeded")
        updated = await self.db.get_run(run_id)
        assert updated is not None
        return updated

    def _build_startup_banner(
        self,
        record: RunRecord,
        plan: ExecutionPlan,
        redactor: SecretRedactor,
        notes: list[str] | None = None,
    ) -> str:
        nl = "\r\n" if plan.exec_mode == "pty" else "\n"
        lines = [
            f"[agent-hub] Run {record.id} starting at {record.started_at}",
            (
                f"[agent-hub] Asset: {record.asset_name} | Adapter: {record.adapter}"
                f" | Runner: {record.runner_cli or 'n/a'} | Mode: {record.exec_mode}"
                f" ({plan.stream_format}) | Isolation: {record.isolation_mode}"
            ),
            f"[agent-hub] Working dir: {plan.cwd}",
            f"[agent-hub] Target path: {record.target_path}",
        ]
        if record.worktree_path:
            lines.append(
                f"[agent-hub] Worktree: {record.worktree_path} (branch: {record.worktree_branch or 'n/a'})"
            )
        lines.append(
            f"[agent-hub] Env profile: {record.env_profile or 'default'}"
            f" | Timeout: {plan.timeout_seconds}s | Artifacts: {record.artifact_dir}"
        )
        if record.inputs:
            compact_inputs = ", ".join(
                f"{k}={str(v)[:120] + ('...' if len(str(v)) > 120 else '')}"
                for k, v in record.inputs.items()
                if v not in ("", None, False)
            )
            if compact_inputs:
                lines.append(f"[agent-hub] Inputs: {compact_inputs}")
        for note in notes or []:
            lines.append(f"[agent-hub] Note: {note}")
        lines.append(f"[agent-hub] Command: {_format_command_preview(plan.command_argv)}")
        lines.append("-" * 72)
        return redactor.redact(nl.join(lines) + nl)

    async def _execute_turn(
        self,
        active: ActiveRun,
        record: RunRecord,
        argv: list[str],
        cwd: Path,
        env: dict[str, str],
        redactor: SecretRedactor,
        log_path: Path,
        *,
        timeout_seconds: int,
        stream_format: str,
        keep_session_open: bool,
        banner_text: str,
        user_turn_text: str | None = None,
    ) -> None:
        exit_code: int | None = None
        final_status = "failed"
        awaiting_prompt: str | None = None
        started_mono = time.monotonic()
        nl = "\r\n" if active.exec_mode == "pty" else "\n"
        formatter = StreamOutputFormatter() if (active.exec_mode == "stream" and stream_format == "stream-json") else None
        if formatter is not None and record.session_id:
            formatter.session_id = record.session_id

        try:
            async with self._semaphore:
                await self.db.update_run(active.run_id, status="running")
                active.publish({"type": "status", "status": "running", "turn": active.turn})
                await self._notify_global(active.run_id, "running")

                with log_path.open("a", encoding="utf-8") as log_fh, active.events_path.open(
                    "a", encoding="utf-8"
                ) as ev_fh:
                    active.emit_output(log_fh, banner_text)
                    active.emit_event(
                        ev_fh,
                        "lifecycle",
                        f"Turn #{active.turn} starting ({record.adapter}/{record.runner_cli or 'cli'})",
                        data={
                            "cwd": str(cwd),
                            "isolation_mode": record.isolation_mode,
                            "exec_mode": record.exec_mode,
                        },
                        redactor=redactor,
                    )
                    if user_turn_text:
                        active.emit_event(ev_fh, "user", user_turn_text, redactor=redactor)

                if active.exec_mode == "pty":
                    exit_code = await self._run_pty(
                        active, argv, cwd, env, redactor, log_path, timeout_seconds
                    )
                else:
                    exit_code = await self._run_stream(
                        active,
                        argv,
                        cwd,
                        env,
                        redactor,
                        log_path,
                        timeout_seconds,
                        formatter=formatter,
                    )

                if active.cancelled:
                    final_status = "cancelled"
                elif exit_code == 0:
                    if (
                        record.adapter == "coding-cli"
                        and active.exec_mode == "stream"
                        and (keep_session_open or (formatter is not None and formatter.asked_question))
                    ):
                        final_status = "awaiting_input"
                        last_txt = (formatter.last_assistant_text if formatter else None) or ""
                        awaiting_prompt = (
                            last_txt[-500:].strip()
                            if last_txt.strip()
                            else "Turn complete. Reply below to continue this session with preserved context."
                        )
                    else:
                        final_status = "succeeded"
                else:
                    final_status = "failed"
        except asyncio.CancelledError:
            active.cancelled = True
            if not active.cancel_reason:
                active.cancel_reason = "Run task was cancelled (server shutting down or restarting)"
            await self._terminate_pg(active.pid)
            final_status = "cancelled"
        except Exception as exc:
            tb = traceback.format_exc().strip()
            err_msg = redactor.redact(
                f"{nl}[agent-hub error] Failed to execute run: {type(exc).__name__}: {exc}{nl}{tb}{nl}"
            )
            with log_path.open("a", encoding="utf-8") as fh, active.events_path.open(
                "a", encoding="utf-8"
            ) as ev_fh:
                active.emit_output(fh, err_msg)
                active.emit_event(
                    ev_fh,
                    "error",
                    f"Failed to execute run: {type(exc).__name__}: {exc}\n{tb}",
                    redactor=redactor,
                )
            final_status = "cancelled" if active.cancelled else "failed"
        finally:
            elapsed = time.monotonic() - started_mono
            footer_lines = [
                f"{nl}{'-' * 72}",
                (
                    f"[agent-hub] Turn #{active.turn} finished: status={final_status}"
                    f" | exit_code={exit_code if exit_code is not None else 'n/a'}"
                    f" | duration={elapsed:.2f}s"
                ),
            ]
            if active.turn == 1 and final_status in ("succeeded", "failed", "cancelled"):
                footer_lines.append(
                    f"[agent-hub] Run finished: status={final_status}"
                    f" | exit_code={exit_code if exit_code is not None else 'n/a'}"
                    f" | duration={elapsed:.2f}s"
                )
            if final_status == "awaiting_input":
                footer_lines.append(
                    "[agent-hub] Waiting for your follow-up input (session context preserved). "
                    "Send a reply below or click Mark Complete."
                )
            elif active.cancelled and active.cancel_reason:
                footer_lines.append(f"[agent-hub] Cancellation reason: {active.cancel_reason}")
            elif final_status == "failed":
                hint = _describe_exit_code(exit_code)
                if hint:
                    footer_lines.append(f"[agent-hub error] {hint}")
                if active.process_output_chars == 0:
                    footer_lines.append(
                        "[agent-hub error] Process exited without writing any output to stdout/stderr. "
                        "Inspect the Command & Inputs tab and verify the binary, arguments, and environment."
                    )
            footer = redactor.redact(nl.join(footer_lines) + nl)
            try:
                with log_path.open("a", encoding="utf-8") as fh, active.events_path.open(
                    "a", encoding="utf-8"
                ) as ev_fh:
                    active.emit_output(fh, footer)
                    if final_status == "failed":
                        hint = _describe_exit_code(exit_code) or f"Process exited with code {exit_code}"
                        active.emit_event(
                            ev_fh,
                            "error",
                            hint,
                            data={"exit_code": exit_code, "duration_seconds": round(elapsed, 2)},
                            redactor=redactor,
                        )
                    else:
                        active.emit_event(
                            ev_fh,
                            "lifecycle",
                            f"Turn #{active.turn} finished ({final_status}, {elapsed:.2f}s)",
                            data={
                                "status": final_status,
                                "exit_code": exit_code,
                                "duration_seconds": round(elapsed, 2),
                            },
                            redactor=redactor,
                        )
            except OSError:
                pass

            captured_session = formatter.session_id if formatter else None
            captured_tokens = formatter.total_tokens if formatter else None
            captured_cost = formatter.total_cost_usd if formatter else None

            await self.db.update_run(
                active.run_id,
                status=final_status,
                exit_code=exit_code,
                finished_at=None if final_status == "awaiting_input" else utc_now_iso(),
                session_id=captured_session,
                awaiting_input_prompt=awaiting_prompt,
                clear_awaiting_input_prompt=(final_status != "awaiting_input"),
                total_tokens=captured_tokens,
                total_cost_usd=captured_cost,
            )
            await self._notify_global(active.run_id, final_status)
            active.publish(
                {
                    "type": "exit",
                    "status": final_status,
                    "exit_code": exit_code,
                    "session_id": captured_session,
                    "turn": active.turn,
                    "awaiting_input_prompt": awaiting_prompt,
                }
            )
            active.publish(None)
            self._active.pop(active.run_id, None)

    async def _run_stream(
        self,
        active: ActiveRun,
        argv: list[str],
        cwd: Path,
        env: dict[str, str],
        redactor: SecretRedactor,
        log_path: Path,
        timeout_seconds: int,
        *,
        formatter: StreamOutputFormatter | None = None,
    ) -> int:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        active.pid = proc.pid
        assert proc.stdout is not None

        persisted_session_id: str | None = formatter.session_id if formatter else None

        with log_path.open("a", encoding="utf-8") as log_fh, active.events_path.open(
            "a", encoding="utf-8"
        ) as ev_fh:
            active.emit_output(log_fh, f"[agent-hub] Process started (pid={proc.pid})\n")

            async def _maybe_persist_session() -> None:
                nonlocal persisted_session_id
                if formatter and formatter.session_id and formatter.session_id != persisted_session_id:
                    persisted_session_id = formatter.session_id
                    await self.db.update_run(active.run_id, session_id=persisted_session_id)
                    active.publish({"type": "meta", "session_id": persisted_session_id})

            async def _pump() -> None:
                while True:
                    chunk = await proc.stdout.read(4096)
                    if not chunk:
                        break
                    decoded = chunk.decode("utf-8", errors="replace")
                    if formatter is not None:
                        rendered, evs = formatter.feed_rich(decoded)
                        if rendered:
                            active.emit_output(log_fh, redactor.redact(rendered), from_process=True)
                        for delta_txt in formatter.pop_live_deltas():
                            active.publish(
                                {
                                    "type": "assistant_delta",
                                    "data": redactor.redact(delta_txt),
                                    "turn": active.turn,
                                }
                            )
                        for ev in evs:
                            active.emit_event(
                                ev_fh,
                                ev["kind"],
                                ev["text"],
                                data=ev.get("data"),
                                redactor=redactor,
                            )
                        await _maybe_persist_session()
                    else:
                        redacted = redactor.redact(decoded)
                        active.emit_output(log_fh, redacted, from_process=True)
                if formatter is not None:
                    rem, evs = formatter.flush_rich()
                    if rem:
                        active.emit_output(log_fh, redactor.redact(rem), from_process=True)
                    for ev in evs:
                        active.emit_event(
                            ev_fh,
                            ev["kind"],
                            ev["text"],
                            data=ev.get("data"),
                            redactor=redactor,
                        )
                    await _maybe_persist_session()

            try:
                await asyncio.wait_for(_pump(), timeout=timeout_seconds)
                return await proc.wait()
            except TimeoutError:
                await self._terminate_pg(proc.pid)
                msg = f"\n[agent-hub error] Run timed out after {timeout_seconds}s and was terminated\n"
                active.emit_output(log_fh, msg)
                active.emit_event(
                    ev_fh,
                    "error",
                    f"Run timed out after {timeout_seconds}s and was terminated",
                    redactor=redactor,
                )
                return 124

    async def _run_pty(
        self,
        active: ActiveRun,
        argv: list[str],
        cwd: Path,
        env: dict[str, str],
        redactor: SecretRedactor,
        log_path: Path,
        timeout_seconds: int,
    ) -> int:
        master_fd, slave_fd = pty.openpty()
        # Set default terminal window size (28 rows x 110 cols)
        try:
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 110, 0, 0))
        except OSError:
            pass

        env_pty = dict(env)
        env_pty.setdefault("TERM", "xterm-256color")

        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env_pty,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            start_new_session=True,
        )
        os.close(slave_fd)
        active.pid = proc.pid
        active.master_fd = master_fd

        loop = asyncio.get_running_loop()
        eof_event = asyncio.Event()
        log_fh = log_path.open("a", encoding="utf-8")

        def _on_readable() -> None:
            try:
                data = os.read(master_fd, 4096)
                if not data:
                    loop.remove_reader(master_fd)
                    eof_event.set()
                    return
                text = redactor.redact(data.decode("utf-8", errors="replace"))
                active.emit_output(log_fh, text, from_process=True)
            except OSError:
                loop.remove_reader(master_fd)
                eof_event.set()

        loop.add_reader(master_fd, _on_readable)
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout_seconds)
            # Give reader a brief window to drain remaining bytes
            try:
                await asyncio.wait_for(eof_event.wait(), timeout=0.4)
            except TimeoutError:
                pass
            return proc.returncode if proc.returncode is not None else 0
        except TimeoutError:
            await self._terminate_pg(proc.pid)
            active.emit_output(
                log_fh,
                f"\r\n[agent-hub error] PTY run timed out after {timeout_seconds}s and was terminated\r\n",
            )
            return 124
        finally:
            try:
                loop.remove_reader(master_fd)
            except Exception:
                pass
            active.master_fd = None
            try:
                os.close(master_fd)
            except OSError:
                pass
            log_fh.close()

    def write_pty_input(self, run_id: str, data: str) -> bool:
        active = self._active.get(run_id)
        if active is None or active.master_fd is None:
            return False
        try:
            os.write(active.master_fd, data.encode("utf-8"))
            return True
        except OSError:
            return False

    def resize_pty(self, run_id: str, rows: int, cols: int) -> bool:
        active = self._active.get(run_id)
        if active is None or active.master_fd is None:
            return False
        try:
            winsize = struct.pack("HHHH", max(5, rows), max(20, cols), 0, 0)
            fcntl.ioctl(active.master_fd, termios.TIOCSWINSZ, winsize)
            if active.pid:
                try:
                    os.killpg(active.pid, signal.SIGWINCH)
                except OSError:
                    pass
            return True
        except OSError:
            return False

    async def _terminate_pg(self, pid: int | None) -> None:
        if not pid:
            return
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        await asyncio.sleep(1.0)
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    async def cancel_run(self, run_id: str, reason: str = "Cancelled by user") -> bool:
        active = self._active.get(run_id)
        if active is None:
            return False
        active.cancelled = True
        active.cancel_reason = reason
        await self._terminate_pg(active.pid)
        return True

    async def shutdown(self) -> None:
        for run_id in list(self._active.keys()):
            await self.cancel_run(
                run_id, reason="Agent Hub server stopped or restarted while run was active"
            )

    def list_artifacts(self, run: RunRecord) -> list[ArtifactItem]:
        adir = Path(run.artifact_dir)
        if not adir.is_dir():
            return []
        items: list[ArtifactItem] = []
        for p in sorted(adir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(adir).as_posix()
                ext = p.suffix.lower().lstrip(".") or "text"
                items.append(ArtifactItem(relpath=rel, size_bytes=p.stat().st_size, kind=ext))
        return items

    def read_artifact(self, run: RunRecord, relpath: str) -> tuple[Path, str]:
        adir = Path(run.artifact_dir).resolve()
        candidate = (adir / relpath).resolve()
        try:
            candidate.relative_to(adir)
        except ValueError as exc:
            raise ValueError("Artifact path escapes artifact directory") from exc
        if not candidate.is_file():
            raise FileNotFoundError(f"Artifact not found: {relpath}")
        return candidate, candidate.read_text(encoding="utf-8", errors="replace")

    async def get_diff(self, run_id: str):
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")
        wt = Path(run.worktree_path) if run.worktree_path else None
        return get_worktree_diff(run.id, wt, run.worktree_branch)

    async def apply_worktree(self, run_id: str) -> list[str]:
        run = await self.db.get_run(run_id)
        if run is None or not run.worktree_path:
            raise FileNotFoundError("Worktree not found for run")
        return apply_worktree_changes(Path(run.target_path), Path(run.worktree_path))

    async def discard_worktree(self, run_id: str) -> None:
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")
        wt = Path(run.worktree_path) if run.worktree_path else None
        discard_worktree(Path(run.target_path), wt, run.worktree_branch)
        await self.db.update_run(run_id, worktree_path="", worktree_branch="")
