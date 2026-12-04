from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import aiosqlite

from agent_hub.models import (
    AssetInfo,
    AssetLinkInfo,
    GoalCampaignRecord,
    GoalEventRecord,
    GoalFactRecord,
    GoalInstallRequestRecord,
    GoalIntentRecord,
    McpServerRecord,
    RepoInfo,
    RunRecord,
    ScheduleRecord,
    TemplateRecord,
    WorkspaceKnowledgeRecord,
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
  brain_id TEXT,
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
  security_profile TEXT NOT NULL DEFAULT 'safe_sandbox',
  sandbox_backend TEXT NOT NULL DEFAULT 'auto',
  mandate_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS goal_campaigns (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  goal_prompt TEXT NOT NULL,
  status TEXT NOT NULL,
  phase INTEGER NOT NULL DEFAULT 1,
  parent_campaign_id TEXT,
  goal_history_json TEXT NOT NULL DEFAULT '[]',
  snapshot_path TEXT,
  target_repo_ids_json TEXT NOT NULL DEFAULT '[]',
  allowed_asset_kinds_json TEXT NOT NULL DEFAULT '[]',
  brain_pool_json TEXT NOT NULL DEFAULT '[]',
  model_override TEXT,
  env_profile TEXT,
  security_profile TEXT NOT NULL DEFAULT 'safe_sandbox',
  network_allowlist_json TEXT NOT NULL DEFAULT '[]',
  allow_edits INTEGER NOT NULL DEFAULT 1,
  auto_approve_adaptive INTEGER NOT NULL DEFAULT 0,
  max_intents INTEGER NOT NULL DEFAULT 12,
  max_parallel_workers INTEGER NOT NULL DEFAULT 2,
  max_steps_per_worker INTEGER NOT NULL DEFAULT 10,
  max_tokens_budget INTEGER,
  max_duration_seconds INTEGER,
  auto_resume INTEGER NOT NULL DEFAULT 1,
  campaign_worktrees_json TEXT NOT NULL DEFAULT '{}',
  planner_summary TEXT NOT NULL DEFAULT '',
  final_report_md TEXT NOT NULL DEFAULT '',
  error_message TEXT,
  total_tokens INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS goal_intents (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  phase INTEGER NOT NULL DEFAULT 1,
  title TEXT NOT NULL,
  objective TEXT NOT NULL,
  anchor TEXT NOT NULL,
  dedup_key TEXT NOT NULL,
  depends_on_json TEXT NOT NULL DEFAULT '[]',
  assigned_asset_id TEXT,
  assigned_asset_name TEXT NOT NULL DEFAULT '',
  assigned_asset_kind TEXT NOT NULL DEFAULT 'coding-cli',
  cli_command TEXT,
  companion_clis_json TEXT NOT NULL DEFAULT '[]',
  run_mode TEXT NOT NULL DEFAULT 'agent',
  target_repo_id TEXT NOT NULL,
  target_repo_name TEXT NOT NULL DEFAULT '',
  allow_edits INTEGER NOT NULL DEFAULT 1,
  is_adaptive INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'proposed',
  acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
  verification_status TEXT NOT NULL DEFAULT 'pending',
  verification_notes TEXT NOT NULL DEFAULT '',
  claimed_at TEXT,
  lease_expires_at TEXT,
  run_id TEXT,
  brain_used TEXT,
  result_summary TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS goal_facts (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL,
  source_intent_id TEXT,
  source_run_id TEXT,
  anchor TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'verified_fact',
  confidence TEXT NOT NULL DEFAULT 'high',
  trust TEXT NOT NULL DEFAULT 'trusted',
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  evidence_ref TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS goal_events (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  data_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS goal_install_requests (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL,
  phase INTEGER NOT NULL DEFAULT 1,
  capability_id TEXT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'cli-engine',
  install_kind TEXT NOT NULL DEFAULT 'builtin_agent',
  vetted INTEGER NOT NULL DEFAULT 1,
  description TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '',
  command_preview TEXT NOT NULL DEFAULT '',
  package_manager TEXT,
  package_name TEXT,
  binary TEXT,
  base_args_json TEXT NOT NULL DEFAULT '[]',
  content_md TEXT,
  network_hosts_json TEXT NOT NULL DEFAULT '[]',
  used_by_intent_ids_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'proposed',
  installed_asset_id TEXT,
  install_output TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_servers (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  transport TEXT NOT NULL DEFAULT 'stdio',
  command_json TEXT NOT NULL DEFAULT '[]',
  url TEXT,
  env_profile TEXT,
  network_allowlist_json TEXT NOT NULL DEFAULT '[]',
  description TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  tools_json TEXT NOT NULL DEFAULT '[]',
  last_synced_at TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_knowledge (
  id TEXT PRIMARY KEY,
  anchor TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'verified_fact',
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  source_campaign_id TEXT,
  source_goal_title TEXT NOT NULL DEFAULT '',
  confidence TEXT NOT NULL DEFAULT 'high',
  tags_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_trials (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  source_type TEXT NOT NULL DEFAULT 'local',
  source_ref TEXT NOT NULL,
  quarantine_path TEXT NOT NULL,
  trust_tier TEXT NOT NULL DEFAULT 'quarantined',
  trust_score INTEGER NOT NULL DEFAULT 50,
  verdict_notes TEXT NOT NULL DEFAULT '',
  static_findings_json TEXT NOT NULL DEFAULT '[]',
  scorecard_json TEXT NOT NULL DEFAULT '{}',
  run_ids_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS security_findings (
  id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  repo_name TEXT NOT NULL DEFAULT 'Workspace',
  tool_name TEXT NOT NULL,
  rule_id TEXT NOT NULL,
  severity TEXT NOT NULL DEFAULT 'medium',
  status TEXT NOT NULL DEFAULT 'open',
  file_path TEXT NOT NULL DEFAULT '',
  start_line INTEGER,
  message TEXT NOT NULL DEFAULT '',
  snippet TEXT NOT NULL DEFAULT '',
  source_run_id TEXT,
  suppression_reason TEXT NOT NULL DEFAULT '',
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS arena_matches (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  target_repo_id TEXT,
  target_path TEXT NOT NULL,
  prompt TEXT NOT NULL,
  security_profile TEXT NOT NULL DEFAULT 'safe_sandbox',
  isolation_mode TEXT NOT NULL DEFAULT 'worktree',
  sandbox_backend TEXT,
  entries_json TEXT NOT NULL DEFAULT '[]',
  winner_run_id TEXT,
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_kind ON assets(kind);
CREATE INDEX IF NOT EXISTS idx_assets_repo ON assets(repo_id);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_schedules_next ON schedules(enabled, next_run_at);
CREATE INDEX IF NOT EXISTS idx_templates_updated ON templates(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_goals_updated ON goal_campaigns(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_goal_intents_campaign ON goal_intents(campaign_id, seq);
CREATE INDEX IF NOT EXISTS idx_trials_updated ON agent_trials(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_findings_sev_status ON security_findings(status, severity);
CREATE INDEX IF NOT EXISTS idx_arena_updated ON arena_matches(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_goal_facts_campaign ON goal_facts(campaign_id, anchor);
CREATE INDEX IF NOT EXISTS idx_goal_events_campaign ON goal_events(campaign_id, seq);
CREATE INDEX IF NOT EXISTS idx_goal_installs_campaign ON goal_install_requests(campaign_id, created_at);
CREATE INDEX IF NOT EXISTS idx_workspace_knowledge_anchor ON workspace_knowledge(anchor, updated_at DESC);
"""


# Ordered, idempotent schema migrations (version, name, list of (table, column, sql_type_def))
MIGRATIONS: list[tuple[int, str, list[tuple[str, str, str]]]] = [
    (
        1,
        "legacy_schedules_and_runs_columns",
        [
            ("schedules", "auto_approve", "INTEGER NOT NULL DEFAULT 0"),
            ("schedules", "template_id", "TEXT"),
            ("runs", "session_id", "TEXT"),
            ("runs", "turn_count", "INTEGER NOT NULL DEFAULT 1"),
            ("runs", "awaiting_input_prompt", "TEXT"),
            ("runs", "total_tokens", "INTEGER"),
            ("runs", "total_cost_usd", "REAL"),
            ("runs", "security_profile", "TEXT NOT NULL DEFAULT 'monitored'"),
            ("runs", "network_policy", "TEXT"),
            ("runs", "sandbox_backend", "TEXT"),
            ("runs", "security_alerts_count", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "blocked_actions_count", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "run_mode", "TEXT NOT NULL DEFAULT 'direct'"),
            ("runs", "brain_id", "TEXT"),
            ("runs", "cli_command", "TEXT"),
        ],
    ),
    (
        2,
        "goal_phases_history_trust_and_vetted_installs",
        [
            ("goal_campaigns", "phase", "INTEGER NOT NULL DEFAULT 1"),
            ("goal_campaigns", "parent_campaign_id", "TEXT"),
            ("goal_campaigns", "goal_history_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("goal_campaigns", "snapshot_path", "TEXT"),
            ("goal_intents", "phase", "INTEGER NOT NULL DEFAULT 1"),
            ("goal_facts", "trust", "TEXT NOT NULL DEFAULT 'trusted'"),
            ("goal_install_requests", "vetted", "INTEGER NOT NULL DEFAULT 1"),
        ],
    ),
    (
        3,
        "goal_budgets_auto_resume_verifier_and_leases",
        [
            ("goal_campaigns", "max_tokens_budget", "INTEGER"),
            ("goal_campaigns", "max_duration_seconds", "INTEGER"),
            ("goal_campaigns", "auto_resume", "INTEGER NOT NULL DEFAULT 1"),
            ("goal_intents", "acceptance_criteria_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("goal_intents", "verification_status", "TEXT NOT NULL DEFAULT 'pending'"),
            ("goal_intents", "verification_notes", "TEXT NOT NULL DEFAULT ''"),
            ("goal_intents", "claimed_at", "TEXT"),
            ("goal_intents", "lease_expires_at", "TEXT"),
        ],
    ),
    (
        4,
        "template_agent_bundles_brain_sandbox_mandate",
        [
            ("templates", "brain_id", "TEXT"),
            ("templates", "security_profile", "TEXT NOT NULL DEFAULT 'safe_sandbox'"),
            ("templates", "sandbox_backend", "TEXT NOT NULL DEFAULT 'auto'"),
            ("templates", "mandate_json", "TEXT"),
        ],
    ),
]


class HubDatabase:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    async def _ensure_column(self, table: str, column: str, col_def: str) -> None:
        cur = await self.conn.execute(f"PRAGMA table_info({table})")
        cols = {r["name"] for r in await cur.fetchall()}
        if column not in cols:
            await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")

    async def _apply_migrations(self) -> None:
        from datetime import UTC, datetime

        cur = await self.conn.execute("SELECT version FROM schema_migrations")
        applied = {int(r["version"]) for r in await cur.fetchall()}
        now_iso = datetime.now(UTC).isoformat()
        for version, name, columns in MIGRATIONS:
            if version in applied:
                continue
            for table, col, col_def in columns:
                await self._ensure_column(table, col, col_def)
            await self.conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, now_iso),
            )
        await self.conn.commit()

    async def get_schema_version(self) -> int:
        cur = await self.conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations")
        r = await cur.fetchone()
        return int(r["v"]) if r else 0

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        await self._apply_migrations()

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
        keys = set(r.keys())
        raw_mandate = r["mandate_json"] if "mandate_json" in keys else None
        mandate_obj = None
        if raw_mandate:
            try:
                mandate_obj = json.loads(raw_mandate)
            except Exception:
                mandate_obj = None
        return TemplateRecord(
            id=r["id"],
            name=r["name"],
            description=r["description"],
            asset_id=r["asset_id"],
            adapter=r["adapter"],
            runner_cli=r["runner_cli"],
            brain_id=r["brain_id"] if "brain_id" in keys else None,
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
            security_profile=(r["security_profile"] if "security_profile" in keys and r["security_profile"] else "safe_sandbox"),
            sandbox_backend=(r["sandbox_backend"] if "sandbox_backend" in keys and r["sandbox_backend"] else "auto"),
            mandate=mandate_obj,
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def create_template(self, tpl: TemplateRecord) -> None:
        await self.conn.execute(
            """
            INSERT INTO templates (
              id, name, description, asset_id, adapter, runner_cli, brain_id,
              target_repo_id, target_path, prompt, inputs_json, ephemeral_asset_ids_json,
              isolation_mode, exec_mode, env_profile, load_target_dotenv, auto_approve,
              security_profile, sandbox_backend, mandate_json,
              created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tpl.id,
                tpl.name,
                tpl.description,
                tpl.asset_id,
                tpl.adapter,
                tpl.runner_cli,
                tpl.brain_id,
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
                tpl.security_profile,
                tpl.sandbox_backend,
                json.dumps(tpl.mandate) if tpl.mandate is not None else None,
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
            "brain_id": "brain_id",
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
            "security_profile": "security_profile",
            "sandbox_backend": "sandbox_backend",
            "mandate": "mandate_json",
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
            elif key == "mandate":
                val = json.dumps(val) if val is not None else None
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

    # ------------------------------------------------------------------
    # Goal Campaigns, Dual-Graph Intents, Facts & Timeline Events
    # ------------------------------------------------------------------

    def _row_to_goal(
        self,
        r: aiosqlite.Row,
        *,
        intents_total: int = 0,
        intents_completed: int = 0,
        facts_count: int = 0,
    ) -> GoalCampaignRecord:
        return GoalCampaignRecord(
            id=r["id"],
            title=r["title"],
            goal_prompt=r["goal_prompt"],
            status=r["status"],
            phase=int(r["phase"] or 1) if "phase" in r.keys() else 1,
            parent_campaign_id=r["parent_campaign_id"] if "parent_campaign_id" in r.keys() else None,
            goal_history=json.loads(r["goal_history_json"] or "[]") if "goal_history_json" in r.keys() else [],
            snapshot_path=r["snapshot_path"] if "snapshot_path" in r.keys() else None,
            target_repo_ids=json.loads(r["target_repo_ids_json"] or "[]"),
            allowed_asset_kinds=json.loads(r["allowed_asset_kinds_json"] or "[]"),
            brain_pool=json.loads(r["brain_pool_json"] or "[]"),
            model_override=r["model_override"],
            env_profile=r["env_profile"],
            security_profile=r["security_profile"] or "safe_sandbox",
            network_allowlist=json.loads(r["network_allowlist_json"] or "[]"),
            allow_edits=bool(r["allow_edits"]),
            auto_approve_adaptive=bool(r["auto_approve_adaptive"]),
            max_intents=int(r["max_intents"]),
            max_parallel_workers=int(r["max_parallel_workers"]),
            max_steps_per_worker=int(r["max_steps_per_worker"]),
            max_tokens_budget=r["max_tokens_budget"] if "max_tokens_budget" in r.keys() else None,
            max_duration_seconds=r["max_duration_seconds"] if "max_duration_seconds" in r.keys() else None,
            auto_resume=bool(r["auto_resume"]) if "auto_resume" in r.keys() else True,
            campaign_worktrees=json.loads(r["campaign_worktrees_json"] or "{}"),
            planner_summary=r["planner_summary"] or "",
            final_report_md=r["final_report_md"] or "",
            error_message=r["error_message"],
            total_tokens=int(r["total_tokens"] or 0),
            intents_total=intents_total,
            intents_completed=intents_completed,
            facts_count=facts_count,
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            finished_at=r["finished_at"],
        )

    def _row_to_intent(self, r: aiosqlite.Row) -> GoalIntentRecord:
        return GoalIntentRecord(
            id=r["id"],
            campaign_id=r["campaign_id"],
            seq=int(r["seq"]),
            phase=int(r["phase"] or 1) if "phase" in r.keys() else 1,
            title=r["title"],
            objective=r["objective"],
            anchor=r["anchor"],
            dedup_key=r["dedup_key"],
            depends_on=json.loads(r["depends_on_json"] or "[]"),
            assigned_asset_id=r["assigned_asset_id"],
            assigned_asset_name=r["assigned_asset_name"] or "",
            assigned_asset_kind=r["assigned_asset_kind"] or "coding-cli",
            cli_command=r["cli_command"],
            companion_clis=json.loads(r["companion_clis_json"] or "[]"),
            run_mode=r["run_mode"] or "agent",
            target_repo_id=r["target_repo_id"] or None,
            target_repo_name=r["target_repo_name"] or "",
            allow_edits=bool(r["allow_edits"]),
            is_adaptive=bool(r["is_adaptive"]),
            status=r["status"],
            acceptance_criteria=json.loads(r["acceptance_criteria_json"] or "[]")
            if "acceptance_criteria_json" in r.keys()
            else [],
            verification_status=(r["verification_status"] or "pending")
            if "verification_status" in r.keys()
            else "pending",
            verification_notes=(r["verification_notes"] or "") if "verification_notes" in r.keys() else "",
            claimed_at=r["claimed_at"] if "claimed_at" in r.keys() else None,
            lease_expires_at=r["lease_expires_at"] if "lease_expires_at" in r.keys() else None,
            run_id=r["run_id"],
            brain_used=r["brain_used"],
            result_summary=r["result_summary"] or "",
            created_at=r["created_at"],
            finished_at=r["finished_at"],
        )

    def _row_to_fact(self, r: aiosqlite.Row) -> GoalFactRecord:
        return GoalFactRecord(
            id=r["id"],
            campaign_id=r["campaign_id"],
            source_intent_id=r["source_intent_id"],
            source_run_id=r["source_run_id"],
            anchor=r["anchor"],
            kind=r["kind"],
            confidence=r["confidence"] or "high",
            trust=(r["trust"] or "trusted") if "trust" in r.keys() else "trusted",
            title=r["title"],
            detail=r["detail"] or "",
            evidence_ref=r["evidence_ref"],
            created_at=r["created_at"],
        )

    def _row_to_goal_event(self, r: aiosqlite.Row) -> GoalEventRecord:
        return GoalEventRecord(
            id=r["id"],
            campaign_id=r["campaign_id"],
            seq=int(r["seq"]),
            ts=r["ts"],
            kind=r["kind"],
            title=r["title"],
            detail=r["detail"] or "",
            data=json.loads(r["data_json"] or "{}"),
        )

    async def create_goal(self, g: GoalCampaignRecord) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO goal_campaigns (
                  id, title, goal_prompt, status, phase, parent_campaign_id, goal_history_json, snapshot_path,
                  target_repo_ids_json, allowed_asset_kinds_json,
                  brain_pool_json, model_override, env_profile, security_profile, network_allowlist_json,
                  allow_edits, auto_approve_adaptive, max_intents, max_parallel_workers,
                  max_steps_per_worker, max_tokens_budget, max_duration_seconds, auto_resume,
                  campaign_worktrees_json, planner_summary, final_report_md,
                  error_message, total_tokens, created_at, updated_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    g.id,
                    g.title,
                    g.goal_prompt,
                    g.status,
                    g.phase,
                    g.parent_campaign_id,
                    json.dumps(g.goal_history),
                    g.snapshot_path,
                    json.dumps(g.target_repo_ids),
                    json.dumps(g.allowed_asset_kinds),
                    json.dumps(g.brain_pool),
                    g.model_override,
                    g.env_profile,
                    g.security_profile,
                    json.dumps(g.network_allowlist),
                    int(g.allow_edits),
                    int(g.auto_approve_adaptive),
                    g.max_intents,
                    g.max_parallel_workers,
                    g.max_steps_per_worker,
                    g.max_tokens_budget,
                    g.max_duration_seconds,
                    int(g.auto_resume),
                    json.dumps(g.campaign_worktrees),
                    g.planner_summary,
                    g.final_report_md,
                    g.error_message,
                    g.total_tokens,
                    g.created_at,
                    g.updated_at,
                    g.finished_at,
                ),
            )
            await self.conn.commit()

    async def _goal_counts(self, campaign_id: str) -> tuple[int, int, int]:
        c1 = await self.conn.execute(
            "SELECT COUNT(*) AS tot, SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS done "
            "FROM goal_intents WHERE campaign_id = ? "
            "AND NOT (status = 'skipped' AND COALESCE(result_summary, '') = '')",
            (campaign_id,),
        )
        r1 = await c1.fetchone()
        c2 = await self.conn.execute("SELECT COUNT(*) AS cnt FROM goal_facts WHERE campaign_id = ?", (campaign_id,))
        r2 = await c2.fetchone()
        tot = int(r1["tot"] or 0) if r1 else 0
        done = int(r1["done"] or 0) if r1 else 0
        facts = int(r2["cnt"] or 0) if r2 else 0
        return tot, done, facts

    async def list_goals(self, limit: int = 100) -> list[GoalCampaignRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM goal_campaigns ORDER BY updated_at DESC LIMIT ?", (limit,)
        )
        rows = await cur.fetchall()
        out: list[GoalCampaignRecord] = []
        for r in rows:
            tot, done, facts = await self._goal_counts(r["id"])
            out.append(self._row_to_goal(r, intents_total=tot, intents_completed=done, facts_count=facts))
        return out

    async def get_goal(self, campaign_id: str) -> GoalCampaignRecord | None:
        cur = await self.conn.execute("SELECT * FROM goal_campaigns WHERE id = ?", (campaign_id,))
        r = await cur.fetchone()
        if r is None:
            return None
        tot, done, facts = await self._goal_counts(campaign_id)
        return self._row_to_goal(r, intents_total=tot, intents_completed=done, facts_count=facts)

    async def update_goal(self, campaign_id: str, **fields: Any) -> GoalCampaignRecord | None:
        col_map = {
            "title": "title",
            "goal_prompt": "goal_prompt",
            "status": "status",
            "phase": "phase",
            "goal_history": "goal_history_json",
            "snapshot_path": "snapshot_path",
            "brain_pool": "brain_pool_json",
            "network_allowlist": "network_allowlist_json",
            "security_profile": "security_profile",
            "allow_edits": "allow_edits",
            "auto_approve_adaptive": "auto_approve_adaptive",
            "max_intents": "max_intents",
            "max_tokens_budget": "max_tokens_budget",
            "max_duration_seconds": "max_duration_seconds",
            "auto_resume": "auto_resume",
            "campaign_worktrees": "campaign_worktrees_json",
            "planner_summary": "planner_summary",
            "final_report_md": "final_report_md",
            "error_message": "error_message",
            "total_tokens": "total_tokens",
            "updated_at": "updated_at",
            "finished_at": "finished_at",
        }
        updates: list[str] = []
        params: list[Any] = []
        for key, val in fields.items():
            if key not in col_map:
                continue
            col = col_map[key]
            if key in ("brain_pool", "campaign_worktrees", "goal_history", "network_allowlist"):
                val = json.dumps(val)
            elif key in ("auto_approve_adaptive", "allow_edits", "auto_resume"):
                val = int(bool(val))
            updates.append(f"{col} = ?")
            params.append(val)
        if not updates:
            return await self.get_goal(campaign_id)
        params.append(campaign_id)
        async with self._write_lock:
            await self.conn.execute(f"UPDATE goal_campaigns SET {', '.join(updates)} WHERE id = ?", params)
            await self.conn.commit()
        return await self.get_goal(campaign_id)

    async def delete_goal(self, campaign_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute("DELETE FROM goal_install_requests WHERE campaign_id = ?", (campaign_id,))
            await self.conn.execute("DELETE FROM goal_events WHERE campaign_id = ?", (campaign_id,))
            await self.conn.execute("DELETE FROM goal_facts WHERE campaign_id = ?", (campaign_id,))
            await self.conn.execute("DELETE FROM goal_intents WHERE campaign_id = ?", (campaign_id,))
            await self.conn.execute("DELETE FROM goal_campaigns WHERE id = ?", (campaign_id,))
            await self.conn.commit()

    async def add_goal_intent(self, intent: GoalIntentRecord) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO goal_intents (
                  id, campaign_id, seq, phase, title, objective, anchor, dedup_key, depends_on_json,
                  assigned_asset_id, assigned_asset_name, assigned_asset_kind, cli_command,
                  companion_clis_json, run_mode, target_repo_id, target_repo_name,
                  allow_edits, is_adaptive, status, acceptance_criteria_json,
                  verification_status, verification_notes, claimed_at, lease_expires_at,
                  run_id, brain_used, result_summary,
                  created_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    intent.id,
                    intent.campaign_id,
                    intent.seq,
                    intent.phase,
                    intent.title,
                    intent.objective,
                    intent.anchor,
                    intent.dedup_key,
                    json.dumps(intent.depends_on),
                    intent.assigned_asset_id,
                    intent.assigned_asset_name,
                    intent.assigned_asset_kind,
                    intent.cli_command,
                    json.dumps(intent.companion_clis),
                    intent.run_mode,
                    intent.target_repo_id or "",
                    intent.target_repo_name,
                    int(intent.allow_edits),
                    int(intent.is_adaptive),
                    intent.status,
                    json.dumps(intent.acceptance_criteria),
                    intent.verification_status,
                    intent.verification_notes,
                    intent.claimed_at,
                    intent.lease_expires_at,
                    intent.run_id,
                    intent.brain_used,
                    intent.result_summary,
                    intent.created_at,
                    intent.finished_at,
                ),
            )
            await self.conn.commit()

    async def list_goal_intents(self, campaign_id: str) -> list[GoalIntentRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM goal_intents WHERE campaign_id = ? ORDER BY seq ASC", (campaign_id,)
        )
        return [self._row_to_intent(r) for r in await cur.fetchall()]

    async def get_goal_intent(self, intent_id: str) -> GoalIntentRecord | None:
        cur = await self.conn.execute("SELECT * FROM goal_intents WHERE id = ?", (intent_id,))
        r = await cur.fetchone()
        return self._row_to_intent(r) if r is not None else None

    async def update_goal_intent(self, intent_id: str, **fields: Any) -> GoalIntentRecord | None:
        col_map = {
            "title": "title",
            "objective": "objective",
            "status": "status",
            "allow_edits": "allow_edits",
            "assigned_asset_id": "assigned_asset_id",
            "assigned_asset_name": "assigned_asset_name",
            "assigned_asset_kind": "assigned_asset_kind",
            "run_mode": "run_mode",
            "acceptance_criteria": "acceptance_criteria_json",
            "verification_status": "verification_status",
            "verification_notes": "verification_notes",
            "claimed_at": "claimed_at",
            "lease_expires_at": "lease_expires_at",
            "run_id": "run_id",
            "brain_used": "brain_used",
            "result_summary": "result_summary",
            "finished_at": "finished_at",
        }
        updates: list[str] = []
        params: list[Any] = []
        for key, val in fields.items():
            if key not in col_map:
                continue
            col = col_map[key]
            if key == "allow_edits":
                val = int(bool(val))
            elif key == "acceptance_criteria":
                val = json.dumps(val)
            updates.append(f"{col} = ?")
            params.append(val)
        if not updates:
            return await self.get_goal_intent(intent_id)
        params.append(intent_id)
        async with self._write_lock:
            await self.conn.execute(f"UPDATE goal_intents SET {', '.join(updates)} WHERE id = ?", params)
            await self.conn.commit()
        return await self.get_goal_intent(intent_id)

    async def delete_proposed_intents(self, campaign_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "DELETE FROM goal_intents WHERE campaign_id = ? AND status = 'proposed'",
                (campaign_id,),
            )
            await self.conn.commit()

    async def add_goal_fact(self, fact: GoalFactRecord) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO goal_facts (
                  id, campaign_id, source_intent_id, source_run_id, anchor, kind,
                  confidence, trust, title, detail, evidence_ref, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact.id,
                    fact.campaign_id,
                    fact.source_intent_id,
                    fact.source_run_id,
                    fact.anchor,
                    fact.kind,
                    fact.confidence,
                    fact.trust,
                    fact.title,
                    fact.detail,
                    fact.evidence_ref,
                    fact.created_at,
                ),
            )
            await self.conn.commit()

    async def list_goal_facts(self, campaign_id: str) -> list[GoalFactRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM goal_facts WHERE campaign_id = ? ORDER BY created_at ASC", (campaign_id,)
        )
        return [self._row_to_fact(r) for r in await cur.fetchall()]

    async def add_goal_event(self, ev: GoalEventRecord) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO goal_events (id, campaign_id, seq, ts, kind, title, detail, data_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev.id,
                    ev.campaign_id,
                    ev.seq,
                    ev.ts,
                    ev.kind,
                    ev.title,
                    ev.detail,
                    json.dumps(ev.data),
                ),
            )
            await self.conn.commit()

    async def list_goal_events(self, campaign_id: str) -> list[GoalEventRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM goal_events WHERE campaign_id = ? ORDER BY seq ASC", (campaign_id,)
        )
        return [self._row_to_goal_event(r) for r in await cur.fetchall()]

    def _row_to_install_req(self, r: aiosqlite.Row) -> GoalInstallRequestRecord:
        return GoalInstallRequestRecord(
            id=r["id"],
            campaign_id=r["campaign_id"],
            phase=int(r["phase"] or 1),
            capability_id=r["capability_id"],
            name=r["name"],
            kind=r["kind"] or "cli-engine",
            install_kind=r["install_kind"] or "builtin_agent",
            vetted=bool(r["vetted"]) if "vetted" in r.keys() else True,
            description=r["description"] or "",
            reason=r["reason"] or "",
            command_preview=r["command_preview"] or "",
            package_manager=r["package_manager"],
            package_name=r["package_name"],
            binary=r["binary"],
            base_args=json.loads(r["base_args_json"] or "[]"),
            content_md=r["content_md"],
            network_hosts=json.loads(r["network_hosts_json"] or "[]"),
            used_by_intent_ids=json.loads(r["used_by_intent_ids_json"] or "[]"),
            status=r["status"] or "proposed",
            installed_asset_id=r["installed_asset_id"],
            install_output=r["install_output"] or "",
            created_at=r["created_at"],
            resolved_at=r["resolved_at"],
        )

    async def add_goal_install_request(self, req: GoalInstallRequestRecord) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO goal_install_requests (
                  id, campaign_id, phase, capability_id, name, kind, install_kind, vetted, description,
                  reason, command_preview, package_manager, package_name, binary, base_args_json,
                  content_md, network_hosts_json, used_by_intent_ids_json, status,
                  installed_asset_id, install_output, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    req.id,
                    req.campaign_id,
                    req.phase,
                    req.capability_id,
                    req.name,
                    req.kind,
                    req.install_kind,
                    int(req.vetted),
                    req.description,
                    req.reason,
                    req.command_preview,
                    req.package_manager,
                    req.package_name,
                    req.binary,
                    json.dumps(req.base_args),
                    req.content_md,
                    json.dumps(req.network_hosts),
                    json.dumps(req.used_by_intent_ids),
                    req.status,
                    req.installed_asset_id,
                    req.install_output,
                    req.created_at,
                    req.resolved_at,
                ),
            )
            await self.conn.commit()

    async def list_goal_install_requests(self, campaign_id: str) -> list[GoalInstallRequestRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM goal_install_requests WHERE campaign_id = ? ORDER BY created_at ASC",
            (campaign_id,),
        )
        return [self._row_to_install_req(r) for r in await cur.fetchall()]

    async def get_goal_install_request(self, install_id: str) -> GoalInstallRequestRecord | None:
        cur = await self.conn.execute("SELECT * FROM goal_install_requests WHERE id = ?", (install_id,))
        r = await cur.fetchone()
        return self._row_to_install_req(r) if r is not None else None

    async def update_goal_install_request(
        self, install_id: str, **fields: Any
    ) -> GoalInstallRequestRecord | None:
        col_map = {
            "status": "status",
            "installed_asset_id": "installed_asset_id",
            "install_output": "install_output",
            "used_by_intent_ids": "used_by_intent_ids_json",
            "resolved_at": "resolved_at",
        }
        updates: list[str] = []
        params: list[Any] = []
        for key, val in fields.items():
            if key not in col_map:
                continue
            col = col_map[key]
            if key == "used_by_intent_ids":
                val = json.dumps(val)
            updates.append(f"{col} = ?")
            params.append(val)
        if not updates:
            return await self.get_goal_install_request(install_id)
        params.append(install_id)
        async with self._write_lock:
            await self.conn.execute(
                f"UPDATE goal_install_requests SET {', '.join(updates)} WHERE id = ?", params
            )
            await self.conn.commit()
        return await self.get_goal_install_request(install_id)

    async def delete_proposed_install_requests(self, campaign_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "DELETE FROM goal_install_requests WHERE campaign_id = ? AND status = 'proposed'",
                (campaign_id,),
            )
            await self.conn.commit()

    # ------------------------------------------------------------------
    # MCP Servers Registry
    # ------------------------------------------------------------------
    def _row_to_mcp_server(self, r: aiosqlite.Row) -> McpServerRecord:
        return McpServerRecord(
            id=r["id"],
            name=r["name"],
            transport=r["transport"] or "stdio",
            command=json.loads(r["command_json"] or "[]"),
            url=r["url"],
            env_profile=r["env_profile"],
            network_allowlist=json.loads(r["network_allowlist_json"] or "[]"),
            description=r["description"] or "",
            enabled=bool(r["enabled"]),
            tools=json.loads(r["tools_json"] or "[]"),
            last_synced_at=r["last_synced_at"],
            last_error=r["last_error"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def upsert_mcp_server(self, srv: McpServerRecord) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT OR REPLACE INTO mcp_servers (
                  id, name, transport, command_json, url, env_profile, network_allowlist_json,
                  description, enabled, tools_json, last_synced_at, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    srv.id,
                    srv.name,
                    srv.transport,
                    json.dumps(srv.command),
                    srv.url,
                    srv.env_profile,
                    json.dumps(srv.network_allowlist),
                    srv.description,
                    int(srv.enabled),
                    json.dumps(srv.tools),
                    srv.last_synced_at,
                    srv.last_error,
                    srv.created_at,
                    srv.updated_at,
                ),
            )
            await self.conn.commit()

    async def list_mcp_servers(self) -> list[McpServerRecord]:
        cur = await self.conn.execute("SELECT * FROM mcp_servers ORDER BY name ASC")
        return [self._row_to_mcp_server(r) for r in await cur.fetchall()]

    async def get_mcp_server(self, server_id: str) -> McpServerRecord | None:
        cur = await self.conn.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,))
        r = await cur.fetchone()
        return self._row_to_mcp_server(r) if r is not None else None

    async def delete_mcp_server(self, server_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute("DELETE FROM mcp_servers WHERE id = ?", (server_id,))
            await self.conn.commit()

    # ------------------------------------------------------------------
    # Workspace Knowledge Store (cross-goal verified memory)
    # ------------------------------------------------------------------
    def _row_to_knowledge(self, r: aiosqlite.Row) -> WorkspaceKnowledgeRecord:
        return WorkspaceKnowledgeRecord(
            id=r["id"],
            anchor=r["anchor"],
            kind=r["kind"] or "verified_fact",
            title=r["title"],
            detail=r["detail"] or "",
            source_campaign_id=r["source_campaign_id"],
            source_goal_title=r["source_goal_title"] or "",
            confidence=r["confidence"] or "high",
            tags=json.loads(r["tags_json"] or "[]"),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def upsert_workspace_knowledge(self, item: WorkspaceKnowledgeRecord) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT OR REPLACE INTO workspace_knowledge (
                  id, anchor, kind, title, detail, source_campaign_id, source_goal_title,
                  confidence, tags_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.anchor,
                    item.kind,
                    item.title,
                    item.detail,
                    item.source_campaign_id,
                    item.source_goal_title,
                    item.confidence,
                    json.dumps(item.tags),
                    item.created_at,
                    item.updated_at,
                ),
            )
            await self.conn.commit()

    async def list_workspace_knowledge(
        self, query: str | None = None, limit: int = 50
    ) -> list[WorkspaceKnowledgeRecord]:
        if query and query.strip():
            like = f"%{query.strip().lower()}%"
            cur = await self.conn.execute(
                """
                SELECT * FROM workspace_knowledge
                WHERE LOWER(title) LIKE ? OR LOWER(detail) LIKE ? OR LOWER(anchor) LIKE ? OR LOWER(tags_json) LIKE ?
                ORDER BY updated_at DESC LIMIT ?
                """,
                (like, like, like, like, limit),
            )
        else:
            cur = await self.conn.execute(
                "SELECT * FROM workspace_knowledge ORDER BY updated_at DESC LIMIT ?", (limit,)
            )
        return [self._row_to_knowledge(r) for r in await cur.fetchall()]

    async def delete_workspace_knowledge(self, item_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute("DELETE FROM workspace_knowledge WHERE id = ?", (item_id,))
            await self.conn.commit()

    # ------------------------------------------------------------------
    # Agent Quarantine Trials (Phase B)
    # ------------------------------------------------------------------
    def _row_to_trial(self, r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "name": r["name"],
            "source_type": r["source_type"],
            "source_ref": r["source_ref"],
            "quarantine_path": r["quarantine_path"],
            "trust_tier": r["trust_tier"],
            "trust_score": int(r["trust_score"]),
            "verdict_notes": r["verdict_notes"] or "",
            "static_findings": json.loads(r["static_findings_json"] or "[]"),
            "scorecard": json.loads(r["scorecard_json"] or "{}"),
            "run_ids": json.loads(r["run_ids_json"] or "[]"),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    async def upsert_agent_trial(self, trial: dict[str, Any]) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT OR REPLACE INTO agent_trials (
                  id, name, source_type, source_ref, quarantine_path, trust_tier, trust_score,
                  verdict_notes, static_findings_json, scorecard_json, run_ids_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trial["id"],
                    trial["name"],
                    trial.get("source_type", "local"),
                    trial["source_ref"],
                    trial["quarantine_path"],
                    trial.get("trust_tier", "quarantined"),
                    int(trial.get("trust_score", 50)),
                    trial.get("verdict_notes", ""),
                    json.dumps(trial.get("static_findings", [])),
                    json.dumps(trial.get("scorecard", {})),
                    json.dumps(trial.get("run_ids", [])),
                    trial["created_at"],
                    trial["updated_at"],
                ),
            )
            await self.conn.commit()

    async def list_agent_trials(self, limit: int = 100) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM agent_trials ORDER BY updated_at DESC LIMIT ?", (limit,)
        )
        return [self._row_to_trial(r) for r in await cur.fetchall()]

    async def get_agent_trial(self, trial_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM agent_trials WHERE id = ?", (trial_id,))
        row = await cur.fetchone()
        return self._row_to_trial(row) if row else None

    async def delete_agent_trial(self, trial_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute("DELETE FROM agent_trials WHERE id = ?", (trial_id,))
            await self.conn.commit()

    # ------------------------------------------------------------------
    # Unified SARIF Security Findings Hub (Phase C)
    # ------------------------------------------------------------------
    def _row_to_finding(self, r: aiosqlite.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "fingerprint": r["fingerprint"],
            "repo_name": r["repo_name"],
            "tool_name": r["tool_name"],
            "rule_id": r["rule_id"],
            "severity": r["severity"],
            "status": r["status"],
            "file_path": r["file_path"],
            "start_line": r["start_line"],
            "message": r["message"],
            "snippet": r["snippet"],
            "source_run_id": r["source_run_id"],
            "suppression_reason": r["suppression_reason"] or "",
            "first_seen_at": r["first_seen_at"],
            "last_seen_at": r["last_seen_at"],
        }

    async def upsert_security_finding(self, finding: dict[str, Any]) -> dict[str, Any]:
        """Deduplicate by `fingerprint`: preserve existing `suppressed` status while updating last_seen_at."""
        async with self._write_lock:
            cur = await self.conn.execute(
                "SELECT * FROM security_findings WHERE fingerprint = ?", (finding["fingerprint"],)
            )
            existing = await cur.fetchone()
            if existing is not None:
                keep_status = existing["status"] if existing["status"] == "suppressed" else finding.get("status", "open")
                await self.conn.execute(
                    """
                    UPDATE security_findings
                    SET severity = ?, status = ?, message = ?, snippet = ?, source_run_id = ?, last_seen_at = ?
                    WHERE fingerprint = ?
                    """,
                    (
                        finding["severity"],
                        keep_status,
                        finding["message"],
                        finding.get("snippet", ""),
                        finding.get("source_run_id"),
                        finding["last_seen_at"],
                        finding["fingerprint"],
                    ),
                )
                await self.conn.commit()
                cur2 = await self.conn.execute(
                    "SELECT * FROM security_findings WHERE fingerprint = ?", (finding["fingerprint"],)
                )
                row2 = await cur2.fetchone()
                assert row2 is not None
                return self._row_to_finding(row2)

            await self.conn.execute(
                """
                INSERT INTO security_findings (
                  id, fingerprint, repo_name, tool_name, rule_id, severity, status,
                  file_path, start_line, message, snippet, source_run_id, suppression_reason,
                  first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    finding["id"],
                    finding["fingerprint"],
                    finding.get("repo_name", "Workspace"),
                    finding["tool_name"],
                    finding["rule_id"],
                    finding.get("severity", "medium"),
                    finding.get("status", "open"),
                    finding.get("file_path", ""),
                    finding.get("start_line"),
                    finding.get("message", ""),
                    finding.get("snippet", ""),
                    finding.get("source_run_id"),
                    finding.get("suppression_reason", ""),
                    finding["first_seen_at"],
                    finding["last_seen_at"],
                ),
            )
            await self.conn.commit()
            return finding

    async def list_security_findings(
        self,
        *,
        status: str | None = None,
        severity: str | None = None,
        repo_name: str | None = None,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if severity and severity != "all":
            clauses.append("severity = ?")
            params.append(severity)
        if repo_name:
            clauses.append("repo_name = ?")
            params.append(repo_name)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        cur = await self.conn.execute(
            f"""
            SELECT * FROM security_findings {where}
            ORDER BY
              CASE severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 WHEN 'low' THEN 4 ELSE 5 END,
              last_seen_at DESC
            LIMIT ?
            """,
            params,
        )
        return [self._row_to_finding(r) for r in await cur.fetchall()]

    async def get_security_finding(self, finding_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM security_findings WHERE id = ?", (finding_id,))
        row = await cur.fetchone()
        return self._row_to_finding(row) if row else None

    async def update_security_finding_status(
        self, finding_id: str, *, status: str, suppression_reason: str = ""
    ) -> dict[str, Any] | None:
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE security_findings SET status = ?, suppression_reason = ? WHERE id = ?",
                (status, suppression_reason, finding_id),
            )
            await self.conn.commit()
        return await self.get_security_finding(finding_id)

    # ---- Multi-Agent A/B Arena Matches ----

    @staticmethod
    def _row_to_arena_match(row: aiosqlite.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "target_repo_id": row["target_repo_id"],
            "target_path": row["target_path"],
            "prompt": row["prompt"],
            "security_profile": row["security_profile"],
            "isolation_mode": row["isolation_mode"],
            "sandbox_backend": row["sandbox_backend"],
            "entries": json.loads(row["entries_json"] or "[]"),
            "winner_run_id": row["winner_run_id"],
            "notes": row["notes"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    async def upsert_arena_match(self, match: dict[str, Any]) -> None:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO arena_matches (
                  id, title, target_repo_id, target_path, prompt, security_profile,
                  isolation_mode, sandbox_backend, entries_json, winner_run_id,
                  notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  title=excluded.title,
                  entries_json=excluded.entries_json,
                  winner_run_id=excluded.winner_run_id,
                  notes=excluded.notes,
                  updated_at=excluded.updated_at
                """,
                (
                    match["id"],
                    match["title"],
                    match.get("target_repo_id"),
                    match["target_path"],
                    match["prompt"],
                    match.get("security_profile", "safe_sandbox"),
                    match.get("isolation_mode", "worktree"),
                    match.get("sandbox_backend"),
                    json.dumps(match.get("entries", [])),
                    match.get("winner_run_id"),
                    match.get("notes", ""),
                    match["created_at"],
                    match["updated_at"],
                ),
            )
            await self.conn.commit()

    async def list_arena_matches(self, limit: int = 50) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM arena_matches ORDER BY updated_at DESC LIMIT ?", (limit,)
        )
        return [self._row_to_arena_match(r) for r in await cur.fetchall()]

    async def get_arena_match(self, match_id: str) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM arena_matches WHERE id = ?", (match_id,))
        row = await cur.fetchone()
        return self._row_to_arena_match(row) if row else None

    async def delete_arena_match(self, match_id: str) -> None:
        async with self._write_lock:
            await self.conn.execute("DELETE FROM arena_matches WHERE id = ?", (match_id,))
            await self.conn.commit()
