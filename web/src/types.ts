export type AssetKind = "skill" | "subagent" | "instruction" | "cli-engine";
export type AssetScope = "repo" | "workspace" | "global" | "registry";
export type LinkMode = "symlink" | "copy";
export type DriftStatus =
  | "in_sync"
  | "source_updated"
  | "locally_modified"
  | "broken_symlink"
  | "untracked";
export type IsolationMode = "direct" | "worktree";
export type ExecMode = "stream" | "pty";
export type RunStatus =
  | "queued"
  | "running"
  | "awaiting_input"
  | "succeeded"
  | "failed"
  | "cancelled";
export type TargetConvention = "agents" | "claude" | "both";

export interface RepoInfo {
  id: string;
  name: string;
  path: string;
  is_git: boolean;
  git_branch: string | null;
  git_dirty: boolean;
  git_remote: string | null;
  stack: string[];
  readme_excerpt: string | null;
  asset_counts: Record<string, number>;
  last_scanned_at: string;
}

export interface EngineInputSpec {
  type: "repo" | "path" | "string" | "enum" | "boolean" | "integer";
  label?: string;
  description?: string;
  required: boolean;
  default?: unknown;
  values?: string[];
}

export interface AssetInfo {
  id: string;
  kind: AssetKind;
  name: string;
  description: string;
  repo_id: string | null;
  repo_name: string | null;
  scope: AssetScope;
  path: string;
  content_sha256: string | null;
  symlink_target: string | null;
  symlink_broken: boolean;
  metadata: Record<string, unknown>;
  drift_status: DriftStatus | null;
  link_id: string | null;
  link_source_path: string | null;
  last_scanned_at: string;
}

export interface AssetLinkInfo {
  id: string;
  source_asset_id: string;
  source_path: string;
  target_repo_id: string | null;
  target_path: string;
  mode: LinkMode;
  copied_sha256: string | null;
  drift_status: DriftStatus;
  created_at: string;
}

export interface RunnerAdapterInfo {
  id: string;
  name: string;
  kind: "cli-engine" | "coding-cli";
  available: boolean;
  executable: string | null;
  version: string | null;
  supports_pty: boolean;
  supports_stream: boolean;
}

export interface ServiceStatusInfo {
  platform: string;
  unit_path: string;
  installed: boolean;
  enabled: boolean;
  active: boolean;
  linger_enabled: boolean | null;
}

export interface ScheduleRecord {
  id: string;
  name: string;
  cron_expr: string;
  enabled: boolean;
  template_id: string | null;
  asset_id: string | null;
  adapter: "cli-engine" | "coding-cli";
  runner_cli: string | null;
  target_repo_id: string | null;
  target_path: string | null;
  prompt: string;
  inputs: Record<string, unknown>;
  ephemeral_asset_ids: string[];
  isolation_mode: IsolationMode | null;
  env_profile: string | null;
  load_target_dotenv: boolean;
  auto_approve: boolean;
  last_run_id: string | null;
  last_run_at: string | null;
  next_run_at: string | null;
  run_count: number;
  created_at: string;
  updated_at: string;
}

export interface TemplateRecord {
  id: string;
  name: string;
  description: string;
  asset_id: string | null;
  adapter: "cli-engine" | "coding-cli";
  runner_cli: string | null;
  target_repo_id: string | null;
  target_path: string | null;
  prompt: string;
  inputs: Record<string, unknown>;
  ephemeral_asset_ids: string[];
  isolation_mode: IsolationMode | null;
  exec_mode: ExecMode;
  env_profile: string | null;
  load_target_dotenv: boolean;
  auto_approve: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceRootDetail {
  path: string;
  exists: boolean;
  repo_count: number;
}

export interface WorkspaceConfigInfo {
  roots: string[];
  root_details: WorkspaceRootDetail[];
  include_global_dirs: boolean;
  global_dirs: string[];
  config_path: string;
  needs_onboarding: boolean;
  onboarding_completed: boolean;
  suggested_dirs: string[];
}

export interface DirectoryBrowseItem {
  name: string;
  path: string;
  is_git: boolean;
  already_monitored: boolean;
}

export interface DirectoryBrowseResponse {
  current_path: string;
  parent_path: string | null;
  entries: DirectoryBrowseItem[];
}

export interface HealthStatus {
  status: string;
  version: string;
  roots: string[];
  global_dirs: string[];
  runners: RunnerAdapterInfo[];
  langfuse_url: string | null;
  langfuse_reachable: boolean;
  active_runs: number;
  active_schedules: number;
  needs_onboarding?: boolean;
  service_status: ServiceStatusInfo | null;
}

export interface RunEvent {
  seq: number;
  ts: string;
  turn: number;
  kind:
    | "lifecycle"
    | "user"
    | "session"
    | "thinking"
    | "assistant"
    | "tool_start"
    | "tool_end"
    | "usage"
    | "error"
    | "result"
    | "raw";
  text: string;
  data: Record<string, unknown>;
}

export interface RunRecord {
  id: string;
  asset_id: string | null;
  asset_name: string;
  adapter: string;
  runner_cli: string | null;
  target_repo_id: string | null;
  target_path: string;
  isolation_mode: IsolationMode;
  worktree_path: string | null;
  worktree_branch: string | null;
  exec_mode: ExecMode;
  status: RunStatus;
  command_argv: string[];
  inputs: Record<string, unknown>;
  env_profile: string | null;
  exit_code: number | null;
  log_path: string;
  artifact_dir: string;
  langfuse_url: string | null;
  session_id: string | null;
  turn_count: number;
  awaiting_input_prompt: string | null;
  total_tokens: number | null;
  total_cost_usd: number | null;
  started_at: string;
  finished_at: string | null;
}

export interface ArtifactItem {
  relpath: string;
  size_bytes: number;
  kind: string;
}

export interface WorktreeDiffInfo {
  run_id: string;
  worktree_path: string | null;
  branch: string | null;
  has_changes: boolean;
  files: string[];
  diff: string;
}

export interface EnvProfileSummary {
  name: string;
  path: string;
  keys: string[];
}
