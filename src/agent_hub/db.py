from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite

from agent_hub.models import (
    AssetInfo,
    AssetLinkInfo,
    ControlPlaneActionRecord,
    ControlPlaneAgentRecord,
    ControlPlaneGoalRecord,
    ControlPlaneQuotaPolicyRecord,
    ControlPlaneStateRecord,
    CoverageRecord,
    EvalRunRecord,
    EvalSuiteRecord,
    EvolutionProposalRecord,
    GoalCampaignRecord,
    GoalEventRecord,
    GoalFactRecord,
    GoalInstallRequestRecord,
    GoalIntentRecord,
    GoalPlaybookRecord,
    GoalPlaybookStage,
    InventoryComponentRecord,
    InventorySubjectKind,
    InventorySummaryResponse,
    InventoryTagRecord,
    LearningEpisodeRecord,
    LearningMemoryRecord,
    McpServerRecord,
    RepoInfo,
    RoutingStatRecord,
    RunRecord,
    ScheduleRecord,
    TemplateRecord,
    WorkLeaseRecord,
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
  source_repo TEXT,
  search_query TEXT,
  wrapper_kind TEXT NOT NULL DEFAULT 'auto',
  cloned_repo_path TEXT,
  mcp_server_id TEXT,
  candidate_repos_json TEXT NOT NULL DEFAULT '[]',
  trust_score INTEGER,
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

CREATE TABLE IF NOT EXISTS inventory_tags (
  subject_kind TEXT NOT NULL,
  subject_id TEXT NOT NULL,
  tag TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'custom',
  source TEXT NOT NULL DEFAULT 'auto',
  created_at TEXT NOT NULL,
  PRIMARY KEY (subject_kind, subject_id, tag)
);

CREATE TABLE IF NOT EXISTS inventory_components (
  id TEXT PRIMARY KEY,
  subject_kind TEXT NOT NULL,
  subject_id TEXT NOT NULL,
  subject_name TEXT NOT NULL,
  ecosystem TEXT NOT NULL,
  name TEXT NOT NULL,
  version TEXT NOT NULL DEFAULT '',
  purl TEXT NOT NULL,
  is_direct INTEGER NOT NULL DEFAULT 1,
  is_private INTEGER NOT NULL DEFAULT 0,
  source_file TEXT NOT NULL DEFAULT '',
  detected_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inv_tags_subject ON inventory_tags(subject_kind, subject_id);
CREATE INDEX IF NOT EXISTS idx_inv_tags_tag ON inventory_tags(tag);
CREATE INDEX IF NOT EXISTS idx_inv_comps_subject ON inventory_components(subject_kind, subject_id);
CREATE INDEX IF NOT EXISTS idx_inv_comps_eco_name ON inventory_components(ecosystem, name);
CREATE INDEX IF NOT EXISTS idx_inv_comps_purl ON inventory_components(purl);

CREATE TABLE IF NOT EXISTS learning_memories (
  id TEXT PRIMARY KEY,
  scope_type TEXT NOT NULL,
  scope_id TEXT NOT NULL DEFAULT '*',
  kind TEXT NOT NULL DEFAULT 'lesson',
  title TEXT NOT NULL,
  rule_text TEXT NOT NULL,
  anchor_id TEXT,
  tags_json TEXT NOT NULL DEFAULT '[]',
  helpful_count INTEGER NOT NULL DEFAULT 0,
  harmful_count INTEGER NOT NULL DEFAULT 0,
  trust_status TEXT NOT NULL DEFAULT 'pending',
  source_run_ids_json TEXT NOT NULL DEFAULT '[]',
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_learning_mem_scope ON learning_memories(scope_type, scope_id, trust_status);
CREATE INDEX IF NOT EXISTS idx_learning_mem_anchor ON learning_memories(anchor_id);

CREATE TABLE IF NOT EXISTS learning_episodes (
  id TEXT PRIMARY KEY,
  run_id TEXT,
  campaign_id TEXT,
  repo_id TEXT,
  task_signature TEXT NOT NULL DEFAULT '',
  injected_memory_ids_json TEXT NOT NULL DEFAULT '[]',
  outcome_status TEXT NOT NULL DEFAULT 'succeeded',
  human_verdict TEXT,
  reflection_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_learning_ep_run ON learning_episodes(run_id);
CREATE INDEX IF NOT EXISTS idx_learning_ep_repo ON learning_episodes(repo_id, created_at DESC);

CREATE TABLE IF NOT EXISTS coverage_records (
  id TEXT PRIMARY KEY,
  anchor_id TEXT NOT NULL,
  repo_id TEXT,
  tool_or_agent TEXT NOT NULL,
  ruleset TEXT NOT NULL DEFAULT '',
  git_sha TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'clean',
  evidence_run_id TEXT,
  expires_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_coverage_anchor_repo ON coverage_records(anchor_id, repo_id);

CREATE TABLE IF NOT EXISTS work_leases (
  id TEXT PRIMARY KEY,
  anchor_id TEXT UNIQUE NOT NULL,
  owner_agent TEXT NOT NULL,
  campaign_id TEXT,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_work_leases_exp ON work_leases(expires_at);

CREATE TABLE IF NOT EXISTS eval_suites (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  scope_type TEXT NOT NULL DEFAULT 'repo',
  scope_id TEXT NOT NULL DEFAULT '*',
  cases_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_eval_suites_scope ON eval_suites(scope_type, scope_id);

CREATE TABLE IF NOT EXISTS eval_runs (
  id TEXT PRIMARY KEY,
  suite_id TEXT NOT NULL,
  asset_sha256 TEXT NOT NULL DEFAULT '',
  playbook_version INTEGER NOT NULL DEFAULT 1,
  accuracy_score REAL NOT NULL DEFAULT 0.0,
  security_passed INTEGER NOT NULL DEFAULT 1,
  avg_cost_usd REAL NOT NULL DEFAULT 0.0,
  avg_duration_s REAL NOT NULL DEFAULT 0.0,
  details_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_eval_runs_suite ON eval_runs(suite_id, created_at DESC);

CREATE TABLE IF NOT EXISTS evolution_proposals (
  id TEXT PRIMARY KEY,
  suite_id TEXT NOT NULL,
  target_kind TEXT NOT NULL,
  target_path TEXT NOT NULL,
  base_sha256 TEXT NOT NULL,
  candidate_text TEXT NOT NULL,
  diff_text TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  baseline_eval_id TEXT NOT NULL,
  candidate_eval_id TEXT NOT NULL,
  pareto_metrics_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending_review',
  snapshot_path TEXT NOT NULL DEFAULT '',
  audit_bundle_path TEXT,
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_evo_prop_status ON evolution_proposals(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_evo_prop_suite ON evolution_proposals(suite_id);

CREATE TABLE IF NOT EXISTS routing_stats (
  id TEXT PRIMARY KEY,
  task_cluster TEXT NOT NULL,
  repo_id TEXT NOT NULL DEFAULT '*',
  asset_id TEXT NOT NULL DEFAULT '*',
  brain_id TEXT NOT NULL,
  trials INTEGER NOT NULL DEFAULT 0,
  successes INTEGER NOT NULL DEFAULT 0,
  human_accepts INTEGER NOT NULL DEFAULT 0,
  human_rejects INTEGER NOT NULL DEFAULT 0,
  security_incidents INTEGER NOT NULL DEFAULT 0,
  avg_cost_usd REAL NOT NULL DEFAULT 0.0,
  avg_latency_s REAL NOT NULL DEFAULT 0.0,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_routing_stats_ctx ON routing_stats(task_cluster, repo_id, asset_id);
CREATE INDEX IF NOT EXISTS idx_routing_stats_brain ON routing_stats(brain_id);

CREATE TABLE IF NOT EXISTS goal_playbooks (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  source_repo TEXT,
  asset_id TEXT,
  asset_name TEXT,
  mcp_server_id TEXT,
  stages_json TEXT NOT NULL DEFAULT '[]',
  instructions TEXT NOT NULL DEFAULT '',
  is_default INTEGER NOT NULL DEFAULT 0,
  repo_ids_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_goal_playbooks_default ON goal_playbooks(is_default, updated_at DESC);

CREATE TABLE IF NOT EXISTS control_plane_state (
  id TEXT PRIMARY KEY,
  enabled INTEGER NOT NULL DEFAULT 1,
  paused INTEGER NOT NULL DEFAULT 0,
  tick_interval_seconds INTEGER NOT NULL DEFAULT 60,
  soft_reserve_pct REAL NOT NULL DEFAULT 25.0,
  hard_reserve_pct REAL NOT NULL DEFAULT 15.0,
  auto_spawn_upgrades INTEGER NOT NULL DEFAULT 1,
  max_concurrent_upgrades INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'running',
  tick_count INTEGER NOT NULL DEFAULT 0,
  last_tick_at TEXT,
  last_decision_summary TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS control_plane_goals (
  id TEXT PRIMARY KEY,
  slug TEXT UNIQUE NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT 'custom',
  priority INTEGER NOT NULL DEFAULT 50,
  status TEXT NOT NULL DEFAULT 'active',
  assigned_agent_id TEXT,
  config_json TEXT NOT NULL DEFAULT '{}',
  is_core INTEGER NOT NULL DEFAULT 0,
  last_evaluated_at TEXT,
  last_outcome TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cp_goals_priority ON control_plane_goals(status, priority ASC, updated_at DESC);

CREATE TABLE IF NOT EXISTS control_plane_agents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'custom',
  description TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'idle',
  execution_mode TEXT NOT NULL DEFAULT 'deterministic',
  brain_preference TEXT NOT NULL DEFAULT 'deterministic',
  trigger_mode TEXT NOT NULL DEFAULT 'every_tick',
  interval_minutes INTEGER NOT NULL DEFAULT 60,
  autonomy_level TEXT NOT NULL DEFAULT 'propose_upgrade',
  capabilities_json TEXT NOT NULL DEFAULT '[]',
  bound_asset_ids_json TEXT NOT NULL DEFAULT '[]',
  target_repo_ids_json TEXT NOT NULL DEFAULT '[]',
  permission_policy_json TEXT NOT NULL DEFAULT '{}',
  is_builtin INTEGER NOT NULL DEFAULT 0,
  last_run_at TEXT,
  last_summary TEXT NOT NULL DEFAULT '',
  run_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS control_plane_quota_policies (
  brain_id TEXT PRIMARY KEY,
  provider TEXT NOT NULL DEFAULT '',
  display_name TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  daily_token_limit INTEGER,
  rolling_5h_token_limit INTEGER,
  daily_cost_limit_usd REAL,
  soft_reserve_pct REAL NOT NULL DEFAULT 25.0,
  hard_reserve_pct REAL NOT NULL DEFAULT 15.0,
  live_remaining_pct REAL,
  live_window_label TEXT NOT NULL DEFAULT '',
  live_reset_at TEXT,
  tokens_used_24h INTEGER NOT NULL DEFAULT 0,
  tokens_used_5h INTEGER NOT NULL DEFAULT 0,
  cost_used_24h_usd REAL NOT NULL DEFAULT 0.0,
  effective_remaining_pct REAL NOT NULL DEFAULT 100.0,
  state TEXT NOT NULL DEFAULT 'healthy',
  last_probed_at TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS control_plane_actions (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL,
  goal_id TEXT,
  action_kind TEXT NOT NULL DEFAULT 'heartbeat',
  severity TEXT NOT NULL DEFAULT 'info',
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'completed',
  campaign_id TEXT,
  worktree_branch TEXT,
  verification_status TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_cp_actions_created ON control_plane_actions(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_cp_actions_kind_status ON control_plane_actions(action_kind, status, created_at DESC);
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
    (
        5,
        "inventory_tags_and_sbom_components",
        [],
    ),
    (
        6,
        "github_repo_clone_install_requests",
        [
            ("goal_install_requests", "source_repo", "TEXT"),
            ("goal_install_requests", "search_query", "TEXT"),
            ("goal_install_requests", "wrapper_kind", "TEXT NOT NULL DEFAULT 'auto'"),
            ("goal_install_requests", "cloned_repo_path", "TEXT"),
            ("goal_install_requests", "mcp_server_id", "TEXT"),
            ("goal_install_requests", "candidate_repos_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("goal_install_requests", "trust_score", "INTEGER"),
        ],
    ),
    (
        7,
        "goal_playbooks_and_pinned_defaults",
        [
            ("goal_campaigns", "playbook_id", "TEXT"),
            ("goal_campaigns", "playbook_name", "TEXT"),
            ("goal_campaigns", "pinned_asset_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
        ],
    ),
    (
        8,
        "control_plane_orchestrator_quotas_and_upgrades",
        [],
    ),
    (
        9,
        "control_plane_agent_execution_contract",
        [
            ("control_plane_agents", "execution_mode", "TEXT NOT NULL DEFAULT 'deterministic'"),
            ("control_plane_agents", "trigger_mode", "TEXT NOT NULL DEFAULT 'every_tick'"),
            ("control_plane_agents", "interval_minutes", "INTEGER NOT NULL DEFAULT 60"),
            ("control_plane_agents", "autonomy_level", "TEXT NOT NULL DEFAULT 'propose_upgrade'"),
            ("control_plane_agents", "bound_asset_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("control_plane_agents", "target_repo_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("control_plane_agents", "is_builtin", "INTEGER NOT NULL DEFAULT 0"),
        ],
    ),
    (
        10,
        "control_plane_agent_permissions",
        [
            ("control_plane_agents", "permission_policy_json", "TEXT NOT NULL DEFAULT '{}'"),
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

    async def _load_subject_inventory_maps(
        self, subject_kind: InventorySubjectKind
    ) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, int]]:
        tags_map: dict[str, list[str]] = {}
        custom_map: dict[str, list[str]] = {}
        t_cur = await self.conn.execute(
            "SELECT subject_id, tag, source FROM inventory_tags WHERE subject_kind = ? ORDER BY tag ASC",
            (subject_kind,),
        )
        async for row in t_cur:
            sid = row["subject_id"]
            tag = row["tag"]
            tags_map.setdefault(sid, []).append(tag)
            if row["source"] == "manual":
                custom_map.setdefault(sid, []).append(tag)

        comp_counts: dict[str, int] = {}
        c_cur = await self.conn.execute(
            "SELECT subject_id, COUNT(*) AS cnt FROM inventory_components WHERE subject_kind = ? GROUP BY subject_id",
            (subject_kind,),
        )
        async for row in c_cur:
            comp_counts[row["subject_id"]] = int(row["cnt"])
        return tags_map, custom_map, comp_counts

    async def list_repos(self, tag: str | None = None) -> list[RepoInfo]:
        counts_cur = await self.conn.execute(
            "SELECT repo_id, kind, COUNT(*) AS cnt FROM assets WHERE repo_id IS NOT NULL GROUP BY repo_id, kind"
        )
        counts_map: dict[str, dict[str, int]] = {}
        async for row in counts_cur:
            counts_map.setdefault(row["repo_id"], {})[row["kind"]] = int(row["cnt"])

        tags_map, custom_map, comp_counts = await self._load_subject_inventory_maps("repo")

        cur = await self.conn.execute("SELECT * FROM repos ORDER BY lower(name) ASC")
        rows = await cur.fetchall()
        out = [
            RepoInfo(
                id=r["id"],
                name=r["name"],
                path=r["path"],
                is_git=bool(r["is_git"]),
                git_branch=r["git_branch"],
                git_dirty=bool(r["git_dirty"]),
                git_remote=r["git_remote"],
                stack=json.loads(r["stack_json"]),
                tags=tags_map.get(r["id"], []),
                custom_tags=custom_map.get(r["id"], []),
                component_count=comp_counts.get(r["id"], 0),
                readme_excerpt=r["readme_excerpt"],
                asset_counts=counts_map.get(r["id"], {}),
                last_scanned_at=r["last_scanned_at"],
            )
            for r in rows
        ]
        if tag:
            tl = tag.strip().lower()
            out = [r for r in out if any(t.lower() == tl for t in r.tags)]
        return out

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
        tag: str | None = None,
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
        tags_map, custom_map, comp_counts = await self._load_subject_inventory_maps("asset")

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
                    tags=tags_map.get(r["id"], []),
                    custom_tags=custom_map.get(r["id"], []),
                    component_count=comp_counts.get(r["id"], 0),
                    drift_status=drift,
                    link_id=link_id,
                    link_source_path=link_src,
                    last_scanned_at=r["last_scanned_at"],
                )
            )
        if tag:
            tl = tag.strip().lower()
            result = [a for a in result if any(t.lower() == tl for t in a.tags)]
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
            playbook_id=r["playbook_id"] if "playbook_id" in r.keys() else None,
            playbook_name=r["playbook_name"] if "playbook_name" in r.keys() else None,
            pinned_asset_ids=json.loads(r["pinned_asset_ids_json"] or "[]") if "pinned_asset_ids_json" in r.keys() else [],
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
                  playbook_id, playbook_name, pinned_asset_ids_json,
                  campaign_worktrees_json, planner_summary, final_report_md,
                  error_message, total_tokens, created_at, updated_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    g.playbook_id,
                    g.playbook_name,
                    json.dumps(g.pinned_asset_ids),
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
            "playbook_id": "playbook_id",
            "playbook_name": "playbook_name",
            "pinned_asset_ids": "pinned_asset_ids_json",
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
            if key in ("brain_pool", "campaign_worktrees", "goal_history", "network_allowlist", "pinned_asset_ids"):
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

    async def map_runs_to_goals(self) -> dict[str, str]:
        """Return {run_id: campaign_id} across goal_intents so runs and findings roll up to their Goal."""
        cur = await self.conn.execute(
            "SELECT run_id, campaign_id FROM goal_intents WHERE run_id IS NOT NULL AND run_id != ''"
        )
        return {str(r["run_id"]): str(r["campaign_id"]) for r in await cur.fetchall()}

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
            source_repo=r["source_repo"] if "source_repo" in r.keys() else None,
            search_query=r["search_query"] if "search_query" in r.keys() else None,
            wrapper_kind=(r["wrapper_kind"] or "auto") if "wrapper_kind" in r.keys() else "auto",
            cloned_repo_path=r["cloned_repo_path"] if "cloned_repo_path" in r.keys() else None,
            mcp_server_id=r["mcp_server_id"] if "mcp_server_id" in r.keys() else None,
            candidate_repos=json.loads(r["candidate_repos_json"] or "[]") if "candidate_repos_json" in r.keys() else [],
            trust_score=int(r["trust_score"]) if ("trust_score" in r.keys() and r["trust_score"] is not None) else None,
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
                  content_md, network_hosts_json, source_repo, search_query, wrapper_kind,
                  cloned_repo_path, mcp_server_id, candidate_repos_json, trust_score,
                  used_by_intent_ids_json, status,
                  installed_asset_id, install_output, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    req.source_repo,
                    req.search_query,
                    req.wrapper_kind,
                    req.cloned_repo_path,
                    req.mcp_server_id,
                    json.dumps(req.candidate_repos),
                    req.trust_score,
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
            "name": "name",
            "kind": "kind",
            "description": "description",
            "command_preview": "command_preview",
            "source_repo": "source_repo",
            "wrapper_kind": "wrapper_kind",
            "cloned_repo_path": "cloned_repo_path",
            "mcp_server_id": "mcp_server_id",
            "trust_score": "trust_score",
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

    # --- Phase 1: Inventory Tags & SBOM Components ---

    async def replace_auto_inventory(
        self,
        tags: list[InventoryTagRecord],
        components: list[InventoryComponentRecord],
    ) -> None:
        """Atomically refresh auto-detected tags & SBOM components while preserving manual custom tags."""
        async with self._write_lock:
            await self.conn.execute("DELETE FROM inventory_tags WHERE source = 'auto'")
            for t in tags:
                await self.conn.execute(
                    """
                    INSERT OR IGNORE INTO inventory_tags
                      (subject_kind, subject_id, tag, category, source, created_at)
                    VALUES (?, ?, ?, ?, 'auto', ?)
                    """,
                    (t.subject_kind, t.subject_id, t.tag, t.category, t.created_at),
                )
            await self.conn.execute("DELETE FROM inventory_components")
            for c in components:
                await self.conn.execute(
                    """
                    INSERT OR REPLACE INTO inventory_components
                      (id, subject_kind, subject_id, subject_name, ecosystem, name, version,
                       purl, is_direct, is_private, source_file, detected_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        c.id,
                        c.subject_kind,
                        c.subject_id,
                        c.subject_name,
                        c.ecosystem,
                        c.name,
                        c.version,
                        c.purl,
                        int(c.is_direct),
                        int(c.is_private),
                        c.source_file,
                        c.detected_at,
                    ),
                )
            await self.conn.commit()

    async def set_manual_tags(
        self,
        subject_kind: InventorySubjectKind,
        subject_id: str,
        custom_tags: list[str],
        *,
        now_iso: str,
    ) -> list[str]:
        from agent_hub.inventory_tagger import infer_tag_category, normalize_tag

        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in custom_tags:
            nt = normalize_tag(raw)
            if nt and nt not in seen:
                seen.add(nt)
                cleaned.append(nt)

        async with self._write_lock:
            await self.conn.execute(
                "DELETE FROM inventory_tags WHERE subject_kind = ? AND subject_id = ? AND source = 'manual'",
                (subject_kind, subject_id),
            )
            for t in cleaned:
                await self.conn.execute(
                    """
                    INSERT OR REPLACE INTO inventory_tags
                      (subject_kind, subject_id, tag, category, source, created_at)
                    VALUES (?, ?, ?, ?, 'manual', ?)
                    """,
                    (subject_kind, subject_id, t, infer_tag_category(t), now_iso),
                )
            await self.conn.commit()
        return cleaned

    async def list_inventory_tags(
        self,
        subject_kind: str | None = None,
        subject_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if subject_kind:
            clauses.append("subject_kind = ?")
            params.append(subject_kind)
        if subject_id:
            clauses.append("subject_id = ?")
            params.append(subject_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = await self.conn.execute(
            f"""
            SELECT tag, category, COUNT(*) AS count,
                   SUM(CASE WHEN source = 'manual' THEN 1 ELSE 0 END) AS manual_count
            FROM inventory_tags {where}
            GROUP BY tag, category
            ORDER BY count DESC, tag ASC
            """,
            params,
        )
        return [
            {
                "tag": r["tag"],
                "category": r["category"],
                "count": int(r["count"]),
                "manual_count": int(r["manual_count"] or 0),
            }
            for r in await cur.fetchall()
        ]

    async def list_inventory_components(
        self,
        *,
        subject_kind: str | None = None,
        subject_id: str | None = None,
        ecosystem: str | None = None,
        q: str | None = None,
        direct_only: bool = False,
        include_private: bool = True,
        limit: int = 500,
    ) -> list[InventoryComponentRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if subject_kind:
            clauses.append("subject_kind = ?")
            params.append(subject_kind)
        if subject_id:
            clauses.append("subject_id = ?")
            params.append(subject_id)
        if ecosystem:
            clauses.append("ecosystem = ?")
            params.append(ecosystem)
        if direct_only:
            clauses.append("is_direct = 1")
        if not include_private:
            clauses.append("is_private = 0")
        if q:
            clauses.append("(lower(name) LIKE ? OR lower(purl) LIKE ? OR lower(subject_name) LIKE ?)")
            like = f"%{q.strip().lower()}%"
            params.extend([like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 5000)))
        cur = await self.conn.execute(
            f"""
            SELECT * FROM inventory_components {where}
            ORDER BY is_direct DESC, ecosystem ASC, lower(name) ASC
            LIMIT ?
            """,
            params,
        )
        return [
            InventoryComponentRecord(
                id=r["id"],
                subject_kind=r["subject_kind"],
                subject_id=r["subject_id"],
                subject_name=r["subject_name"],
                ecosystem=r["ecosystem"],
                name=r["name"],
                version=r["version"],
                purl=r["purl"],
                is_direct=bool(r["is_direct"]),
                is_private=bool(r["is_private"]),
                source_file=r["source_file"],
                detected_at=r["detected_at"],
            )
            for r in await cur.fetchall()
        ]

    async def get_inventory_summary(self) -> InventorySummaryResponse:
        c_sub = await self.conn.execute(
            "SELECT subject_kind, COUNT(DISTINCT subject_id) AS cnt FROM inventory_tags GROUP BY subject_kind"
        )
        sub_counts = {r["subject_kind"]: int(r["cnt"]) for r in await c_sub.fetchall()}

        c_eco = await self.conn.execute(
            "SELECT ecosystem, COUNT(*) AS cnt FROM inventory_components GROUP BY ecosystem ORDER BY cnt DESC"
        )
        ecosystems = {r["ecosystem"]: int(r["cnt"]) for r in await c_eco.fetchall()}

        c_tot = await self.conn.execute(
            """
            SELECT COUNT(*) AS tot,
                   SUM(CASE WHEN is_direct = 1 THEN 1 ELSE 0 END) AS direct,
                   SUM(CASE WHEN is_private = 1 THEN 1 ELSE 0 END) AS priv
            FROM inventory_components
            """
        )
        rt = await c_tot.fetchone()
        top_tags = (await self.list_inventory_tags())[:30]
        return InventorySummaryResponse(
            repos_tagged=sub_counts.get("repo", 0),
            assets_tagged=sub_counts.get("asset", 0),
            mcps_tagged=sub_counts.get("mcp", 0),
            total_components=int(rt["tot"] or 0) if rt else 0,
            direct_components=int(rt["direct"] or 0) if rt else 0,
            private_excluded_count=int(rt["priv"] or 0) if rt else 0,
            ecosystems=ecosystems,
            top_tags=top_tags,
        )

    # ------------------------------------------------------------------
    # Phase 1 Self-Learning Memories, Episodes, Coverage & Work Leases
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_learning_memory(r: aiosqlite.Row) -> LearningMemoryRecord:
        return LearningMemoryRecord(
            id=r["id"],
            scope_type=r["scope_type"],
            scope_id=r["scope_id"],
            kind=r["kind"],
            title=r["title"],
            rule_text=r["rule_text"],
            anchor_id=r["anchor_id"],
            tags=json.loads(r["tags_json"] or "[]"),
            helpful_count=int(r["helpful_count"] or 0),
            harmful_count=int(r["harmful_count"] or 0),
            trust_status=r["trust_status"],
            source_run_ids=json.loads(r["source_run_ids_json"] or "[]"),
            version=int(r["version"] or 1),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    @staticmethod
    def _row_to_learning_episode(r: aiosqlite.Row) -> LearningEpisodeRecord:
        return LearningEpisodeRecord(
            id=r["id"],
            run_id=r["run_id"],
            campaign_id=r["campaign_id"],
            repo_id=r["repo_id"],
            task_signature=r["task_signature"],
            injected_memory_ids=json.loads(r["injected_memory_ids_json"] or "[]"),
            outcome_status=r["outcome_status"],
            human_verdict=r["human_verdict"],
            reflection=json.loads(r["reflection_json"] or "{}"),
            created_at=r["created_at"],
        )

    @staticmethod
    def _row_to_coverage(r: aiosqlite.Row) -> CoverageRecord:
        return CoverageRecord(
            id=r["id"],
            anchor_id=r["anchor_id"],
            repo_id=r["repo_id"],
            tool_or_agent=r["tool_or_agent"],
            ruleset=r["ruleset"],
            git_sha=r["git_sha"],
            status=r["status"],
            evidence_run_id=r["evidence_run_id"],
            expires_at=r["expires_at"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    @staticmethod
    def _row_to_work_lease(r: aiosqlite.Row) -> WorkLeaseRecord:
        return WorkLeaseRecord(
            id=r["id"],
            anchor_id=r["anchor_id"],
            owner_agent=r["owner_agent"],
            campaign_id=r["campaign_id"],
            expires_at=r["expires_at"],
            created_at=r["created_at"],
        )

    async def upsert_learning_memory(
        self, rec: LearningMemoryRecord
    ) -> LearningMemoryRecord:
        now_iso = rec.updated_at or datetime.now(UTC).isoformat()
        created_iso = rec.created_at or now_iso
        existing = await self.get_learning_memory(rec.id)
        if existing is not None:
            merged_tags = list(dict.fromkeys([*existing.tags, *rec.tags]))
            merged_runs = list(
                dict.fromkeys([*existing.source_run_ids, *rec.source_run_ids])
            )
            # Never auto-unquarantine via duplicate upsert; require explicit status update,
            # except allow a newly trusted promotion when existing wasn't quarantined.
            if existing.trust_status == "quarantined" or rec.trust_status == "quarantined":
                next_trust = "quarantined"
            elif rec.trust_status == "trusted" or existing.trust_status == "trusted":
                next_trust = "trusted"
            else:
                next_trust = rec.trust_status
            next_version = existing.version + 1
            await self.conn.execute(
                """
                UPDATE learning_memories
                SET scope_type=?, scope_id=?, kind=?, title=?, rule_text=?,
                    anchor_id=COALESCE(?, anchor_id),
                    tags_json=?, trust_status=?, source_run_ids_json=?,
                    version=?, updated_at=?
                WHERE id=?
                """,
                (
                    rec.scope_type,
                    rec.scope_id,
                    rec.kind,
                    rec.title,
                    rec.rule_text,
                    rec.anchor_id,
                    json.dumps(merged_tags),
                    next_trust,
                    json.dumps(merged_runs),
                    next_version,
                    now_iso,
                    rec.id,
                ),
            )
        else:
            await self.conn.execute(
                """
                INSERT INTO learning_memories (
                    id, scope_type, scope_id, kind, title, rule_text, anchor_id,
                    tags_json, helpful_count, harmful_count, trust_status,
                    source_run_ids_json, version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.id,
                    rec.scope_type,
                    rec.scope_id,
                    rec.kind,
                    rec.title,
                    rec.rule_text,
                    rec.anchor_id,
                    json.dumps(list(dict.fromkeys(rec.tags))),
                    rec.helpful_count,
                    rec.harmful_count,
                    rec.trust_status,
                    json.dumps(list(dict.fromkeys(rec.source_run_ids))),
                    rec.version,
                    created_iso,
                    now_iso,
                ),
            )
        await self.conn.commit()
        stored = await self.get_learning_memory(rec.id)
        assert stored is not None
        return stored

    async def get_learning_memory(
        self, memory_id: str
    ) -> LearningMemoryRecord | None:
        cur = await self.conn.execute(
            "SELECT * FROM learning_memories WHERE id=?", (memory_id,)
        )
        row = await cur.fetchone()
        return self._row_to_learning_memory(row) if row else None

    async def list_learning_memories(
        self,
        *,
        scope_type: str | None = None,
        scope_id: str | None = None,
        kind: str | None = None,
        trust_status: str | None = None,
        anchor_id: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[LearningMemoryRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope_type:
            clauses.append("scope_type = ?")
            params.append(scope_type)
        if scope_id:
            clauses.append("scope_id = ?")
            params.append(scope_id)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if trust_status:
            clauses.append("trust_status = ?")
            params.append(trust_status)
        if anchor_id:
            clauses.append("anchor_id = ?")
            params.append(anchor_id)
        if query:
            clauses.append("(lower(title) LIKE ? OR lower(rule_text) LIKE ?)")
            like = f"%{query.strip().lower()}%"
            params.extend([like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 1000)))
        cur = await self.conn.execute(
            f"""
            SELECT * FROM learning_memories {where}
            ORDER BY (helpful_count - harmful_count) DESC, updated_at DESC
            LIMIT ?
            """,
            params,
        )
        return [self._row_to_learning_memory(r) for r in await cur.fetchall()]

    async def vote_learning_memory(
        self, memory_id: str, vote: str
    ) -> LearningMemoryRecord | None:
        col = "helpful_count" if vote == "helpful" else "harmful_count"
        now_iso = datetime.now(UTC).isoformat()
        await self.conn.execute(
            f"UPDATE learning_memories SET {col} = {col} + 1, updated_at=? WHERE id=?",
            (now_iso, memory_id),
        )
        await self.conn.commit()
        return await self.get_learning_memory(memory_id)

    async def set_learning_memory_status(
        self, memory_id: str, trust_status: str
    ) -> LearningMemoryRecord | None:
        now_iso = datetime.now(UTC).isoformat()
        await self.conn.execute(
            "UPDATE learning_memories SET trust_status=?, version=version+1, updated_at=? WHERE id=?",
            (trust_status, now_iso, memory_id),
        )
        await self.conn.commit()
        return await self.get_learning_memory(memory_id)

    async def insert_learning_episode(
        self, rec: LearningEpisodeRecord
    ) -> LearningEpisodeRecord:
        created_iso = rec.created_at or datetime.now(UTC).isoformat()
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO learning_episodes (
                id, run_id, campaign_id, repo_id, task_signature,
                injected_memory_ids_json, outcome_status, human_verdict,
                reflection_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec.id,
                rec.run_id,
                rec.campaign_id,
                rec.repo_id,
                rec.task_signature,
                json.dumps(rec.injected_memory_ids),
                rec.outcome_status,
                rec.human_verdict,
                json.dumps(rec.reflection),
                created_iso,
            ),
        )
        await self.conn.commit()
        cur = await self.conn.execute(
            "SELECT * FROM learning_episodes WHERE id=?", (rec.id,)
        )
        row = await cur.fetchone()
        assert row is not None
        return self._row_to_learning_episode(row)

    async def get_learning_episode_by_run(
        self, run_id: str
    ) -> LearningEpisodeRecord | None:
        cur = await self.conn.execute(
            "SELECT * FROM learning_episodes WHERE run_id=? ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        )
        row = await cur.fetchone()
        return self._row_to_learning_episode(row) if row else None

    async def update_learning_episode_verdict(
        self,
        run_id: str,
        human_verdict: str,
        reflection: dict[str, Any] | None = None,
    ) -> LearningEpisodeRecord | None:
        existing = await self.get_learning_episode_by_run(run_id)
        if existing is None:
            return None
        merged_refl = dict(existing.reflection)
        if reflection:
            merged_refl.update(reflection)
        await self.conn.execute(
            "UPDATE learning_episodes SET human_verdict=?, reflection_json=? WHERE id=?",
            (human_verdict, json.dumps(merged_refl), existing.id),
        )
        await self.conn.commit()
        return await self.get_learning_episode_by_run(run_id)

    async def list_learning_episodes(
        self,
        *,
        repo_id: str | None = None,
        campaign_id: str | None = None,
        run_id: str | None = None,
        limit: int = 50,
    ) -> list[LearningEpisodeRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if repo_id:
            clauses.append("repo_id = ?")
            params.append(repo_id)
        if campaign_id:
            clauses.append("campaign_id = ?")
            params.append(campaign_id)
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        cur = await self.conn.execute(
            f"SELECT * FROM learning_episodes {where} ORDER BY created_at DESC LIMIT ?",
            params,
        )
        return [self._row_to_learning_episode(r) for r in await cur.fetchall()]

    async def upsert_coverage_record(self, rec: CoverageRecord) -> CoverageRecord:
        now_iso = rec.updated_at or datetime.now(UTC).isoformat()
        created_iso = rec.created_at or now_iso
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO coverage_records (
                id, anchor_id, repo_id, tool_or_agent, ruleset, git_sha,
                status, evidence_run_id, expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec.id,
                rec.anchor_id,
                rec.repo_id,
                rec.tool_or_agent,
                rec.ruleset,
                rec.git_sha,
                rec.status,
                rec.evidence_run_id,
                rec.expires_at,
                created_iso,
                now_iso,
            ),
        )
        await self.conn.commit()
        cur = await self.conn.execute(
            "SELECT * FROM coverage_records WHERE id=?", (rec.id,)
        )
        row = await cur.fetchone()
        assert row is not None
        return self._row_to_coverage(row)

    async def list_coverage_records(
        self,
        *,
        anchor_id: str | None = None,
        repo_id: str | None = None,
        tool_or_agent: str | None = None,
        include_expired: bool = False,
        limit: int = 100,
    ) -> list[CoverageRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if anchor_id:
            clauses.append("anchor_id = ?")
            params.append(anchor_id)
        if repo_id:
            clauses.append("repo_id = ?")
            params.append(repo_id)
        if tool_or_agent:
            clauses.append("tool_or_agent = ?")
            params.append(tool_or_agent)
        if not include_expired:
            now_iso = datetime.now(UTC).isoformat()
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(now_iso)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        cur = await self.conn.execute(
            f"SELECT * FROM coverage_records {where} ORDER BY updated_at DESC LIMIT ?",
            params,
        )
        return [self._row_to_coverage(r) for r in await cur.fetchall()]

    async def claim_work_lease(
        self,
        *,
        anchor_id: str,
        owner_agent: str,
        campaign_id: str | None = None,
        ttl_seconds: int = 300,
    ) -> WorkLeaseRecord | None:
        now = datetime.now(UTC)
        now_iso = now.isoformat()
        exp_iso = (now + timedelta(seconds=max(10, ttl_seconds))).isoformat()

        await self.conn.execute(
            "DELETE FROM work_leases WHERE expires_at <= ?", (now_iso,)
        )
        cur = await self.conn.execute(
            "SELECT * FROM work_leases WHERE anchor_id=?", (anchor_id,)
        )
        existing = await cur.fetchone()
        if existing is not None:
            if existing["owner_agent"] == owner_agent:
                await self.conn.execute(
                    "UPDATE work_leases SET expires_at=?, campaign_id=COALESCE(?, campaign_id) WHERE id=?",
                    (exp_iso, campaign_id, existing["id"]),
                )
                await self.conn.commit()
                cur2 = await self.conn.execute(
                    "SELECT * FROM work_leases WHERE id=?", (existing["id"],)
                )
                row2 = await cur2.fetchone()
                return self._row_to_work_lease(row2) if row2 else None
            await self.conn.commit()
            return None

        lease_id = f"lease_{uuid.uuid4().hex[:12]}"
        await self.conn.execute(
            """
            INSERT INTO work_leases (id, anchor_id, owner_agent, campaign_id, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (lease_id, anchor_id, owner_agent, campaign_id, exp_iso, now_iso),
        )
        await self.conn.commit()
        cur3 = await self.conn.execute(
            "SELECT * FROM work_leases WHERE id=?", (lease_id,)
        )
        row3 = await cur3.fetchone()
        return self._row_to_work_lease(row3) if row3 else None

    async def release_work_lease(self, lease_id: str) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM work_leases WHERE id=?", (lease_id,)
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_work_leases(
        self,
        *,
        active_only: bool = True,
        anchor_id: str | None = None,
    ) -> list[WorkLeaseRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if active_only:
            clauses.append("expires_at > ?")
            params.append(datetime.now(UTC).isoformat())
        if anchor_id:
            clauses.append("anchor_id = ?")
            params.append(anchor_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = await self.conn.execute(
            f"SELECT * FROM work_leases {where} ORDER BY created_at DESC", params
        )
        return [self._row_to_work_lease(r) for r in await cur.fetchall()]

    # ------------------------------------------------------------------
    # Phase 2 Eval Suites, Eval Runs & Evolution Proposals
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_eval_suite(r: aiosqlite.Row) -> EvalSuiteRecord:
        return EvalSuiteRecord(
            id=r["id"],
            name=r["name"],
            scope_type=r["scope_type"],
            scope_id=r["scope_id"],
            cases=json.loads(r["cases_json"] or "[]"),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    @staticmethod
    def _row_to_eval_run(r: aiosqlite.Row) -> EvalRunRecord:
        return EvalRunRecord(
            id=r["id"],
            suite_id=r["suite_id"],
            asset_sha256=r["asset_sha256"],
            playbook_version=int(r["playbook_version"] or 1),
            accuracy_score=float(r["accuracy_score"] or 0.0),
            security_passed=bool(r["security_passed"]),
            avg_cost_usd=float(r["avg_cost_usd"] or 0.0),
            avg_duration_s=float(r["avg_duration_s"] or 0.0),
            details=json.loads(r["details_json"] or "[]"),
            created_at=r["created_at"],
        )

    @staticmethod
    def _row_to_evolution_proposal(r: aiosqlite.Row) -> EvolutionProposalRecord:
        return EvolutionProposalRecord(
            id=r["id"],
            suite_id=r["suite_id"],
            target_kind=r["target_kind"],
            target_path=r["target_path"],
            base_sha256=r["base_sha256"],
            candidate_text=r["candidate_text"],
            diff_text=r["diff_text"],
            summary=r["summary"],
            baseline_eval_id=r["baseline_eval_id"],
            candidate_eval_id=r["candidate_eval_id"],
            pareto_metrics=json.loads(r["pareto_metrics_json"] or "{}"),
            status=r["status"],
            snapshot_path=r["snapshot_path"],
            audit_bundle_path=r["audit_bundle_path"],
            created_at=r["created_at"],
            resolved_at=r["resolved_at"],
        )

    async def upsert_eval_suite(self, rec: EvalSuiteRecord) -> EvalSuiteRecord:
        now_iso = rec.updated_at or datetime.now(UTC).isoformat()
        created_iso = rec.created_at or now_iso
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO eval_suites (
                id, name, scope_type, scope_id, cases_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec.id,
                rec.name,
                rec.scope_type,
                rec.scope_id,
                json.dumps(rec.cases),
                created_iso,
                now_iso,
            ),
        )
        await self.conn.commit()
        stored = await self.get_eval_suite(rec.id)
        assert stored is not None
        return stored

    async def get_eval_suite(self, suite_id: str) -> EvalSuiteRecord | None:
        cur = await self.conn.execute("SELECT * FROM eval_suites WHERE id=?", (suite_id,))
        row = await cur.fetchone()
        return self._row_to_eval_suite(row) if row else None

    async def list_eval_suites(
        self, *, scope_type: str | None = None, scope_id: str | None = None
    ) -> list[EvalSuiteRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope_type:
            clauses.append("scope_type = ?")
            params.append(scope_type)
        if scope_id:
            clauses.append("scope_id = ?")
            params.append(scope_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = await self.conn.execute(
            f"SELECT * FROM eval_suites {where} ORDER BY updated_at DESC", params
        )
        return [self._row_to_eval_suite(r) for r in await cur.fetchall()]

    async def delete_eval_suite(self, suite_id: str) -> bool:
        cur = await self.conn.execute("DELETE FROM eval_suites WHERE id=?", (suite_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def insert_eval_run(self, rec: EvalRunRecord) -> EvalRunRecord:
        created_iso = rec.created_at or datetime.now(UTC).isoformat()
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO eval_runs (
                id, suite_id, asset_sha256, playbook_version, accuracy_score,
                security_passed, avg_cost_usd, avg_duration_s, details_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec.id,
                rec.suite_id,
                rec.asset_sha256,
                rec.playbook_version,
                float(rec.accuracy_score),
                1 if rec.security_passed else 0,
                float(rec.avg_cost_usd),
                float(rec.avg_duration_s),
                json.dumps(rec.details),
                created_iso,
            ),
        )
        await self.conn.commit()
        stored = await self.get_eval_run(rec.id)
        assert stored is not None
        return stored

    async def get_eval_run(self, run_id: str) -> EvalRunRecord | None:
        cur = await self.conn.execute("SELECT * FROM eval_runs WHERE id=?", (run_id,))
        row = await cur.fetchone()
        return self._row_to_eval_run(row) if row else None

    async def list_eval_runs(self, suite_id: str, limit: int = 50) -> list[EvalRunRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM eval_runs WHERE suite_id=? ORDER BY created_at DESC LIMIT ?",
            (suite_id, max(1, min(limit, 500))),
        )
        return [self._row_to_eval_run(r) for r in await cur.fetchall()]

    async def upsert_evolution_proposal(
        self, rec: EvolutionProposalRecord
    ) -> EvolutionProposalRecord:
        created_iso = rec.created_at or datetime.now(UTC).isoformat()
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO evolution_proposals (
                id, suite_id, target_kind, target_path, base_sha256, candidate_text,
                diff_text, summary, baseline_eval_id, candidate_eval_id,
                pareto_metrics_json, status, snapshot_path, audit_bundle_path,
                created_at, resolved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec.id,
                rec.suite_id,
                rec.target_kind,
                rec.target_path,
                rec.base_sha256,
                rec.candidate_text,
                rec.diff_text,
                rec.summary,
                rec.baseline_eval_id,
                rec.candidate_eval_id,
                json.dumps(rec.pareto_metrics),
                rec.status,
                rec.snapshot_path,
                rec.audit_bundle_path,
                created_iso,
                rec.resolved_at,
            ),
        )
        await self.conn.commit()
        stored = await self.get_evolution_proposal(rec.id)
        assert stored is not None
        return stored

    async def get_evolution_proposal(
        self, proposal_id: str
    ) -> EvolutionProposalRecord | None:
        cur = await self.conn.execute(
            "SELECT * FROM evolution_proposals WHERE id=?", (proposal_id,)
        )
        row = await cur.fetchone()
        return self._row_to_evolution_proposal(row) if row else None

    async def list_evolution_proposals(
        self,
        *,
        status: str | None = None,
        suite_id: str | None = None,
        limit: int = 50,
    ) -> list[EvolutionProposalRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if suite_id:
            clauses.append("suite_id = ?")
            params.append(suite_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        cur = await self.conn.execute(
            f"SELECT * FROM evolution_proposals {where} ORDER BY created_at DESC LIMIT ?",
            params,
        )
        return [self._row_to_evolution_proposal(r) for r in await cur.fetchall()]

    async def update_evolution_proposal_status(
        self,
        proposal_id: str,
        *,
        status: str,
        audit_bundle_path: str | None = None,
        resolved_at: str | None = None,
    ) -> EvolutionProposalRecord | None:
        ts = resolved_at or datetime.now(UTC).isoformat()
        await self.conn.execute(
            """
            UPDATE evolution_proposals
            SET status=?, audit_bundle_path=COALESCE(?, audit_bundle_path), resolved_at=?
            WHERE id=?
            """,
            (status, audit_bundle_path, ts, proposal_id),
        )
        await self.conn.commit()
        return await self.get_evolution_proposal(proposal_id)

    # ------------------------------------------------------------------
    # Phase 3 Contextual Bandit Routing Stats
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_routing_stat(r: aiosqlite.Row) -> RoutingStatRecord:
        return RoutingStatRecord(
            id=r["id"],
            task_cluster=r["task_cluster"],
            repo_id=r["repo_id"],
            asset_id=r["asset_id"],
            brain_id=r["brain_id"],
            trials=int(r["trials"] or 0),
            successes=int(r["successes"] or 0),
            human_accepts=int(r["human_accepts"] or 0),
            human_rejects=int(r["human_rejects"] or 0),
            security_incidents=int(r["security_incidents"] or 0),
            avg_cost_usd=float(r["avg_cost_usd"] or 0.0),
            avg_latency_s=float(r["avg_latency_s"] or 0.0),
            updated_at=r["updated_at"],
        )

    async def record_routing_stat_outcome(
        self,
        *,
        task_cluster: str,
        brain_id: str,
        repo_id: str = "*",
        asset_id: str = "*",
        succeeded: bool,
        human_accept: bool = False,
        human_reject: bool = False,
        security_incidents: int = 0,
        cost_usd: float = 0.0,
        latency_s: float = 0.0,
    ) -> RoutingStatRecord:
        cluster = (task_cluster or "general").strip().lower()
        r_id = (repo_id or "*").strip()
        a_id = (asset_id or "*").strip()
        b_id = brain_id.strip()
        key = f"{cluster}|{r_id}|{a_id}|{b_id}"
        stat_id = f"rs_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:12]}"
        now_iso = datetime.now(UTC).isoformat()

        cur = await self.conn.execute(
            "SELECT * FROM routing_stats WHERE id=?", (stat_id,)
        )
        existing = await cur.fetchone()
        if existing is not None:
            prev_trials = int(existing["trials"] or 0)
            new_trials = prev_trials + 1
            new_succ = int(existing["successes"] or 0) + (1 if succeeded else 0)
            new_acc = int(existing["human_accepts"] or 0) + (1 if human_accept else 0)
            new_rej = int(existing["human_rejects"] or 0) + (1 if human_reject else 0)
            new_sec = int(existing["security_incidents"] or 0) + max(0, int(security_incidents))
            prev_cost = float(existing["avg_cost_usd"] or 0.0)
            prev_lat = float(existing["avg_latency_s"] or 0.0)
            new_cost = ((prev_cost * prev_trials) + max(0.0, float(cost_usd))) / new_trials
            new_lat = ((prev_lat * prev_trials) + max(0.0, float(latency_s))) / new_trials
            await self.conn.execute(
                """
                UPDATE routing_stats
                SET trials=?, successes=?, human_accepts=?, human_rejects=?,
                    security_incidents=?, avg_cost_usd=?, avg_latency_s=?, updated_at=?
                WHERE id=?
                """,
                (
                    new_trials,
                    new_succ,
                    new_acc,
                    new_rej,
                    new_sec,
                    round(new_cost, 6),
                    round(new_lat, 4),
                    now_iso,
                    stat_id,
                ),
            )
        else:
            await self.conn.execute(
                """
                INSERT INTO routing_stats (
                    id, task_cluster, repo_id, asset_id, brain_id, trials, successes,
                    human_accepts, human_rejects, security_incidents, avg_cost_usd,
                    avg_latency_s, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stat_id,
                    cluster,
                    r_id,
                    a_id,
                    b_id,
                    1,
                    1 if succeeded else 0,
                    1 if human_accept else 0,
                    1 if human_reject else 0,
                    max(0, int(security_incidents)),
                    round(max(0.0, float(cost_usd)), 6),
                    round(max(0.0, float(latency_s)), 4),
                    now_iso,
                ),
            )
        await self.conn.commit()
        cur2 = await self.conn.execute(
            "SELECT * FROM routing_stats WHERE id=?", (stat_id,)
        )
        row2 = await cur2.fetchone()
        assert row2 is not None
        return self._row_to_routing_stat(row2)

    async def list_routing_stats(
        self,
        *,
        task_cluster: str | None = None,
        repo_id: str | None = None,
        asset_id: str | None = None,
        brain_id: str | None = None,
        limit: int = 200,
    ) -> list[RoutingStatRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if task_cluster:
            clauses.append("task_cluster = ?")
            params.append(task_cluster.strip().lower())
        if repo_id:
            clauses.append("repo_id = ?")
            params.append(repo_id)
        if asset_id:
            clauses.append("asset_id = ?")
            params.append(asset_id)
        if brain_id:
            clauses.append("brain_id = ?")
            params.append(brain_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 1000)))
        cur = await self.conn.execute(
            f"SELECT * FROM routing_stats {where} ORDER BY trials DESC, successes DESC LIMIT ?",
            params,
        )
        return [self._row_to_routing_stat(r) for r in await cur.fetchall()]

    # ------------------------------------------------------------------
    # Goal Playbooks & Pinned Default Methodologies
    # ------------------------------------------------------------------

    def _row_to_goal_playbook(self, r: aiosqlite.Row) -> GoalPlaybookRecord:
        raw_stages = json.loads(r["stages_json"] or "[]")
        stages: list[GoalPlaybookStage] = []
        for s in raw_stages:
            if isinstance(s, dict):
                try:
                    stages.append(GoalPlaybookStage(**s))
                except Exception:
                    continue
        return GoalPlaybookRecord(
            id=r["id"],
            name=r["name"],
            description=r["description"] or "",
            source_repo=r["source_repo"],
            asset_id=r["asset_id"],
            asset_name=r["asset_name"],
            mcp_server_id=r["mcp_server_id"],
            stages=stages,
            instructions=r["instructions"] or "",
            is_default=bool(r["is_default"]),
            repo_ids=json.loads(r["repo_ids_json"] or "[]"),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def upsert_goal_playbook(self, pb: GoalPlaybookRecord) -> GoalPlaybookRecord:
        async with self._write_lock:
            # If this playbook is marked global default (repo_ids empty), clear prior global default
            if pb.is_default and not pb.repo_ids:
                await self.conn.execute(
                    "UPDATE goal_playbooks SET is_default = 0 WHERE id != ? AND repo_ids_json = '[]'",
                    (pb.id,),
                )
            await self.conn.execute(
                """
                INSERT INTO goal_playbooks (
                  id, name, description, source_repo, asset_id, asset_name, mcp_server_id,
                  stages_json, instructions, is_default, repo_ids_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  name=excluded.name,
                  description=excluded.description,
                  source_repo=excluded.source_repo,
                  asset_id=excluded.asset_id,
                  asset_name=excluded.asset_name,
                  mcp_server_id=excluded.mcp_server_id,
                  stages_json=excluded.stages_json,
                  instructions=excluded.instructions,
                  is_default=excluded.is_default,
                  repo_ids_json=excluded.repo_ids_json,
                  updated_at=excluded.updated_at
                """,
                (
                    pb.id,
                    pb.name,
                    pb.description,
                    pb.source_repo,
                    pb.asset_id,
                    pb.asset_name,
                    pb.mcp_server_id,
                    json.dumps([s.model_dump() for s in pb.stages]),
                    pb.instructions,
                    int(pb.is_default),
                    json.dumps(pb.repo_ids),
                    pb.created_at,
                    pb.updated_at,
                ),
            )
            await self.conn.commit()
        return pb

    async def list_goal_playbooks(self) -> list[GoalPlaybookRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM goal_playbooks ORDER BY is_default DESC, updated_at DESC"
        )
        return [self._row_to_goal_playbook(r) for r in await cur.fetchall()]

    async def get_goal_playbook(self, playbook_id: str) -> GoalPlaybookRecord | None:
        cur = await self.conn.execute("SELECT * FROM goal_playbooks WHERE id = ?", (playbook_id,))
        r = await cur.fetchone()
        return self._row_to_goal_playbook(r) if r else None

    async def get_goal_playbook_by_asset(self, asset_id: str) -> GoalPlaybookRecord | None:
        cur = await self.conn.execute(
            "SELECT * FROM goal_playbooks WHERE asset_id = ? ORDER BY updated_at DESC LIMIT 1",
            (asset_id,),
        )
        r = await cur.fetchone()
        return self._row_to_goal_playbook(r) if r else None

    async def get_default_goal_playbook(
        self, target_repo_ids: list[str] | None = None
    ) -> GoalPlaybookRecord | None:
        """Resolve the highest-priority active default playbook:
        1. Repo-scoped default playbook matching any of target_repo_ids
        2. Global default playbook (repo_ids == [])
        """
        cur = await self.conn.execute(
            "SELECT * FROM goal_playbooks WHERE is_default = 1 ORDER BY updated_at DESC"
        )
        rows = [self._row_to_goal_playbook(r) for r in await cur.fetchall()]
        tset = set(target_repo_ids or [])
        if tset:
            for pb in rows:
                if pb.repo_ids and any(rid in tset for rid in pb.repo_ids):
                    return pb
        for pb in rows:
            if not pb.repo_ids:
                return pb
        return None

    async def set_default_goal_playbook(
        self, playbook_id: str, *, is_default: bool, now_iso: str
    ) -> GoalPlaybookRecord | None:
        pb = await self.get_goal_playbook(playbook_id)
        if pb is None:
            return None
        async with self._write_lock:
            if is_default and not pb.repo_ids:
                await self.conn.execute(
                    "UPDATE goal_playbooks SET is_default = 0 WHERE id != ? AND repo_ids_json = '[]'",
                    (playbook_id,),
                )
            await self.conn.execute(
                "UPDATE goal_playbooks SET is_default = ?, updated_at = ? WHERE id = ?",
                (int(is_default), now_iso, playbook_id),
            )
            await self.conn.commit()
        return await self.get_goal_playbook(playbook_id)

    async def delete_goal_playbook(self, playbook_id: str) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute("DELETE FROM goal_playbooks WHERE id = ?", (playbook_id,))
            await self.conn.commit()
            return (cur.rowcount or 0) > 0

    # -----------------------------------------------------------------------
    # Control Plane: State, Goals, Agents, Quota Policies & Actions
    # -----------------------------------------------------------------------

    def _row_to_cp_state(self, r: aiosqlite.Row) -> ControlPlaneStateRecord:
        return ControlPlaneStateRecord(
            id=r["id"],
            enabled=bool(r["enabled"]),
            paused=bool(r["paused"]),
            tick_interval_seconds=int(r["tick_interval_seconds"]),
            soft_reserve_pct=float(r["soft_reserve_pct"]),
            hard_reserve_pct=float(r["hard_reserve_pct"]),
            auto_spawn_upgrades=bool(r["auto_spawn_upgrades"]),
            max_concurrent_upgrades=int(r["max_concurrent_upgrades"]),
            status=r["status"],
            tick_count=int(r["tick_count"]),
            last_tick_at=r["last_tick_at"],
            last_decision_summary=r["last_decision_summary"] or "",
            updated_at=r["updated_at"],
        )

    async def get_control_plane_state(self) -> ControlPlaneStateRecord:
        cur = await self.conn.execute("SELECT * FROM control_plane_state WHERE id = 'default'")
        r = await cur.fetchone()
        if r is not None:
            return self._row_to_cp_state(r)
        now = datetime.now(UTC).isoformat()
        rec = ControlPlaneStateRecord(updated_at=now)
        await self.upsert_control_plane_state(rec)
        return rec

    async def upsert_control_plane_state(self, rec: ControlPlaneStateRecord) -> ControlPlaneStateRecord:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO control_plane_state (
                  id, enabled, paused, tick_interval_seconds, soft_reserve_pct, hard_reserve_pct,
                  auto_spawn_upgrades, max_concurrent_upgrades, status, tick_count,
                  last_tick_at, last_decision_summary, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  enabled=excluded.enabled,
                  paused=excluded.paused,
                  tick_interval_seconds=excluded.tick_interval_seconds,
                  soft_reserve_pct=excluded.soft_reserve_pct,
                  hard_reserve_pct=excluded.hard_reserve_pct,
                  auto_spawn_upgrades=excluded.auto_spawn_upgrades,
                  max_concurrent_upgrades=excluded.max_concurrent_upgrades,
                  status=excluded.status,
                  tick_count=excluded.tick_count,
                  last_tick_at=excluded.last_tick_at,
                  last_decision_summary=excluded.last_decision_summary,
                  updated_at=excluded.updated_at
                """,
                (
                    rec.id,
                    int(rec.enabled),
                    int(rec.paused),
                    int(rec.tick_interval_seconds),
                    float(rec.soft_reserve_pct),
                    float(rec.hard_reserve_pct),
                    int(rec.auto_spawn_upgrades),
                    int(rec.max_concurrent_upgrades),
                    rec.status,
                    int(rec.tick_count),
                    rec.last_tick_at,
                    rec.last_decision_summary,
                    rec.updated_at or datetime.now(UTC).isoformat(),
                ),
            )
            await self.conn.commit()
        return rec

    def _row_to_cp_goal(self, r: aiosqlite.Row) -> ControlPlaneGoalRecord:
        try:
            cfg = json.loads(r["config_json"] or "{}")
            if not isinstance(cfg, dict):
                cfg = {}
        except Exception:
            cfg = {}
        return ControlPlaneGoalRecord(
            id=r["id"],
            slug=r["slug"],
            title=r["title"],
            description=r["description"] or "",
            category=r["category"],
            priority=int(r["priority"]),
            status=r["status"],
            assigned_agent_id=r["assigned_agent_id"],
            config=cfg,
            is_core=bool(r["is_core"]),
            last_evaluated_at=r["last_evaluated_at"],
            last_outcome=r["last_outcome"] or "",
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def upsert_control_plane_goal(self, goal: ControlPlaneGoalRecord) -> ControlPlaneGoalRecord:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO control_plane_goals (
                  id, slug, title, description, category, priority, status,
                  assigned_agent_id, config_json, is_core, last_evaluated_at,
                  last_outcome, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  slug=excluded.slug,
                  title=excluded.title,
                  description=excluded.description,
                  category=excluded.category,
                  priority=excluded.priority,
                  status=excluded.status,
                  assigned_agent_id=excluded.assigned_agent_id,
                  config_json=excluded.config_json,
                  is_core=excluded.is_core,
                  last_evaluated_at=excluded.last_evaluated_at,
                  last_outcome=excluded.last_outcome,
                  updated_at=excluded.updated_at
                """,
                (
                    goal.id,
                    goal.slug,
                    goal.title,
                    goal.description,
                    goal.category,
                    int(goal.priority),
                    goal.status,
                    goal.assigned_agent_id,
                    json.dumps(goal.config),
                    int(goal.is_core),
                    goal.last_evaluated_at,
                    goal.last_outcome,
                    goal.created_at,
                    goal.updated_at,
                ),
            )
            await self.conn.commit()
        return goal

    async def list_control_plane_goals(self) -> list[ControlPlaneGoalRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM control_plane_goals ORDER BY priority ASC, is_core DESC, updated_at DESC"
        )
        return [self._row_to_cp_goal(r) for r in await cur.fetchall()]

    async def get_control_plane_goal(self, goal_id: str) -> ControlPlaneGoalRecord | None:
        cur = await self.conn.execute("SELECT * FROM control_plane_goals WHERE id = ?", (goal_id,))
        r = await cur.fetchone()
        return self._row_to_cp_goal(r) if r else None

    async def get_control_plane_goal_by_slug(self, slug: str) -> ControlPlaneGoalRecord | None:
        cur = await self.conn.execute("SELECT * FROM control_plane_goals WHERE slug = ?", (slug,))
        r = await cur.fetchone()
        return self._row_to_cp_goal(r) if r else None

    async def delete_control_plane_goal(self, goal_id: str) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute("DELETE FROM control_plane_goals WHERE id = ?", (goal_id,))
            await self.conn.commit()
            return (cur.rowcount or 0) > 0

    def _row_to_cp_agent(self, r: aiosqlite.Row) -> ControlPlaneAgentRecord:
        def _load_list(col: str) -> list[str]:
            try:
                val = json.loads(r[col] or "[]")
                return [str(x) for x in val] if isinstance(val, list) else []
            except Exception:
                return []

        keys = set(r.keys())
        brain_pref = r["brain_preference"] or "deterministic"
        raw_exec = r["execution_mode"] if "execution_mode" in keys and r["execution_mode"] else (
            "deterministic" if brain_pref == "deterministic" else "hybrid"
        )
        autonomy_val = r["autonomy_level"] if "autonomy_level" in keys and r["autonomy_level"] else "propose_upgrade"
        caps_list = _load_list("capabilities_json")
        bound_list = _load_list("bound_asset_ids_json") if "bound_asset_ids_json" in keys else []
        repo_list = _load_list("target_repo_ids_json") if "target_repo_ids_json" in keys else []
        from agent_hub.control_plane.permissions import (
            build_policy_for_tier,
            compile_agent_permission_policy,
            infer_default_tier,
        )
        from agent_hub.models import AgentPermissionPolicy

        perm_policy: AgentPermissionPolicy
        raw_perm = r["permission_policy_json"] if "permission_policy_json" in keys else "{}"
        parsed_perm: dict[str, Any] = {}
        try:
            obj = json.loads(raw_perm or "{}")
            if isinstance(obj, dict):
                parsed_perm = obj
        except Exception:
            parsed_perm = {}
        if parsed_perm and parsed_perm.get("tier"):
            try:
                perm_policy = compile_agent_permission_policy(AgentPermissionPolicy.model_validate(parsed_perm))
            except Exception:
                perm_policy = build_policy_for_tier(
                    infer_default_tier(role=r["role"], execution_mode=raw_exec, autonomy_level=autonomy_val),
                    allowed_asset_ids=bound_list,
                    allowed_repo_ids=repo_list,
                )
        else:
            perm_policy = build_policy_for_tier(
                infer_default_tier(role=r["role"], execution_mode=raw_exec, autonomy_level=autonomy_val),
                allowed_asset_ids=bound_list,
                allowed_repo_ids=repo_list,
            )
        return ControlPlaneAgentRecord(
            id=r["id"],
            name=r["name"],
            role=r["role"],
            description=r["description"] or "",
            enabled=bool(r["enabled"]),
            status=r["status"],
            execution_mode=raw_exec,
            brain_preference=brain_pref,
            trigger_mode=r["trigger_mode"] if "trigger_mode" in keys and r["trigger_mode"] else "every_tick",
            interval_minutes=int(r["interval_minutes"]) if "interval_minutes" in keys and r["interval_minutes"] else 60,
            autonomy_level=autonomy_val,
            capabilities=caps_list,
            bound_asset_ids=bound_list,
            target_repo_ids=repo_list,
            permission_policy=perm_policy,
            is_builtin=bool(r["is_builtin"]) if "is_builtin" in keys else (r["role"] in ("conductor", "llm_governor", "app_upgrader", "reliability")),
            last_run_at=r["last_run_at"],
            last_summary=r["last_summary"] or "",
            run_count=int(r["run_count"]),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    async def upsert_control_plane_agent(self, agent: ControlPlaneAgentRecord) -> ControlPlaneAgentRecord:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO control_plane_agents (
                  id, name, role, description, enabled, status, execution_mode, brain_preference,
                  trigger_mode, interval_minutes, autonomy_level, capabilities_json,
                  bound_asset_ids_json, target_repo_ids_json, permission_policy_json, is_builtin,
                  last_run_at, last_summary, run_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  name=excluded.name,
                  role=excluded.role,
                  description=excluded.description,
                  enabled=excluded.enabled,
                  status=excluded.status,
                  execution_mode=excluded.execution_mode,
                  brain_preference=excluded.brain_preference,
                  trigger_mode=excluded.trigger_mode,
                  interval_minutes=excluded.interval_minutes,
                  autonomy_level=excluded.autonomy_level,
                  capabilities_json=excluded.capabilities_json,
                  bound_asset_ids_json=excluded.bound_asset_ids_json,
                  target_repo_ids_json=excluded.target_repo_ids_json,
                  permission_policy_json=excluded.permission_policy_json,
                  is_builtin=excluded.is_builtin,
                  last_run_at=excluded.last_run_at,
                  last_summary=excluded.last_summary,
                  run_count=excluded.run_count,
                  updated_at=excluded.updated_at
                """,
                (
                    agent.id,
                    agent.name,
                    agent.role,
                    agent.description,
                    int(agent.enabled),
                    agent.status,
                    agent.execution_mode,
                    agent.brain_preference,
                    agent.trigger_mode,
                    int(agent.interval_minutes),
                    agent.autonomy_level,
                    json.dumps(agent.capabilities),
                    json.dumps(agent.bound_asset_ids),
                    json.dumps(agent.target_repo_ids),
                    json.dumps(agent.permission_policy.model_dump()),
                    int(agent.is_builtin),
                    agent.last_run_at,
                    agent.last_summary,
                    int(agent.run_count),
                    agent.created_at,
                    agent.updated_at,
                ),
            )
            await self.conn.commit()
        return agent

    async def list_control_plane_agents(self) -> list[ControlPlaneAgentRecord]:
        cur = await self.conn.execute(
            """
            SELECT * FROM control_plane_agents
            ORDER BY CASE role
              WHEN 'conductor' THEN 0
              WHEN 'llm_governor' THEN 1
              WHEN 'app_upgrader' THEN 2
              WHEN 'reliability' THEN 3
              ELSE 4
            END, created_at ASC
            """
        )
        return [self._row_to_cp_agent(r) for r in await cur.fetchall()]

    async def get_control_plane_agent(self, agent_id: str) -> ControlPlaneAgentRecord | None:
        cur = await self.conn.execute("SELECT * FROM control_plane_agents WHERE id = ?", (agent_id,))
        r = await cur.fetchone()
        return self._row_to_cp_agent(r) if r else None

    async def delete_control_plane_agent(self, agent_id: str) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute("DELETE FROM control_plane_agents WHERE id = ?", (agent_id,))
            await self.conn.commit()
            return (cur.rowcount or 0) > 0

    def _row_to_cp_quota(self, r: aiosqlite.Row) -> ControlPlaneQuotaPolicyRecord:
        return ControlPlaneQuotaPolicyRecord(
            brain_id=r["brain_id"],
            provider=r["provider"] or "",
            display_name=r["display_name"] or r["brain_id"],
            enabled=bool(r["enabled"]),
            daily_token_limit=int(r["daily_token_limit"]) if r["daily_token_limit"] is not None else None,
            rolling_5h_token_limit=(
                int(r["rolling_5h_token_limit"]) if r["rolling_5h_token_limit"] is not None else None
            ),
            daily_cost_limit_usd=(
                float(r["daily_cost_limit_usd"]) if r["daily_cost_limit_usd"] is not None else None
            ),
            soft_reserve_pct=float(r["soft_reserve_pct"]),
            hard_reserve_pct=float(r["hard_reserve_pct"]),
            live_remaining_pct=(
                float(r["live_remaining_pct"]) if r["live_remaining_pct"] is not None else None
            ),
            live_window_label=r["live_window_label"] or "",
            live_reset_at=r["live_reset_at"],
            tokens_used_24h=int(r["tokens_used_24h"]),
            tokens_used_5h=int(r["tokens_used_5h"]),
            cost_used_24h_usd=float(r["cost_used_24h_usd"]),
            effective_remaining_pct=float(r["effective_remaining_pct"]),
            state=r["state"],
            last_probed_at=r["last_probed_at"],
            updated_at=r["updated_at"],
        )

    async def upsert_control_plane_quota(
        self, policy: ControlPlaneQuotaPolicyRecord
    ) -> ControlPlaneQuotaPolicyRecord:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO control_plane_quota_policies (
                  brain_id, provider, display_name, enabled, daily_token_limit,
                  rolling_5h_token_limit, daily_cost_limit_usd, soft_reserve_pct,
                  hard_reserve_pct, live_remaining_pct, live_window_label, live_reset_at,
                  tokens_used_24h, tokens_used_5h, cost_used_24h_usd,
                  effective_remaining_pct, state, last_probed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(brain_id) DO UPDATE SET
                  provider=excluded.provider,
                  display_name=excluded.display_name,
                  enabled=excluded.enabled,
                  daily_token_limit=excluded.daily_token_limit,
                  rolling_5h_token_limit=excluded.rolling_5h_token_limit,
                  daily_cost_limit_usd=excluded.daily_cost_limit_usd,
                  soft_reserve_pct=excluded.soft_reserve_pct,
                  hard_reserve_pct=excluded.hard_reserve_pct,
                  live_remaining_pct=excluded.live_remaining_pct,
                  live_window_label=excluded.live_window_label,
                  live_reset_at=excluded.live_reset_at,
                  tokens_used_24h=excluded.tokens_used_24h,
                  tokens_used_5h=excluded.tokens_used_5h,
                  cost_used_24h_usd=excluded.cost_used_24h_usd,
                  effective_remaining_pct=excluded.effective_remaining_pct,
                  state=excluded.state,
                  last_probed_at=excluded.last_probed_at,
                  updated_at=excluded.updated_at
                """,
                (
                    policy.brain_id,
                    policy.provider,
                    policy.display_name,
                    int(policy.enabled),
                    policy.daily_token_limit,
                    policy.rolling_5h_token_limit,
                    policy.daily_cost_limit_usd,
                    float(policy.soft_reserve_pct),
                    float(policy.hard_reserve_pct),
                    policy.live_remaining_pct,
                    policy.live_window_label,
                    policy.live_reset_at,
                    int(policy.tokens_used_24h),
                    int(policy.tokens_used_5h),
                    float(policy.cost_used_24h_usd),
                    float(policy.effective_remaining_pct),
                    policy.state,
                    policy.last_probed_at,
                    policy.updated_at or datetime.now(UTC).isoformat(),
                ),
            )
            await self.conn.commit()
        return policy

    async def list_control_plane_quotas(self) -> list[ControlPlaneQuotaPolicyRecord]:
        cur = await self.conn.execute(
            "SELECT * FROM control_plane_quota_policies ORDER BY effective_remaining_pct ASC, brain_id ASC"
        )
        return [self._row_to_cp_quota(r) for r in await cur.fetchall()]

    async def get_control_plane_quota(self, brain_id: str) -> ControlPlaneQuotaPolicyRecord | None:
        cur = await self.conn.execute(
            "SELECT * FROM control_plane_quota_policies WHERE brain_id = ?", (brain_id,)
        )
        r = await cur.fetchone()
        return self._row_to_cp_quota(r) if r else None

    def _row_to_cp_action(self, r: aiosqlite.Row) -> ControlPlaneActionRecord:
        try:
            meta = json.loads(r["metadata_json"] or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except Exception:
            meta = {}
        return ControlPlaneActionRecord(
            id=r["id"],
            agent_id=r["agent_id"],
            goal_id=r["goal_id"],
            action_kind=r["action_kind"],
            severity=r["severity"],
            title=r["title"],
            detail=r["detail"] or "",
            status=r["status"],
            campaign_id=r["campaign_id"],
            worktree_branch=r["worktree_branch"],
            verification_status=r["verification_status"],
            metadata=meta,
            created_at=r["created_at"],
            resolved_at=r["resolved_at"],
        )

    async def insert_control_plane_action(
        self, action: ControlPlaneActionRecord
    ) -> ControlPlaneActionRecord:
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO control_plane_actions (
                  id, agent_id, goal_id, action_kind, severity, title, detail,
                  status, campaign_id, worktree_branch, verification_status,
                  metadata_json, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action.id,
                    action.agent_id,
                    action.goal_id,
                    action.action_kind,
                    action.severity,
                    action.title,
                    action.detail,
                    action.status,
                    action.campaign_id,
                    action.worktree_branch,
                    action.verification_status,
                    json.dumps(action.metadata),
                    action.created_at or datetime.now(UTC).isoformat(),
                    action.resolved_at,
                ),
            )
            await self.conn.commit()
        return action

    async def update_control_plane_action(
        self,
        action_id: str,
        *,
        status: str | None = None,
        detail: str | None = None,
        campaign_id: str | None = None,
        worktree_branch: str | None = None,
        verification_status: str | None = None,
        metadata: dict[str, Any] | None = None,
        resolved_at: str | None = None,
    ) -> ControlPlaneActionRecord | None:
        cur_rec = await self.get_control_plane_action(action_id)
        if cur_rec is None:
            return None
        new_status = status if status is not None else cur_rec.status
        new_detail = detail if detail is not None else cur_rec.detail
        new_campaign = campaign_id if campaign_id is not None else cur_rec.campaign_id
        new_branch = worktree_branch if worktree_branch is not None else cur_rec.worktree_branch
        new_ver = verification_status if verification_status is not None else cur_rec.verification_status
        new_meta = metadata if metadata is not None else cur_rec.metadata
        new_res = resolved_at if resolved_at is not None else cur_rec.resolved_at
        async with self._write_lock:
            await self.conn.execute(
                """
                UPDATE control_plane_actions
                SET status = ?, detail = ?, campaign_id = ?, worktree_branch = ?,
                    verification_status = ?, metadata_json = ?, resolved_at = ?
                WHERE id = ?
                """,
                (
                    new_status,
                    new_detail,
                    new_campaign,
                    new_branch,
                    new_ver,
                    json.dumps(new_meta),
                    new_res,
                    action_id,
                ),
            )
            await self.conn.commit()
        return await self.get_control_plane_action(action_id)

    async def get_control_plane_action(self, action_id: str) -> ControlPlaneActionRecord | None:
        cur = await self.conn.execute(
            "SELECT * FROM control_plane_actions WHERE id = ?", (action_id,)
        )
        r = await cur.fetchone()
        return self._row_to_cp_action(r) if r else None

    async def list_control_plane_actions(
        self,
        *,
        limit: int = 50,
        action_kind: str | None = None,
        status: str | None = None,
    ) -> list[ControlPlaneActionRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if action_kind:
            clauses.append("action_kind = ?")
            params.append(action_kind)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 200)))
        cur = await self.conn.execute(
            f"SELECT * FROM control_plane_actions {where} ORDER BY created_at DESC LIMIT ?",
            params,
        )
        return [self._row_to_cp_action(r) for r in await cur.fetchall()]

    async def get_brain_usage_window(self, hours: int = 24) -> dict[str, dict[str, Any]]:
        """Aggregate token & USD usage by normalized brain_id over the past N hours."""
        cutoff = (datetime.now(UTC) - timedelta(hours=max(1, hours))).isoformat()
        cur = await self.conn.execute(
            """
            SELECT brain_id, runner_cli, COALESCE(total_tokens, 0) AS tok, COALESCE(total_cost_usd, 0.0) AS cost
            FROM runs
            WHERE started_at >= ?
            """,
            (cutoff,),
        )
        agg: dict[str, dict[str, Any]] = {}
        for r in await cur.fetchall():
            bid = (r["brain_id"] or "").strip()
            if not bid and r["runner_cli"]:
                bid = f"cli:{str(r['runner_cli']).strip()}"
            if not bid:
                continue
            slot = agg.setdefault(bid, {"tokens": 0, "cost_usd": 0.0, "runs": 0})
            slot["tokens"] += int(r["tok"] or 0)
            slot["cost_usd"] += float(r["cost"] or 0.0)
            slot["runs"] += 1
        return agg
