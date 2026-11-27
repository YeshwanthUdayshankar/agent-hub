from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import signal
import struct
import termios
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.models import ArtifactItem, AssetInfo, RunRecord, RunRequest
from agent_hub.runner.adapters import build_cli_engine_plan, build_coding_cli_plan
from agent_hub.runner.env_redactor import (
    SecretRedactor,
    build_langfuse_session_url,
    build_run_env,
)
from agent_hub.runner.worktree import (
    apply_worktree_changes,
    create_worktree,
    discard_worktree,
    get_worktree_diff,
    has_commits,
    is_git_repo,
    stage_ephemeral_assets,
)
from agent_hub.scanner import utc_now_iso


@dataclass
class ActiveRun:
    run_id: str
    exec_mode: str
    pid: int | None = None
    master_fd: int | None = None
    subscribers: set[asyncio.Queue[dict[str, Any] | None]] = field(default_factory=set)
    task: asyncio.Task[None] | None = None
    cancelled: bool = False

    def publish(self, event: dict[str, Any] | None) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass


class RunOrchestrator:
    def __init__(self, config: HubConfig, db: HubDatabase) -> None:
        self.config = config
        self.db = db
        self._active: dict[str, ActiveRun] = {}
        self._semaphore = asyncio.Semaphore(config.max_concurrent_runs)

    @property
    def active_count(self) -> int:
        return len(self._active)

    def get_active(self, run_id: str) -> ActiveRun | None:
        return self._active.get(run_id)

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

        if prelim_isolation == "worktree" and is_git_repo(target_path) and has_commits(target_path):
            worktree_path, worktree_branch = create_worktree(
                target_path, self.config.worktrees_dir, run_id
            )
            effective_target = worktree_path
            if ephemeral_assets:
                stage_ephemeral_assets(worktree_path, ephemeral_assets)
            elif asset and asset.kind in ("skill", "subagent"):
                stage_ephemeral_assets(worktree_path, [asset])
        else:
            prelim_isolation = "direct"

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
            )
            plan.isolation_mode = prelim_isolation

        env, redactor = build_run_env(
            self.config,
            run_id=run_id,
            engine_cwd=plan.engine_cwd,
            target_path=target_path,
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
            started_at=utc_now_iso(),
        )
        await self.db.create_run(record)

        active = ActiveRun(run_id=run_id, exec_mode=plan.exec_mode)
        self._active[run_id] = active
        active.task = asyncio.create_task(
            self._execute(active, plan.command_argv, plan.cwd, env, redactor, log_path, plan.timeout_seconds)
        )
        return record

    async def _execute(
        self,
        active: ActiveRun,
        argv: list[str],
        cwd: Path,
        env: dict[str, str],
        redactor: SecretRedactor,
        log_path: Path,
        timeout_seconds: int,
    ) -> None:
        exit_code: int | None = None
        final_status = "failed"
        try:
            async with self._semaphore:
                await self.db.update_run(active.run_id, status="running")
                active.publish({"type": "status", "status": "running"})

                if active.exec_mode == "pty":
                    exit_code = await self._run_pty(active, argv, cwd, env, redactor, log_path, timeout_seconds)
                else:
                    exit_code = await self._run_stream(active, argv, cwd, env, redactor, log_path, timeout_seconds)

                if active.cancelled:
                    final_status = "cancelled"
                elif exit_code == 0:
                    final_status = "succeeded"
                else:
                    final_status = "failed"
        except Exception as exc:
            err_msg = redactor.redact(f"\n[agent-hub error] {exc}\n")
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(err_msg)
            active.publish({"type": "output", "data": err_msg})
            final_status = "cancelled" if active.cancelled else "failed"
        finally:
            await self.db.update_run(
                active.run_id,
                status=final_status,
                exit_code=exit_code,
                finished_at=utc_now_iso(),
            )
            active.publish({"type": "exit", "status": final_status, "exit_code": exit_code})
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
    ) -> int:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        active.pid = proc.pid
        assert proc.stdout is not None

        with log_path.open("a", encoding="utf-8") as log_fh:
            async def _pump() -> None:
                while True:
                    chunk = await proc.stdout.read(4096)
                    if not chunk:
                        break
                    text = redactor.redact(chunk.decode("utf-8", errors="replace"))
                    log_fh.write(text)
                    log_fh.flush()
                    active.publish({"type": "output", "data": text})

            try:
                await asyncio.wait_for(_pump(), timeout=timeout_seconds)
                return await proc.wait()
            except TimeoutError:
                await self._terminate_pg(proc.pid)
                msg = f"\n[agent-hub] Run timed out after {timeout_seconds}s\n"
                log_fh.write(msg)
                active.publish({"type": "output", "data": msg})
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
                log_fh.write(text)
                log_fh.flush()
                active.publish({"type": "output", "data": text})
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

    async def cancel_run(self, run_id: str) -> bool:
        active = self._active.get(run_id)
        if active is None:
            return False
        active.cancelled = True
        await self._terminate_pg(active.pid)
        return True

    async def shutdown(self) -> None:
        for run_id in list(self._active.keys()):
            await self.cancel_run(run_id)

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
