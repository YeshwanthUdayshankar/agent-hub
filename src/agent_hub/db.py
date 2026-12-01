from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import aiosqlite

from agent_hub.models import (
    AssetInfo,
    AssetLinkInfo,
    RepoInfo,
    RunRecord,
    ScheduleRecord,
    TemplateRecord,
)

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS repos (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  path TEXT UNIQUE NOT NULL,
  is_git INTEGER NOT NULL,
  git_branch TEXT,
  git_dirty INTEGER NOT NULL DEFAULT 0,
  git_remote TEXT,
  stack_json TEXT NOT NULL DEFAULT '[]',
  readme_excerpt TEXT,
  last_scanned_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  repo_id TEXT REFERENCES repos(id) ON DELETE CASCADE,
  repo_name TEXT,
  scope TEXT NOT NULL,
  path TEXT NOT NULL,
  content_sha256 TEXT,
  symlink_target TEXT,
  symlink_broken INTEGER NOT NULL DEFAULT 0,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  last_scanned_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asset_links (
  id TEXT PRIMARY KEY,
  source_asset_id TEXT NOT NULL,
  source_path TEXT NOT NULL,
  target_repo_id TEXT REFERENCES repos(id) ON DELETE SET NULL,
  target_path TEXT UNIQUE NOT NULL,
  mode TEXT NOT NULL,
  copied_sha256 TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  asset_id TEXT,
  asset_name TEXT NOT NULL,
  adapter TEXT NOT NULL,
  run_mode TEXT NOT NULL DEFAULT 'direct',
  runner_cli TEXT,
  brain_id TEXT,
  cli_command TEXT,
  target_repo_id TEXT,
  target_path TEXT NOT NULL,
  isolation_mode TEXT NOT NULL,
  worktree_path TEXT,
  worktree_branch TEXT,
  exec_mode TEXT NOT NULL,
  status TEXT NOT NULL,
  command_argv_json TEXT NOT NULL DEFAULT '[]',
  inputs_json TEXT NOT NULL DEFAULT '{}',
  env_profile TEXT,
  exit_code INTEGER,
  log_path TEXT NOT NULL,
  artifact_dir TEXT NOT NULL,
  langfuse_url TEXT,
  session_id TEXT,
  turn_count INTEGER NOT NULL DEFAULT 1,
  awaiting_input_prompt TEXT,
  total_tokens INTEGER,
  total_cost_usd REAL,
  security_profile TEXT NOT NULL DEFAULT 'monitored',
  network_policy TEXT,
  sandbox_backend TEXT,
  security_alerts_count INTEGER NOT NULL DEFAULT 0,
  blocked_actions_count INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  cron_expr TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  template_id TEXT,
  asset_id TEXT,
  adapter TEXT NOT NULL,
  runner_cli TEXT,
  target_repo_id TEXT,
  target_path TEXT,
  prompt TEXT NOT NULL DEFAULT '',
  inputs_json TEXT NOT NULL DEFAULT '{}',
  ephemeral_asset_ids_json TEXT NOT NULL DEFAULT '[]',
  isolation_mode TEXT,
  env_profile TEXT,
  load_target_dotenv INTEGER NOT NULL DEFAULT 0,
  auto_approve INTEGER NOT NULL DEFAULT 0,
  last_run_id TEXT,
  last_run_at TEXT,
  next_run_at TEXT,
  run_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS templates (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  asset_id TEXT,
  adapter TEXT NOT NULL,
  runner_cli TEXT,
  target_repo_id TEXT,
  target_path TEXT,
  prompt TEXT NOT NULL DEFAULT '',
  inputs_json TEXT NOT NULL DEFAULT '{}',
  ephemeral_asset_ids_json TEXT NOT NULL DEFAULT '[]',
  isolation_mode TEXT,
  exec_mode TEXT NOT NULL DEFAULT 'stream',
  env_profile TEXT,
  load_target_dotenv INTEGER NOT NULL DEFAULT 0,
  auto_approve INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_kind ON assets(kind);
CREATE INDEX IF NOT EXISTS idx_assets_repo ON assets(repo_id);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_schedules_next ON schedules(enabled, next_run_at);
CREATE INDEX IF NOT EXISTS idx_templates_updated ON templates(updated_at DESC);
"""


class HubDatabase:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        # Lightweight forward-compatible column migrations
        cur = await self._conn.execute("PRAGMA table_info(schedules)")
        cols = {r["name"] for r in await cur.fetchall()}
        if "auto_approve" not in cols:
            await self._conn.execute(
                "ALTER TABLE schedules ADD COLUMN auto_approve INTEGER NOT NULL DEFAULT 0"
            )
        if "template_id" not in cols:
            await self._conn.execute("ALTER TABLE schedules ADD COLUMN template_id TEXT")

        run_cur = await self._conn.execute("PRAGMA table_info(runs)")
        run_cols = {r["name"] for r in await run_cur.fetchall()}
        if "session_id" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN session_id TEXT")
        if "turn_count" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN turn_count INTEGER NOT NULL DEFAULT 1")
        if "awaiting_input_prompt" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN awaiting_input_prompt TEXT")
        if "total_tokens" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN total_tokens INTEGER")
        if "total_cost_usd" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN total_cost_usd REAL")
        if "security_profile" not in run_cols:
            await self._conn.execute(
                "ALTER TABLE runs ADD COLUMN security_profile TEXT NOT NULL DEFAULT 'monitored'"
            )
        if "network_policy" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN network_policy TEXT")
        if "sandbox_backend" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN sandbox_backend TEXT")
        if "security_alerts_count" not in run_cols:
            await self._conn.execute(
                "ALTER TABLE runs ADD COLUMN security_alerts_count INTEGER NOT NULL DEFAULT 0"
            )
        if "blocked_actions_count" not in run_cols:
            await self._conn.execute(
                "ALTER TABLE runs ADD COLUMN blocked_actions_count INTEGER NOT NULL DEFAULT 0"
            )
        if "run_mode" not in run_cols:
            await self._conn.execute(
                "ALTER TABLE runs ADD COLUMN run_mode TEXT NOT NULL DEFAULT 'direct'"
            )
        if "brain_id" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN brain_id TEXT")
        if "cli_command" not in run_cols:
            await self._conn.execute("ALTER TABLE runs ADD COLUMN cli_command TEXT")
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def replace_catalog(self, repos: list[RepoInfo], assets: list[AssetInfo]) -> None:
        async with self._write_lock:
            # Upsert first, then prune stale IDs so concurrent reads (e.g. POST /api/runs during
            # a background rescan) never observe an empty assets/repos table mid-scan.
            for repo in repos:
                await self.conn.execute(
                    """
                    INSERT OR REPLACE INTO repos (id, name, path, is_git, git_branch, git_dirty, git_remote, stack_json, readme_excerpt, last_scanned_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        repo.id,
                        repo.name,
                        repo.path,
                        int(repo.is_git),
                        repo.git_branch,
                        int(repo.git_dirty),
                        repo.git_remote,
                        json.dumps(repo.stack),
                        repo.readme_excerpt,
                        repo.last_scanned_at,
                    ),
                )
            for asset in assets:
                await self.conn.execute(
                    """
                    INSERT OR REPLACE INTO assets (id, kind, name, description, repo_id, repo_name, scope, path, content_sha256, symlink_target, symlink_broken, metadata_json, last_scanned_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        asset.id,
                        asset.kind,
                        asset.name,
                        asset.description,
                        asset.repo_id,
                        asset.repo_name,
                        asset.scope,
                        asset.path,
                        asset.content_sha256,
                        asset.symlink_target,
                        int(asset.symlink_broken),
                        json.dumps(asset.metadata),
                        asset.last_scanned_at,
                    ),
                )
            asset_ids = [a.id for a in assets]
            if asset_ids:
                placeholders = ",".join("?" for _ in asset_ids)
                await self.conn.execute(f"DELETE FROM assets WHERE id NOT IN ({placeholders})", asset_ids)
            else:
                await self.conn.execute("DELETE FROM assets")
            repo_ids = [r.id for r in repos]
            if repo_ids:
                placeholders = ",".join("?" for _ in repo_ids)
                await self.conn.execute(f"DELETE FROM repos WHERE id NOT IN ({placeholders})", repo_ids)
            else:
                await self.conn.execute("DELETE FROM repos")
            await self.conn.commit()

    async def list_repos(self) -> list[RepoInfo]:
        counts_cur = await self.conn.execute(
            "SELECT repo_id, kind, COUNT(*) AS cnt FROM assets WHERE repo_id IS NOT NULL GROUP BY repo_id, kind"
        )
        counts_map: dict[str, dict[str, int]] = {}
        async for row in counts_cur:
            counts_map.setdefault(row["repo_id"], {})[row["kind"]] = int(row["cnt"])

        cur = await self.conn.execute("SELECT * FROM repos ORDER BY lower(name) ASC")
        rows = await cur.fetchall()
        return [
            RepoInfo(
                id=r["id"],
                name=r["name"],
                path=r["path"],
                is_git=bool(r["is_git"]),
                git_branch=r["git_branch"],
                git_dirty=bool(r["git_dirty"]),
                git_remote=r["git_remote"],
                stack=json.loads(r["stack_json"]),
                readme_excerpt=r["readme_excerpt"],
                asset_counts=counts_map.get(r["id"], {}),
                last_scanned_at=r["last_scanned_at"],
            )
            for r in rows
        ]

    async def get_repo(self, repo_id: str) -> RepoInfo | None:
        repos = await self.list_repos()
        for repo in repos:
            if repo.id == repo_id:
                return repo
        return None

    async def list_assets(
        self,
        kind: str | None = None,
        repo_id: str | None = None,
        scope: str | None = None,
        q: str | None = None,
    ) -> list[AssetInfo]:
        clauses: list[str] = []
        params: list[Any] = []
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if repo_id:
            clauses.append("repo_id = ?")
            params.append(repo_id)
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        if q:
            clauses.append("(lower(name) LIKE ? OR lower(description) LIKE ? OR lower(path) LIKE ?)")
            like = f"%{q.lower()}%"
            params.extend([like, like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = await self.conn.execute(f"SELECT * FROM assets {where} ORDER BY kind, lower(name)", params)
        rows = await cur.fetchall()

        links = await self.list_links()
        links_by_target = {lnk.target_path: lnk for lnk in links}
        # Build a lookup by path so we can compute copy drift dynamically
        all_cur = await self.conn.execute("SELECT path, content_sha256 FROM assets")
        sha_by_path = {r["path"]: r["content_sha256"] for r in await all_cur.fetchall()}

        result: list[AssetInfo] = []
        for r in rows:
            link = links_by_target.get(r["path"])
            drift = None
            link_id = None
            link_src = None
            if bool(r["symlink_broken"]):
                drift = "broken_symlink"
            elif r["symlink_target"]:
                drift = "in_sync"
                link_src = r["symlink_target"]
            if link is not None:
                link_id = link.id
                link_src = link.source_path
                if link.mode == "symlink":
                    drift = "broken_symlink" if bool(r["symlink_broken"]) else "in_sync"
                else:
                    src_sha = sha_by_path.get(link.source_path)
                    cur_sha = r["content_sha256"]
                    if cur_sha and link.copied_sha256 and cur_sha != link.copied_sha256:
                        drift = "locally_modified"
                    elif src_sha and link.copied_sha256 and src_sha != link.copied_sha256:
                        drift = "source_updated"
                    else:
                        drift = "in_sync"

            result.append(
                AssetInfo(
                    id=r["id"],
                    kind=r["kind"],
                    name=r["name"],
                    description=r["description"],
                    repo_id=r["repo_id"],
                    repo_name=r["repo_name"],
                    scope=r["scope"],
                    path=r["path"],
                    content_sha256=r["content_sha256"],
                    symlink_target=r["symlink_target"],
                    symlink_broken=bool(r["symlink_broken"]),
                    metadata=json.loads(r["metadata_json"]),
                    drift_status=drift,
                    link_id=link_id,
                    link_source_path=link_src,
                    last_scanned_at=r["last_scanned_at"],
                )
            )
        return result

    async def get_asset(self, asset_id: str) -> AssetInfo | None:
        assets = await self.list_assets()
        for asset in assets:
            if asset.id == asset_id:
                return asset
        return None

    async def upsert_link(self, link: AssetLinkInfo) -> None:
        await self.conn.execute(
            """
            INSERT INTO asset_links (id, source_asset_id, source_path, target_repo_id, target_path, mode, copied_sha256, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(target_path) DO UPDATE SET
              source_asset_id=excluded.source_asset_id,
              source_path=excluded.source_path,
              target_repo_id=excluded.target_repo_id,
              mode=excluded.mode,
              copied_sha256=excluded.copied_sha256,
              created_at=excluded.created_at
            """,
            (
                link.id,
                link.source_asset_id,
                link.source_path,
                link.target_repo_id,
                link.target_path,
                link.mode,
                link.copied_sha256,
                link.created_at,
            ),
        )
        await self.conn.commit()

    async def list_links(self) -> list[AssetLinkInfo]:
        cur = await self.conn.execute("SELECT * FROM asset_links ORDER BY created_at DESC")
        rows = await cur.fetchall()
        return [
            AssetLinkInfo(
                id=r["id"],
                source_asset_id=r["source_asset_id"],
                source_path=r["source_path"],
                target_repo_id=r["target_repo_id"],
                target_path=r["target_path"],
                mode=r["mode"],
                copied_sha256=r["copied_sha256"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def get_link(self, link_id: str) -> AssetLinkInfo | None:
        cur = await self.conn.execute("SELECT * FROM asset_links WHERE id = ?", (link_id,))
        r = await cur.fetchone()
        if r is None:
            return None
        return AssetLinkInfo(
            id=r["id"],
            source_asset_id=r["source_asset_id"],
            source_path=r["source_path"],
            target_repo_id=r["target_repo_id"],
            target_path=r["target_path"],
            mode=r["mode"],
            copied_sha256=r["copied_sha256"],
            created_at=r["created_at"],
        )

    async def delete_link(self, link_id: str) -> None:
        await self.conn.execute("DELETE FROM asset_links WHERE id = ?", (link_id,))
        await self.conn.commit()

    async def create_run(self, run: RunRecord) -> None:
        await self.conn.execute(
            """
            INSERT INTO runs (
              id, asset_id, asset_name, adapter, run_mode, runner_cli, brain_id, cli_command,
              target_repo_id, target_path,
              isolation_mode, worktree_path, worktree_branch, exec_mode, status,
              command_argv_json, inputs_json, env_profile, exit_code, log_path,
              artifact_dir, langfuse_url, session_id, turn_count, awaiting_input_prompt,
              total_tokens, total_cost_usd, security_profile, network_policy,
              sandbox_backend, security_alerts_count, blocked_actions_count,
              started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.id,
                run.asset_id,
                run.asset_name,
                run.adapter,
                run.run_mode,
                run.runner_cli,
                run.brain_id,
                run.cli_command,
                run.target_repo_id,
                run.target_path,
                run.isolation_mode,
                run.worktree_path,
                run.worktree_branch,
                run.exec_mode,
                run.status,
                json.dumps(run.command_argv),
                json.dumps(run.inputs),
                run.env_profile,
                run.exit_code,
                run.log_path,
                run.artifact_dir,
                run.langfuse_url,
                run.session_id,
                run.turn_count,
                run.awaiting_input_prompt,
                run.total_tokens,
                run.total_cost_usd,
                run.security_profile,
                run.network_policy,
                run.sandbox_backend,
                run.security_alerts_count,
                run.blocked_actions_count,
                run.started_at,
                run.finished_at,
            ),
        )
        await self.conn.commit()

    async def update_run(
        self,
        run_id: str,
        *,
        status: str | None = None,
        exit_code: int | None = None,
        finished_at: str | None = None,
        clear_finished_at: bool = False,
        worktree_path: str | None = None,
        worktree_branch: str | None = None,
        langfuse_url: str | None = None,
        session_id: str | None = None,
        turn_count: int | None = None,
        awaiting_input_prompt: str | None = None,
        clear_awaiting_input_prompt: bool = False,
        total_tokens: int | None = None,
        total_cost_usd: float | None = None,
        security_profile: str | None = None,
        network_policy: str | None = None,
        sandbox_backend: str | None = None,
        security_alerts_count: int | None = None,
        blocked_actions_count: int | None = None,
        command_argv: list[str] | None = None,
    ) -> None:
        updates: list[str] = []
        params: list[Any] = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if exit_code is not None:
            updates.append("exit_code = ?")
            params.append(exit_code)
        if clear_finished_at:
            updates.append("finished_at = NULL")
        elif finished_at is not None:
            updates.append("finished_at = ?")
            params.append(finished_at)
        if worktree_path is not None:
            updates.append("worktree_path = ?")
            params.append(worktree_path)
        if worktree_branch is not None:
            updates.append("worktree_branch = ?")
            params.append(worktree_branch)
        if langfuse_url is not None:
            updates.append("langfuse_url = ?")
            params.append(langfuse_url)
        if session_id is not None:
            updates.append("session_id = ?")
            params.append(session_id)
        if turn_count is not None:
            updates.append("turn_count = ?")
            params.append(turn_count)
        if clear_awaiting_input_prompt:
            updates.append("awaiting_input_prompt = NULL")
        elif awaiting_input_prompt is not None:
            updates.append("awaiting_input_prompt = ?")
            params.append(awaiting_input_prompt)
        if total_tokens is not None:
            updates.append("total_tokens = ?")
            params.append(total_tokens)
        if total_cost_usd is not None:
            updates.append("total_cost_usd = ?")
            params.append(total_cost_usd)
        if security_profile is not None:
            updates.append("security_profile = ?")
            params.append(security_profile)
        if network_policy is not None:
            updates.append("network_policy = ?")
            params.append(network_policy)
        if sandbox_backend is not None:
            updates.append("sandbox_backend = ?")
            params.append(sandbox_backend)
        if security_alerts_count is not None:
            updates.append("security_alerts_count = ?")
            params.append(security_alerts_count)
        if blocked_actions_count is not None:
            updates.append("blocked_actions_count = ?")
            params.append(blocked_actions_count)
        if command_argv is not None:
            updates.append("command_argv_json = ?")
            params.append(json.dumps(command_argv))
        if not updates:
            return
        params.append(run_id)
        await self.conn.execute(f"UPDATE runs SET {', '.join(updates)} WHERE id = ?", params)
        await self.conn.commit()

    def _row_to_run(self, r: aiosqlite.Row) -> RunRecord:
        return RunRecord(
            id=r["id"],
            asset_id=r["asset_id"],
            asset_name=r["asset_name"],
            adapter=r["adapter"],
            run_mode=r["run_mode"] or "direct",
            runner_cli=r["runner_cli"],
            brain_id=r["brain_id"],
            cli_command=r["cli_command"],
            target_repo_id=r["target_repo_id"],
            target_path=r["target_path"],
            isolation_mode=r["isolation_mode"],
            worktree_path=r["worktree_path"],
            worktree_branch=r["worktree_branch"],
            exec_mode=r["exec_mode"],
            status=r["status"],
            command_argv=json.loads(r["command_argv_json"]),
            inputs=json.loads(r["inputs_json"]),
            env_profile=r["env_profile"],
            exit_code=r["exit_code"],
            log_path=r["log_path"],
            artifact_dir=r["artifact_dir"],
            langfuse_url=r["langfuse_url"],
            session_id=r["session_id"],
            turn_count=int(r["turn_count"]) if r["turn_count"] is not None else 1,
            awaiting_input_prompt=r["awaiting_input_prompt"],
            total_tokens=r["total_tokens"],
            total_cost_usd=r["total_cost_usd"],
            security_profile=r["security_profile"] or "monitored",
            network_policy=r["network_policy"],
            sandbox_backend=r["sandbox_backend"],
            security_alerts_count=int(r["security_alerts_count"] or 0),
            blocked_actions_count=int(r["blocked_actions_count"] or 0),
            started_at=r["started_at"],
            finished_at=r["finished_at"],
        )

    async def list_runs(self, limit: int = 100) -> list[RunRecord]:
        cur = await self.conn.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,))
        rows = await cur.fetchall()
        return [self._row_to_run(r) for r in rows]

    async def get_run(self, run_id: str) -> RunRecord | None:
        cur = await self.conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,))
        r = await cur.fetchone()
        return self._row_to_run(r) if r is not None else None

    def _row_to_schedule(self, r: aiosqlite.Row) -> ScheduleRecord:
        return ScheduleRecord(
            id=r["id"],
            name=r["name"],
            cron_expr=r["cron_expr"],
            enabled=bool(r["enabled"]),
            template_id=r["template_id"],
            asset_id=r["asset_id"],
            adapter=r["adapter"],
            runner_cli=r["runner_cli"],
            target_repo_id=r["target_repo_id"],
            target_path=r["target_path"],
            prompt=r["prompt"],
            inputs=json.loads(r["inputs_json"]),
            ephemeral_asset_ids=json.loads(r["ephemeral_asset_ids_json"]),
            isolation_mode=r["isolation_mode"],
            env_profile=r["env_profile"],
            load_target_dotenv=bool(r["load_target_dotenv"]),
            auto_approve=bool(r["auto_approve"]),
            last_run_id=r["last_run_id"],
            last_run_at=r["last_run_at"],
            next_run_at=r["next_run_at"],
            run_count=int(r["run_count"]),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def create_schedule(self, sched: ScheduleRecord) -> None:
        await self.conn.execute(
            """
            INSERT INTO schedules (
              id, name, cron_expr, enabled, template_id, asset_id, adapter, runner_cli,
              target_repo_id, target_path, prompt, inputs_json, ephemeral_asset_ids_json,
              isolation_mode, env_profile, load_target_dotenv, auto_approve, last_run_id, last_run_at,
              next_run_at, run_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sched.id,
                sched.name,
                sched.cron_expr,
                int(sched.enabled),
                sched.template_id,
                sched.asset_id,
                sched.adapter,
                sched.runner_cli,
                sched.target_repo_id,
                sched.target_path,
                sched.prompt,
                json.dumps(sched.inputs),
                json.dumps(sched.ephemeral_asset_ids),
                sched.isolation_mode,
                sched.env_profile,
                int(sched.load_target_dotenv),
                int(sched.auto_approve),
                sched.last_run_id,
                sched.last_run_at,
                sched.next_run_at,
                sched.run_count,
                sched.created_at,
                sched.updated_at,
            ),
        )
        await self.conn.commit()

    async def list_schedules(self) -> list[ScheduleRecord]:
        cur = await self.conn.execute("SELECT * FROM schedules ORDER BY created_at DESC")
        rows = await cur.fetchall()
        return [self._row_to_schedule(r) for r in rows]

    async def get_schedule(self, schedule_id: str) -> ScheduleRecord | None:
        cur = await self.conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,))
        r = await cur.fetchone()
        return self._row_to_schedule(r) if r is not None else None

    async def update_schedule(self, schedule_id: str, **fields: Any) -> ScheduleRecord | None:
        col_map = {
            "name": "name",
            "cron_expr": "cron_expr",
            "enabled": "enabled",
            "template_id": "template_id",
            "prompt": "prompt",
            "inputs": "inputs_json",
            "isolation_mode": "isolation_mode",
            "env_profile": "env_profile",
            "load_target_dotenv": "load_target_dotenv",
            "auto_approve": "auto_approve",
            "last_run_id": "last_run_id",
            "last_run_at": "last_run_at",
            "next_run_at": "next_run_at",
            "run_count": "run_count",
            "updated_at": "updated_at",
        }
        updates: list[str] = []
        params: list[Any] = []
        for key, val in fields.items():
            if key not in col_map:
                continue
            col = col_map[key]
            if key == "inputs":
                val = json.dumps(val)
            elif key in ("enabled", "load_target_dotenv", "auto_approve"):
                val = int(bool(val))
            updates.append(f"{col} = ?")
            params.append(val)
        if not updates:
            return await self.get_schedule(schedule_id)
        params.append(schedule_id)
        await self.conn.execute(f"UPDATE schedules SET {', '.join(updates)} WHERE id = ?", params)
        await self.conn.commit()
        return await self.get_schedule(schedule_id)

    async def delete_schedule(self, schedule_id: str) -> None:
        await self.conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        await self.conn.commit()

    def _row_to_template(self, r: aiosqlite.Row) -> TemplateRecord:
        return TemplateRecord(
            id=r["id"],
            name=r["name"],
            description=r["description"],
            asset_id=r["asset_id"],
            adapter=r["adapter"],
            runner_cli=r["runner_cli"],
            target_repo_id=r["target_repo_id"],
            target_path=r["target_path"],
            prompt=r["prompt"],
            inputs=json.loads(r["inputs_json"]),
            ephemeral_asset_ids=json.loads(r["ephemeral_asset_ids_json"]),
            isolation_mode=r["isolation_mode"],
            exec_mode=r["exec_mode"],
            env_profile=r["env_profile"],
            load_target_dotenv=bool(r["load_target_dotenv"]),
            auto_approve=bool(r["auto_approve"]),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def create_template(self, tpl: TemplateRecord) -> None:
        await self.conn.execute(
            """
            INSERT INTO templates (
              id, name, description, asset_id, adapter, runner_cli,
              target_repo_id, target_path, prompt, inputs_json, ephemeral_asset_ids_json,
              isolation_mode, exec_mode, env_profile, load_target_dotenv, auto_approve,
              created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tpl.id,
                tpl.name,
                tpl.description,
                tpl.asset_id,
                tpl.adapter,
                tpl.runner_cli,
                tpl.target_repo_id,
                tpl.target_path,
                tpl.prompt,
                json.dumps(tpl.inputs),
                json.dumps(tpl.ephemeral_asset_ids),
                tpl.isolation_mode,
                tpl.exec_mode,
                tpl.env_profile,
                int(tpl.load_target_dotenv),
                int(tpl.auto_approve),
                tpl.created_at,
                tpl.updated_at,
            ),
        )
        await self.conn.commit()

    async def list_templates(self) -> list[TemplateRecord]:
        cur = await self.conn.execute("SELECT * FROM templates ORDER BY updated_at DESC")
        rows = await cur.fetchall()
        return [self._row_to_template(r) for r in rows]

    async def get_template(self, template_id: str) -> TemplateRecord | None:
        cur = await self.conn.execute("SELECT * FROM templates WHERE id = ?", (template_id,))
        r = await cur.fetchone()
        return self._row_to_template(r) if r is not None else None

    async def update_template(self, template_id: str, **fields: Any) -> TemplateRecord | None:
        col_map = {
            "name": "name",
            "description": "description",
            "asset_id": "asset_id",
            "adapter": "adapter",
            "runner_cli": "runner_cli",
            "target_repo_id": "target_repo_id",
            "target_path": "target_path",
            "prompt": "prompt",
            "inputs": "inputs_json",
            "ephemeral_asset_ids": "ephemeral_asset_ids_json",
            "isolation_mode": "isolation_mode",
            "exec_mode": "exec_mode",
            "env_profile": "env_profile",
            "load_target_dotenv": "load_target_dotenv",
            "auto_approve": "auto_approve",
            "updated_at": "updated_at",
        }
        updates: list[str] = []
        params: list[Any] = []
        for key, val in fields.items():
            if key not in col_map:
                continue
            col = col_map[key]
            if key in ("inputs", "ephemeral_asset_ids"):
                val = json.dumps(val)
            elif key in ("load_target_dotenv", "auto_approve"):
                val = int(bool(val))
            updates.append(f"{col} = ?")
            params.append(val)
        if not updates:
            return await self.get_template(template_id)
        params.append(template_id)
        await self.conn.execute(f"UPDATE templates SET {', '.join(updates)} WHERE id = ?", params)
        await self.conn.commit()
        return await self.get_template(template_id)

    async def delete_template(self, template_id: str) -> None:
        await self.conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        await self.conn.commit()
