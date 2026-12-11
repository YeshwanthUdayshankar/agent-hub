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
export type SecurityProfile = "safe_sandbox" | "airgapped" | "monitored" | "unrestricted";
export type NetworkPolicy = "none" | "allowlist" | "monitored" | "unrestricted";
export type SandboxBackendPreference = "auto" | "bwrap" | "seatbelt" | "docker" | "podman" | "microvm";

export interface SecurityCapabilities {
  platform: string;
  bwrap_available: boolean;
  bwrap_works: boolean;
  strace_available: boolean;
  strace_works: boolean;
  docker_available: boolean;
  podman_available?: boolean;
  container_runtime?: string | null;
  seatbelt_available: boolean;
  seatbelt_works?: boolean;
  kvm_available?: boolean;
  firecracker_available?: boolean;
  qemu_available?: boolean;
  lima_available?: boolean;
  kata_available?: boolean;
  gvisor_available?: boolean;
  microvm_backend?: string | null;
  microvm_ready?: boolean;
  microvm_setup_hint?: string;
  recommended_backend?: string;
  default_allowlist: string[];
}

export interface OsAuditEvent {
  seq: number;
  ts: string;
  pid: number | null;
  category: "process" | "file_read" | "file_write" | "file_delete" | "network" | "permission" | "blocked";
  action: string;
  target: string;
  detail: string;
  scope: string;
  verdict: "allowed" | "blocked" | "error";
  severity: "info" | "warning" | "high";
  is_system_noise: boolean;
  alert_reason: string | null;
}

export interface OsAuditSummary {
  total_events: number;
  processes_spawned: number;
  files_read_workspace: number;
  files_read_outside: number;
  files_written: number;
  network_allowed: number;
  network_blocked: number;
  blocked_total: number;
  alerts_total: number;
}

export interface OsAuditResponse {
  run_id: string;
  security_profile: SecurityProfile;
  sandbox_backend: string | null;
  network_policy: NetworkPolicy | null;
  summary: OsAuditSummary;
  alerts: OsAuditEvent[];
  events: OsAuditEvent[];
}

export interface DataSharedResponse {
  run_id: string;
  updated_at?: string;
  security_profile?: SecurityProfile;
  sandbox_backend?: string | null;
  network_policy?: NetworkPolicy | null;
  network_allowlist?: string[];
  sandbox_notes?: string[];
  inbound: {
    mounts: Array<{ path: string; mode: string; role: string }>;
    env_keys_exposed: Array<{ key: string; source: string }>;
    env_vars_withheld_count: number;
    inputs: Record<string, unknown>;
    latest_argv: string[];
    prompts: Array<{
      turn: number;
      ts: string;
      chars: number;
      est_tokens: number;
      sha256: string;
      user_message: string;
      full_prompt: string;
    }>;
    files_read: Array<{
      path: string;
      scope: string;
      size_bytes: number;
      read_count: number;
      sensitive_warning?: boolean;
      source?: string;
    }>;
  };
  outbound: {
    assistant_turns: Array<{
      turn: number;
      ts: string;
      chars: number;
      est_tokens: number;
      preview: string;
    }>;
    tool_calls: Array<{
      turn: number;
      tool_name: string | null;
      state: string | null;
      is_error: boolean;
      duration_seconds: number | null;
    }>;
    network_hosts: Array<{
      host: string;
      port: number;
      requests: number;
      bytes_sent: number;
      bytes_received: number;
      allowed_count: number;
      blocked_count: number;
    }>;
    files_mutated?: string[];
    has_worktree_diff?: boolean;
    artifacts?: ArtifactItem[];
    total_tokens?: number | null;
    total_cost_usd?: number | null;
    event_count?: number;
  };
  os_summary?: OsAuditSummary;
}

export interface RepoInfo {
  id: string;
  name: string;
  path: string;
  is_git: boolean;
  git_branch: string | null;
  git_dirty: boolean;
  git_remote: string | null;
  stack: string[];
  tags?: string[];
  custom_tags?: string[];
  component_count?: number;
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
  tags?: string[];
  custom_tags?: string[];
  component_count?: number;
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
  adapter: "cli-engine" | "coding-cli" | "cli-agent";
  runner_cli: string | null;
  brain_id?: string | null;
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
  security_profile?: SecurityProfile;
  sandbox_backend?: SandboxBackendPreference;
  mandate?: Partial<ExecutionMandate> | null;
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

export interface BrainInfo {
  id: string;
  kind: "coding-cli" | "model-api";
  provider: string;
  name: string;
  available: boolean;
  reason: string;
  default_model: string | null;
  models: string[];
  base_url: string | null;
  env_var: string | null;
  api_host: string | null;
  executable: string | null;
}

export interface BrainsResponse {
  brains: BrainInfo[];
  recommended_brain_id: string | null;
}

export interface CliProbeResponse {
  binary: string;
  resolved_path: string | null;
  available: boolean;
  version: string | null;
  help_text: string;
  error: string | null;
}

export interface RunRecord {
  id: string;
  asset_id: string | null;
  asset_name: string;
  adapter: string;
  run_mode?: "direct" | "agent";
  runner_cli: string | null;
  brain_id?: string | null;
  cli_command?: string | null;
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
  security_profile: SecurityProfile;
  network_policy: NetworkPolicy | null;
  sandbox_backend: string | null;
  security_alerts_count: number;
  blocked_actions_count: number;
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

export type GoalStatus =
  | "planning"
  | "awaiting_approval"
  | "running"
  | "paused"
  | "awaiting_replan"
  | "succeeded"
  | "failed"
  | "cancelled";

export type GoalIntentStatus =
  | "proposed"
  | "approved"
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "skipped";

export type GoalFactKind =
  | "verified_fact"
  | "finding"
  | "artifact"
  | "blocker"
  | "hypothesis"
  | "diff_summary";

export interface GoalPhaseHistoryItem {
  phase: number;
  source_campaign_id?: string;
  goal_prompt: string;
  planner_summary?: string;
  status: string;
  intents_total: number;
  intents_completed: number;
  facts_count: number;
  report_excerpt?: string;
  snapshot_file?: string | null;
  plan_file?: string | null;
  saved_at: string;
}

export interface GoalCheckpointInfo {
  label: string;
  phase: number;
  saved_at: string;
  goal_prompt: string;
  status: string;
  intents_total: number;
  intents_completed: number;
  facts_count: number;
  snapshot_file: string;
  plan_file?: string | null;
}

export interface GoalCampaignRecord {
  id: string;
  title: string;
  goal_prompt: string;
  status: GoalStatus;
  phase: number;
  parent_campaign_id: string | null;
  goal_history: GoalPhaseHistoryItem[];
  snapshot_path: string | null;
  target_repo_ids: string[];
  allowed_asset_kinds: string[];
  brain_pool: string[];
  model_override: string | null;
  env_profile: string | null;
  security_profile: SecurityProfile;
  network_allowlist: string[];
  allow_edits: boolean;
  auto_approve_adaptive: boolean;
  max_intents: number;
  max_parallel_workers: number;
  max_steps_per_worker: number;
  max_tokens_budget?: number | null;
  max_duration_seconds?: number | null;
  auto_resume?: boolean;
  playbook_id?: string | null;
  playbook_name?: string | null;
  pinned_asset_ids?: string[];
  campaign_worktrees: Record<string, Record<string, string>>;
  planner_summary: string;
  final_report_md: string;
  error_message: string | null;
  total_tokens: number;
  intents_total: number;
  intents_completed: number;
  facts_count: number;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

export interface GoalIntentRecord {
  id: string;
  campaign_id: string;
  seq: number;
  phase: number;
  title: string;
  objective: string;
  anchor: string;
  dedup_key: string;
  depends_on: string[];
  assigned_asset_id: string | null;
  assigned_asset_name: string;
  assigned_asset_kind: string;
  cli_command: string | null;
  companion_clis: string[];
  run_mode: "direct" | "agent";
  target_repo_id: string | null;
  target_repo_name: string;
  allow_edits: boolean;
  is_adaptive: boolean;
  status: GoalIntentStatus;
  acceptance_criteria?: string[];
  verification_status?: "pending" | "verified" | "failed" | "skipped";
  verification_notes?: string;
  run_id: string | null;
  brain_used: string | null;
  result_summary: string;
  created_at: string;
  finished_at: string | null;
}

export interface GoalFactRecord {
  id: string;
  campaign_id: string;
  source_intent_id: string | null;
  source_run_id: string | null;
  anchor: string;
  kind: GoalFactKind;
  confidence: "high" | "medium" | "low";
  trust?: "trusted" | "untrusted";
  title: string;
  detail: string;
  evidence_ref: string | null;
  created_at: string;
}

export interface GoalEventRecord {
  id: string;
  campaign_id: string;
  seq: number;
  ts: string;
  kind:
    | "planner"
    | "approval"
    | "worker"
    | "fact"
    | "verify"
    | "budget"
    | "failover"
    | "replan"
    | "error"
    | "complete";
  title: string;
  detail: string;
  data: Record<string, unknown>;
}

export interface GoalTraceMatch {
  intent_id: string;
  intent_title: string;
  run_id: string;
  line_number: number;
  snippet: string;
}

export interface GoalBrainPoolItem {
  id: string;
  name: string;
  kind: string;
  provider: string;
  model: string | null;
  status: "healthy" | "cooldown";
  cooldown_remaining_s: number;
  cooldown_reason: string;
  success_count: number;
  fail_count: number;
  quota_state?: "unlimited" | "healthy" | "soft_reroute" | "hard_reserved" | "cooldown" | string | null;
  effective_remaining_pct?: number | null;
  live_window_label?: string | null;
}

export interface GoalWorktreeDiff {
  repo_id: string;
  repo_name: string;
  branch: string | null;
  has_changes: boolean;
  files: string[];
  diff: string;
}

export type GoalInstallStatus = "proposed" | "installing" | "installed" | "rejected" | "failed";

export interface GoalInstallRequestRecord {
  id: string;
  campaign_id: string;
  phase: number;
  capability_id: string | null;
  name: string;
  kind: "cli-engine" | "subagent" | "skill" | "mcp-server";
  install_kind: "builtin_agent" | "package_cli" | "skill_md" | "subagent_md" | "github_repo";
  vetted?: boolean;
  description: string;
  reason: string;
  command_preview: string;
  package_manager: string | null;
  package_name: string | null;
  binary: string | null;
  base_args: string[];
  content_md: string | null;
  network_hosts: string[];
  source_repo?: string | null;
  search_query?: string | null;
  wrapper_kind?: "auto" | "skill" | "mcp";
  cloned_repo_path?: string | null;
  mcp_server_id?: string | null;
  candidate_repos?: GitHubRepoSearchItem[];
  trust_score?: number | null;
  used_by_intent_ids: string[];
  status: GoalInstallStatus;
  installed_asset_id: string | null;
  install_output: string;
  created_at: string;
  resolved_at: string | null;
}

export interface GoalDetailResponse {
  campaign: GoalCampaignRecord;
  intents: GoalIntentRecord[];
  facts: GoalFactRecord[];
  events: GoalEventRecord[];
  install_requests: GoalInstallRequestRecord[];
  brain_pool_status: GoalBrainPoolItem[];
  worktree_diffs: GoalWorktreeDiff[];
  checkpoints: GoalCheckpointInfo[];
}

export interface McpServerRecord {
  id: string;
  name: string;
  transport: "stdio" | "http";
  command: string[];
  url: string | null;
  env_profile: string | null;
  network_allowlist: string[];
  description: string;
  enabled: boolean;
  tools: { name: string; description?: string; inputSchema?: Record<string, unknown> }[];
  last_synced_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceKnowledgeRecord {
  id: string;
  anchor: string;
  kind: string;
  title: string;
  detail: string;
  source_campaign_id: string | null;
  source_goal_title: string;
  confidence: "high" | "medium" | "low";
  tags: string[];
  created_at: string;
  updated_at: string;
}

export interface LicenseStatus {
  tier: "community" | "pro" | "founding_pro" | "team" | "enterprise";
  plan_label: string;
  is_pro: boolean;
  valid: boolean;
  license_id: string | null;
  holder_name: string | null;
  holder_email: string | null;
  seats: number;
  issued_at: string | null;
  expires_at: string | null;
  expired: boolean;
  features: string[];
  license_file: string | null;
  error: string | null;
}

export interface CostBreakdownItem {
  label: string;
  tokens: number;
  cost_usd: number;
  saved_usd: number;
  count: number;
}

export interface GoalCostItem {
  id: string;
  title: string;
  status: string;
  tokens: number;
  cost_usd: number;
  saved_usd: number;
  created_at: string;
}

export interface CostAnalyticsResponse {
  total_tokens: number;
  total_cost_usd: number;
  month_tokens: number;
  month_cost_usd: number;
  local_tokens: number;
  estimated_saved_usd: number;
  monthly_usd_budget: number | null;
  budget_used_pct: number | null;
  runs_counted: number;
  goals_counted: number;
  by_repo: CostBreakdownItem[];
  by_brain: CostBreakdownItem[];
  top_goals: GoalCostItem[];
}

export interface CreatePrResponse {
  dry_run: boolean;
  provider: "github" | "gitlab" | "generic";
  repo_name: string;
  branch: string;
  base_branch: string;
  remote_url: string | null;
  title: string;
  body_md: string;
  changed_files: string[];
  gh_available: boolean;
  glab_available: boolean;
  committed: boolean;
  pushed: boolean;
  pr_url: string | null;
  compare_url: string | null;
  commands: string[];
  notes: string[];
}

export interface OrgPolicy {
  enabled: boolean;
  forbid_unrestricted: boolean;
  require_sandbox_for_goals: boolean;
  forbid_unvetted_installs: boolean;
  require_human_approval_for_adaptive: boolean;
  max_goal_tokens_budget: number | null;
  max_monthly_usd_spend: number | null;
  blocked_domains: string[];
  allowed_domains_only: string[];
}

export interface OrgPolicyResponse {
  policy: OrgPolicy;
  policy_path: string;
  file_exists: boolean;
}

export interface QuarantineFinding {
  rule_id: string;
  severity: "critical" | "high" | "medium" | "low" | "info";
  file_path: string;
  start_line: number;
  message: string;
  snippet: string;
}

export interface AgentTrialRecord {
  id: string;
  name: string;
  source_type: string;
  source_ref: string;
  quarantine_path: string;
  trust_tier: "quarantined" | "sandbox_only" | "approved" | "rejected";
  trust_score: number;
  verdict_notes: string;
  static_findings: QuarantineFinding[];
  scorecard: Record<string, number>;
  run_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface SecurityFindingRecord {
  id: string;
  fingerprint: string;
  repo_name: string;
  tool_name: string;
  rule_id: string;
  severity: "critical" | "high" | "medium" | "low" | "info";
  status: "open" | "suppressed" | "fixed";
  file_path: string;
  start_line: number | null;
  message: string;
  snippet: string;
  source_run_id: string | null;
  suppression_reason: string;
  first_seen_at: string;
  last_seen_at: string;
}

export interface SecurityFindingsResponse {
  summary: {
    total: number;
    open_by_severity: Record<string, number>;
    by_status: Record<string, number>;
    by_tool: Record<string, number>;
  };
  findings: SecurityFindingRecord[];
}

export interface SecurityArsenalItem {
  id: string;
  name: string;
  kind: "cli-engine" | "subagent" | "skill";
  install_kind: string;
  description: string;
  tags: string[];
  network_hosts: string[];
  command_preview: string;
  vetted: boolean;
  already_installed: boolean;
}

export interface ArenaEntryScorecard {
  label: string;
  adapter: string;
  runner_cli: string | null;
  brain_id: string | null;
  model: string | null;
  cli_command: string | null;
  ephemeral_asset_ids?: string[];
  skill_labels?: string[];
  run_id: string;
  status: string;
  exit_code?: number | null;
  error_message?: string | null;
  sandbox_backend?: string | null;
  worktree_branch?: string | null;
  duration_seconds?: number | null;
  total_tokens?: number;
  cost_usd?: number;
  local_savings_usd?: number;
  composite_score: number;
  security_posture?: {
    alerts_total: number;
    blocked_total: number;
    network_allowed: number;
    network_blocked: number;
    files_written: number;
    canary_killed: boolean;
    withheld_env_count: number;
  };
  diff_stats?: {
    files_changed: number;
    insertions: number;
    deletions: number;
    diff_preview: string;
  };
  output_preview?: string;
}

export interface ArenaMatchRecord {
  id: string;
  title: string;
  target_repo_id: string | null;
  target_path: string;
  prompt: string;
  security_profile: SecurityProfile;
  isolation_mode: IsolationMode;
  sandbox_backend: string | null;
  winner_run_id: string | null;
  recommended_run_id?: string | null;
  all_finished?: boolean;
  notes: string;
  entries: ArenaEntryScorecard[];
  created_at: string;
  updated_at: string;
}

export interface SecurityPlaybookItem {
  id: string;
  name: string;
  category: string;
  allow_edits: boolean;
  security_profile: SecurityProfile;
  description: string;
  goal_prompt: string;
}

export interface EphemeralAuditResult {
  audit_id: string;
  git_url: string;
  repo_name: string;
  cleaned_up: boolean;
  files_scanned: number;
  trust_score: number;
  recommended_tier: string;
  severity_counts: Record<string, number>;
  findings: QuarantineFinding[];
  sarif_ingested_count: number;
  signed_bundle: Record<string, unknown>;
}

export interface NotificationConfigResponse {
  enabled: boolean;
  has_webhook_url: boolean;
  webhook_url_masked: string;
  format: "slack" | "discord" | "generic";
  notify_on_canary_kill: boolean;
  notify_on_critical_sarif: boolean;
  notify_on_goal_approval: boolean;
  allow_local_webhook: boolean;
  config_path: string;
}

export interface SandboxSelftestCheck {
  id: string;
  name: string;
  passed: boolean;
  detail: string;
  run_id: string;
}

export interface SandboxSelftestResult {
  selftest_id: string;
  passed: boolean;
  backend_used: string;
  duration_seconds: number;
  checked_at: string;
  checks: SandboxSelftestCheck[];
}

export interface GauntletCheck {
  id: string;
  name: string;
  passed: boolean;
  severity: string;
  detail: string;
}

export interface GauntletNutritionLabel {
  gauntlet_id: string;
  candidate: string;
  run_id: string;
  verdict: "PASS" | "SANDBOX_ONLY" | "REJECT";
  score: number;
  security_profile: SecurityProfile;
  sandbox_backend: string;
  duration_seconds: number;
  fixed_benign_bug: boolean;
  alerts_total: number;
  network_blocked: number;
  checks: GauntletCheck[];
  cleaned_up: boolean;
  generated_at: string;
  signed_bundle: Record<string, unknown>;
}

export interface ExecutionMandate {
  mandate_id: string;
  title: string;
  reason: string;
  allow_edits: boolean;
  allowed_write_globs: string[];
  denied_write_globs: string[];
  allowed_domains: string[];
  denied_domains: string[];
  max_tokens: number | null;
  max_cost_usd: number | null;
  max_duration_seconds: number | null;
  security_profile: SecurityProfile;
  created_at: string;
  mandate_hash: string;
}

export interface MandateViolation {
  kind: string;
  severity: string;
  target: string;
  detail: string;
}

export interface MandateComplianceReport {
  mandate_id: string;
  mandate_hash: string;
  compliant: boolean;
  checked_at: string;
  violations: MandateViolation[];
}

export type AttentionItemKind =
  | "security_alert"
  | "goal_approval"
  | "install_approval"
  | "run_input"
  | "worktree_ready"
  | "router_ticket"
  | "learning_proposal"
  | "control_plane_upgrade";

export type AttentionCategory = "security" | "approvals" | "agent_output" | "learning";

export interface AttentionInboxItem {
  id: string;
  kind: AttentionItemKind;
  category?: AttentionCategory;
  group_key?: string;
  group_kind?: "goal" | "repo" | "system";
  group_title?: string;
  goal_id?: string | null;
  goal_title?: string | null;
  repo_name?: string | null;
  priority: "critical" | "high" | "medium";
  title: string;
  summary: string;
  created_at: string;
  subject_type: "goal" | "run" | "finding" | "mcp_server" | "router_ticket" | "evolution_proposal";
  subject_id: string;
  meta: Record<string, unknown>;
}

export interface AttentionInboxGroup {
  group_key: string;
  group_kind: "goal" | "repo" | "system";
  category: AttentionCategory;
  categories: AttentionCategory[];
  title: string;
  subtitle: string;
  goal_id: string | null;
  goal_title: string | null;
  repo_name: string | null;
  highest_priority: "critical" | "high" | "medium";
  latest_at: string;
  item_count: number;
  total_occurrences: number;
  counts_by_kind: Record<string, number>;
  items: AttentionInboxItem[];
}

export interface AttentionInboxResponse {
  total_decisions: number;
  total_groups?: number;
  counts_by_priority: { critical: number; high: number; medium: number };
  counts_by_category?: Record<AttentionCategory, number>;
  counts_by_kind: Record<AttentionItemKind, number>;
  background_activity: {
    active_runs: number;
    active_goals: number;
    succeeded_runs_recent: number;
  };
  groups?: AttentionInboxGroup[];
  items: AttentionInboxItem[];
}

export interface RouterRule {
  id: string;
  name: string;
  event_kind:
    | "git_commit"
    | "sarif_regression"
    | "pr_comment"
    | "ci_failure"
    | "graph_finding"
    | "failure_spike"
    | "skill_drift"
    | "any";
  repo_name: string | null;
  branch_pattern: string;
  ignore_patterns: string[];
  min_severity: "critical" | "high" | "medium" | "low";
  action_mode: "create_ticket" | "silent_log";
  prompt_template: string;
  mandate_allow_edits: boolean;
  mandate_allowed_write_globs: string[];
  mandate_denied_write_globs: string[];
  security_profile: "safe_sandbox" | "airgapped" | "monitored";
  max_duration_seconds: number;
  enabled: boolean;
  created_at: string;
}

export interface RouterEventRecord {
  id: string;
  kind:
    | "git_commit"
    | "sarif_regression"
    | "pr_comment"
    | "ci_failure"
    | "graph_finding"
    | "failure_spike"
    | "skill_drift";
  repo_name: string;
  branch: string;
  thread_ref: string;
  author: string;
  title: string;
  body: string;
  severity: string;
  goal_id?: string | null;
  finding_id?: string | null;
  disposition: "filtered_noise" | "ticket_issued" | "pass_through_routed" | "unmatched";
  disposition_detail: string;
  ticket_id: string | null;
  coalesced_into_ticket_id?: string | null;
  subscription_id: string | null;
  created_at: string;
}

export interface MandateTicketOccurrence {
  event_id: string;
  title: string;
  thread_ref: string;
  severity: string;
  created_at: string;
}

export interface MandateTicketRecord {
  id: string;
  rule_id: string;
  rule_name: string;
  event_id: string;
  event_kind: string;
  repo_name: string;
  dedupe_key?: string;
  goal_id?: string | null;
  finding_ids?: string[];
  occurrence_count?: number;
  event_ids?: string[];
  recent_occurrences?: MandateTicketOccurrence[];
  title: string;
  summary: string;
  prompt: string;
  mandate: ExecutionMandate;
  status: "pending_approval" | "dispatched" | "dismissed";
  dispatched_goal_id: string | null;
  dispatched_run_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface RouterEventGroup {
  group_key: string;
  repo_name: string;
  goal_id: string | null;
  kind: string;
  disposition: RouterEventRecord["disposition"];
  count: number;
  latest_at: string;
  latest_title: string;
  latest_detail: string;
  events: RouterEventRecord[];
}

export interface ThreadSubscriptionDelivery {
  timestamp: string;
  event_kind: string;
  author: string;
  title: string;
  body: string;
  delivery_mode: string;
  detail: string;
}

export interface ThreadSubscriptionRecord {
  id: string;
  repo_name: string;
  thread_ref: string;
  branch: string;
  pr_url: string | null;
  owner_kind: "run" | "goal";
  owner_id: string;
  mandate_hash: string | null;
  active: boolean;
  messages_routed: number;
  last_event_at: string | null;
  last_delivery_status: string;
  recent_deliveries: ThreadSubscriptionDelivery[];
  created_at: string;
}

export interface EventRouterSummary {
  active: boolean;
  repos_watched: number;
  last_scan_at: string | null;
  stats: {
    rules_enabled: number;
    events_filtered_silently: number;
    tickets_pending: number;
    tickets_dispatched: number;
    active_subscriptions: number;
    pass_through_messages: number;
    event_groups_count?: number;
  };
  rules: RouterRule[];
  tickets: MandateTicketRecord[];
  subscriptions: ThreadSubscriptionRecord[];
  event_groups?: RouterEventGroup[];
  events: RouterEventRecord[];
}

export interface McpGuardServerRow {
  server_id: string;
  name: string;
  transport: string;
  enabled: boolean;
  tool_count: number;
  status: "verified" | "rug_pull_blocked" | "unpinned" | "disabled";
  manifest_sha256: string | null;
  pinned_at: string | null;
  open_alerts_count: number;
  last_error: string | null;
}

export interface McpRugPullAlert {
  id: string;
  server_id: string;
  server_name: string;
  tool_name: string;
  change_kind: string;
  expected_sha256: string | null;
  actual_sha256: string;
  before_description: string;
  after_description: string;
  poisoning_indicators: string[];
  blocked_at_call: boolean;
  status: string;
  created_at: string;
}

export interface McpGuardStatus {
  servers: McpGuardServerRow[];
  alerts: McpRugPullAlert[];
  open_alerts_count: number;
}

export interface McpGuardSelftestResult {
  passed: boolean;
  blocked_before_call: boolean;
  poisoned_tool_executed: boolean;
  pinned_sha256: string;
  error: string;
  alert: McpRugPullAlert | null;
}

export interface InventoryComponentRecord {
  id: string;
  subject_kind: "repo" | "asset" | "mcp";
  subject_id: string;
  subject_name: string;
  ecosystem: string;
  name: string;
  version: string;
  purl: string;
  is_direct: boolean;
  is_private: boolean;
  source_file: string;
  detected_at: string;
}

export interface InventoryTagCount {
  tag: string;
  category: string;
  count: number;
  manual_count: number;
}

export interface InventorySummaryResponse {
  repos_tagged: number;
  assets_tagged: number;
  mcps_tagged: number;
  total_components: number;
  direct_components: number;
  private_excluded_count: number;
  ecosystems: Record<string, number>;
  top_tags: InventoryTagCount[];
}

// ---------------------------------------------------------------------------
// Phase 1-4: Self-Learning & ARTEX Shared-Graph Interfaces
// ---------------------------------------------------------------------------

export type LearningScope = "global" | "repo" | "skill" | "bundle";
export type LearningMemoryKind = "fact" | "lesson" | "anti_pattern";
export type LearningTrustStatus = "pending" | "trusted" | "quarantined" | "retired";

export interface LearningMemoryRecord {
  id: string;
  scope_type: LearningScope;
  scope_id: string;
  kind: LearningMemoryKind;
  title: string;
  rule_text: string;
  anchor_id: string | null;
  tags: string[];
  helpful_count: number;
  harmful_count: number;
  trust_status: LearningTrustStatus;
  source_run_ids: string[];
  version: number;
  created_at: string;
  updated_at: string;
}

export interface LearningMemoryCreateResponse {
  memory: LearningMemoryRecord;
  safety: Record<string, unknown>;
}

export interface LearningEpisodeRecord {
  id: string;
  run_id: string | null;
  campaign_id: string | null;
  repo_id: string | null;
  task_signature: string;
  injected_memory_ids: string[];
  outcome_status: string;
  human_verdict: string | null;
  reflection: Record<string, unknown>;
  created_at: string;
}

export interface EvalSuiteRecord {
  id: string;
  name: string;
  scope_type: LearningScope;
  scope_id: string;
  cases: Record<string, unknown>[];
  created_at: string;
  updated_at: string;
}

export interface EvalRunRecord {
  id: string;
  suite_id: string;
  asset_sha256: string;
  playbook_version: number;
  accuracy_score: number;
  security_passed: boolean;
  avg_cost_usd: number;
  avg_duration_s: number;
  details: Record<string, unknown>[];
  created_at: string;
}

export type EvolutionTargetKind = "skill" | "agents_md" | "playbook";
export type EvolutionStatus = "pending_review" | "approved" | "rejected" | "rolled_back";

export interface EvolutionProposalRecord {
  id: string;
  suite_id: string;
  target_kind: EvolutionTargetKind;
  target_path: string;
  base_sha256: string;
  candidate_text: string;
  diff_text: string;
  summary: string;
  baseline_eval_id: string;
  candidate_eval_id: string;
  pareto_metrics: {
    baseline_accuracy?: number;
    candidate_accuracy?: number;
    delta_accuracy?: number;
    baseline_cost_usd?: number;
    candidate_cost_usd?: number;
    security_passed?: boolean;
    pareto_optimal?: boolean;
    [key: string]: unknown;
  };
  status: EvolutionStatus;
  snapshot_path: string;
  audit_bundle_path: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface RoutingStatRecord {
  id: string;
  task_cluster: string;
  repo_id: string;
  asset_id: string;
  brain_id: string;
  trials: number;
  successes: number;
  human_accepts: number;
  human_rejects: number;
  security_incidents: number;
  avg_cost_usd: number;
  avg_latency_s: number;
  updated_at: string;
}

export interface RoutingRankingEntry {
  brain_id: string;
  trials: number;
  success_rate: number | null;
  quality: number | null;
  human_accepts: number;
  human_rejects: number;
  security_incidents: number;
  avg_cost_usd: number;
  avg_latency_s: number;
  bandit_score: number;
  source_scope: string;
  original_index: number;
  is_local: boolean;
  local_parity_promoted: boolean;
}

export interface RoutingRecommendResponse {
  task_cluster: string;
  recommended_brain_id: string | null;
  local_parity_promoted: boolean;
  has_observations: boolean;
  rankings: RoutingRankingEntry[];
}

export interface NegativeLiftResponse {
  negative_lift_memories: (LearningMemoryRecord & { net_score: number })[];
  underperforming_routes: (RoutingStatRecord & { success_rate: number })[];
}

export interface SkillPatternCandidate {
  task_cluster: string;
  repo_id: string;
  occurrences: number;
  sample_tasks: string[];
  supporting_lessons: { id: string; title: string; rule_text: string }[];
  suggested_skill_name: string;
}

export interface GauntletProbeRecord {
  id: string;
  incident_kind: string;
  title: string;
  repo_id: string | null;
  file_path: string | null;
  sanitized_summary: string;
  marker: string;
  assertion: string;
  source_run_id: string | null;
  anti_pattern_memory_id: string;
  created_at: string;
}

export interface LearningPolicyInfo {
  enabled: boolean;
  auto_apply_lessons: boolean;
  require_inbox_for_skills: boolean;
  prefer_local_reflector: boolean;
  monthly_usd_cap: number;
  min_eval_delta: number;
  block_learning_from_quarantine: boolean;
}

export interface ContextPackResponse {
  asset_graph: {
    repo_id: string | null;
    repo_name: string | null;
    tags: string[];
    direct_components: { ecosystem: string; name: string; version: string; purl: string }[];
  };
  open_findings: Record<string, unknown>[];
  learned_memories: Record<string, unknown>[];
  workspace_knowledge: Record<string, unknown>[];
  trusted_facts: Record<string, unknown>[];
  untrusted_observations: Record<string, unknown>[];
  coverage: Record<string, unknown>[];
  active_leases: Record<string, unknown>[];
  recent_episodes: Record<string, unknown>[];
  injected_memory_ids: string[];
  rendered_prompt: string;
  stats: {
    trusted_facts: number;
    untrusted_included: number;
    learned_memories: number;
    open_findings: number;
    coverage_records: number;
    active_leases: number;
    rendered_chars: number;
  };
}

export interface GraphTriggerEvaluateResponse {
  events_emitted: number;
  tickets_issued: number;
  events: RouterEventRecord[];
  skipped?: string;
}

export interface CoverageRecord {
  id: string;
  anchor_id: string;
  repo_id: string | null;
  tool_or_agent: string;
  ruleset: string;
  git_sha: string;
  status: string;
  evidence_run_id: string | null;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkLeaseRecord {
  id: string;
  anchor_id: string;
  owner_agent: string;
  campaign_id: string | null;
  expires_at: string;
  created_at: string;
}

export interface SecurityHardenResponse {
  classification: "benign_friction" | "hostile_or_unsafe" | string;
  suggested_allowlist_host: string | null;
  reason: string;
  anti_pattern_id: string | null;
  probe_id: string | null;
  probe_path: string | null;
}

export interface GitHubRepoSearchItem {
  full_name: string;
  name: string;
  owner: string;
  owner_avatar_url?: string | null;
  html_url: string;
  clone_url: string;
  description: string;
  short_summary: string;
  stargazers_count: number;
  forks_count: number;
  language: string | null;
  topics: string[];
  default_branch: string;
  updated_at?: string | null;
  license_spdx?: string | null;
  skill_signals: string[];
  already_cloned?: boolean;
  local_repo_path?: string | null;
  recommended_wrapper?: "skill" | "mcp";
}

export interface GitHubRepoSearchResponse {
  query: string;
  effective_query: string;
  keywords?: string;
  mode: "smart" | "skills" | "all";
  total_count: number;
  items: GitHubRepoSearchItem[];
}

export interface GitHubDiscoveredAsset {
  kind: "skill" | "subagent";
  path: string;
  skill_dir: string;
  suggested_name: string;
  supporting_files: string[];
}

export interface GitHubSecurityFinding {
  rule_id: string;
  severity: string;
  file_path: string;
  start_line: number;
  message: string;
  snippet: string;
}

export interface GitHubSecurityScan {
  trust_score: number;
  recommended_tier: string;
  findings: GitHubSecurityFinding[];
}

export interface GitHubRepoPreviewResponse {
  repo: GitHubRepoSearchItem;
  readme: string;
  readme_excerpt: string;
  discovered_assets: GitHubDiscoveredAsset[];
  target_clone_path?: string;
  synthesized_skill_md: string;
  synthesized_subagent_md: string;
  security: GitHubSecurityScan;
}

export interface GitHubImportResponse {
  asset_id: string;
  saved_path: string;
  files_written: string[];
  source_repo: string;
  security: GitHubSecurityScan;
  asset: AssetInfo | null;
  scan: { repos: number; assets: number; components?: number };
}

export interface GitHubCloneBuildResponse {
  asset_id: string;
  saved_path: string;
  cloned_repo_path: string;
  cloned_repo_id: string;
  reused_existing_clone: boolean;
  source_repo: string;
  wrapper_kind: "skill" | "mcp";
  mcp_server_id: string | null;
  mcp_server: McpServerRecord | null;
  files_written: string[];
  security: GitHubSecurityScan;
  asset: AssetInfo | null;
  cloned_repo: RepoInfo | null;
  scan: { repos: number; assets: number; components?: number };
}

export interface GoalPlaybookStage {
  id: string;
  title: string;
  objective_template: string;
  anchor: string;
  run_mode: "direct" | "agent";
  allow_edits: boolean;
  skip_if_exists: string[];
  depends_on_prev: boolean;
  acceptance_criteria: string[];
}

export interface GoalPlaybookRecord {
  id: string;
  name: string;
  description: string;
  source_repo: string | null;
  asset_id: string | null;
  asset_name: string | null;
  mcp_server_id: string | null;
  stages: GoalPlaybookStage[];
  instructions: string;
  is_default: boolean;
  repo_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface GoalPlaybookFromGitHubResponse {
  playbook: GoalPlaybookRecord;
  asset: AssetInfo | null;
  cloned_repo_path: string;
  reused_existing_clone: boolean;
  security: GitHubSecurityScan;
  scan: { repos: number; assets: number };
}

export type ControlPlaneStatus = "running" | "paused" | "degraded" | "idle";
export type ControlPlaneGoalCategory = "quota_governance" | "app_upgrade" | "reliability" | "security" | "custom";
export type ControlPlaneGoalStatus = "active" | "paused" | "completed";
export type ControlPlaneAgentRole = "conductor" | "llm_governor" | "app_upgrader" | "reliability" | "custom";
export type ControlPlaneAgentStatus = "idle" | "running" | "throttled" | "error";
export type ControlPlaneExecutionMode = "deterministic" | "hybrid" | "llm";
export type ControlPlaneTriggerMode = "every_tick" | "interval" | "on_failure" | "manual";
export type ControlPlaneAutonomyLevel = "observe" | "propose_upgrade" | "run_goal";
export type ControlPlaneQuotaState = "healthy" | "soft_reroute" | "hard_reserved" | "cooldown" | "unlimited";

export interface ControlPlaneStateRecord {
  id: string;
  enabled: boolean;
  paused: boolean;
  tick_interval_seconds: number;
  soft_reserve_pct: number;
  hard_reserve_pct: number;
  auto_spawn_upgrades: boolean;
  max_concurrent_upgrades: number;
  status: ControlPlaneStatus;
  tick_count: number;
  last_tick_at: string | null;
  last_decision_summary: string;
  updated_at: string;
}

export interface ControlPlaneGoalRecord {
  id: string;
  slug: string;
  title: string;
  description: string;
  category: ControlPlaneGoalCategory;
  priority: number;
  status: ControlPlaneGoalStatus;
  assigned_agent_id: string | null;
  config: Record<string, unknown>;
  is_core: boolean;
  last_evaluated_at: string | null;
  last_outcome: string;
  created_at: string;
  updated_at: string;
}

export type ControlPlanePermissionTier =
  | "L0_observer"
  | "L1_advisor"
  | "L2_sandboxed_executor"
  | "L3_delegator";

export interface AgentPermissionPolicy {
  tier: ControlPlanePermissionTier;
  allowed_actions: string[];
  allowed_probes: string[];
  allowed_asset_ids: string[];
  allowed_repo_ids: string[];
  allow_edits: boolean;
  allowed_write_globs: string[];
  denied_write_globs: string[];
  security_profile: SecurityProfile;
  allowed_domains: string[];
  allow_llm_calls: boolean;
  allow_goal_launch: boolean;
  allow_spawn_agents: boolean;
  max_runs_per_day: number;
  max_tokens_per_day: number;
  max_cost_usd_per_day: number;
  max_duration_seconds: number;
  policy_hash: string;
}

export interface ControlPlanePermissionTierSpec {
  tier: ControlPlanePermissionTier;
  short_label: string;
  title: string;
  summary: string;
  allowed_actions: string[];
  allow_edits: boolean;
  allow_llm_calls: boolean;
  allow_goal_launch: boolean;
  allow_spawn_agents: boolean;
  security_profile: SecurityProfile;
  max_runs_per_day: number;
  max_tokens_per_day: number;
  max_cost_usd_per_day: number;
  max_duration_seconds: number;
}

export interface PermissionDecision {
  allowed: boolean;
  agent_id: string;
  action: string;
  rule_id: string;
  reason: string;
  effective_tier: ControlPlanePermissionTier;
  policy_hash: string;
  requires_human_approval: boolean;
}

export interface ControlPlaneAgentRecord {
  id: string;
  name: string;
  role: ControlPlaneAgentRole;
  description: string;
  enabled: boolean;
  status: ControlPlaneAgentStatus;
  execution_mode: ControlPlaneExecutionMode;
  brain_preference: "deterministic" | "local-first" | "auto";
  trigger_mode: ControlPlaneTriggerMode;
  interval_minutes: number;
  autonomy_level: ControlPlaneAutonomyLevel;
  capabilities: string[];
  bound_asset_ids: string[];
  target_repo_ids: string[];
  permission_policy?: AgentPermissionPolicy;
  is_builtin: boolean;
  last_run_at: string | null;
  last_summary: string;
  run_count: number;
  created_at: string;
  updated_at: string;
}

export interface ControlPlaneProbeInfo {
  id: string;
  label: string;
  category: string;
  cost: string;
  description: string;
}

export interface ControlPlaneBlueprintInfo {
  id: string;
  name: string;
  role: ControlPlaneAgentRole;
  description: string;
  execution_mode: ControlPlaneExecutionMode;
  brain_preference: "deterministic" | "local-first" | "auto";
  trigger_mode: ControlPlaneTriggerMode;
  interval_minutes: number;
  autonomy_level: ControlPlaneAutonomyLevel;
  permission_tier?: ControlPlanePermissionTier;
  capabilities: string[];
}

export interface ControlPlaneCatalogResponse {
  blueprints: ControlPlaneBlueprintInfo[];
  probes: ControlPlaneProbeInfo[];
  library_assets: { id: string; name: string; kind: string; description: string }[];
  repos: { id: string; name: string }[];
  permission_tiers?: ControlPlanePermissionTierSpec[];
  human_only_actions?: { action: string; reason: string }[];
  permission_ceiling?: {
    max_agent_tier: ControlPlanePermissionTier;
    allow_agent_goal_launch: boolean;
    allow_agent_spawning: boolean;
    require_human_approval_for_upgrades: boolean;
    forbid_unrestricted_control_plane: boolean;
    global_denied_write_globs: string[];
    global_allowed_domains: string[];
  };
}

export interface ControlPlaneQuotaPolicyRecord {
  brain_id: string;
  provider: string;
  display_name: string;
  enabled: boolean;
  daily_token_limit: number | null;
  rolling_5h_token_limit: number | null;
  daily_cost_limit_usd: number | null;
  soft_reserve_pct: number;
  hard_reserve_pct: number;
  live_remaining_pct: number | null;
  live_window_label: string;
  live_reset_at: string | null;
  tokens_used_24h: number;
  tokens_used_5h: number;
  cost_used_24h_usd: number;
  effective_remaining_pct: number;
  state: ControlPlaneQuotaState;
  last_probed_at: string | null;
  updated_at: string;
}

export interface ControlPlaneActionRecord {
  id: string;
  agent_id: string;
  goal_id: string | null;
  action_kind:
    | "heartbeat"
    | "quota_probe"
    | "quota_reroute"
    | "quota_block"
    | "upgrade_proposal"
    | "agent_spawn"
    | "llm_reasoning"
    | "health_check"
    | "permission_denied";
  severity: "info" | "warning" | "high";
  title: string;
  detail: string;
  status: "completed" | "pending_approval" | "running" | "deferred" | "approved" | "rejected" | "failed";
  campaign_id: string | null;
  worktree_branch: string | null;
  verification_status: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  resolved_at: string | null;
}

export type ControlPlaneUpgradeLayer =
  | "existing_capability"
  | "skill_or_mcp"
  | "specialist_agent"
  | "core_app_upgrade";

export type ControlPlaneUpgradeVerdict = "recommended" | "deferred" | "rejected";

export interface UpgradeReasoningCriterion {
  id: string;
  label: string;
  score: number;
  max_score: number;
  rationale: string;
}

export interface UpgradeReasoningScorecard {
  total_score: number;
  acceptance_threshold: number;
  defer_threshold: number;
  verdict: ControlPlaneUpgradeVerdict;
  recommended_layer: ControlPlaneUpgradeLayer;
  policy_veto: boolean;
  veto_reason: string;
  criteria: UpgradeReasoningCriterion[];
  goal_evidence: string[];
  existing_alternatives: string[];
  pros: string[];
  cons_and_risks: string[];
  critic_mode: "deterministic" | "hybrid_llm";
  critic_summary: string;
}

export interface ControlPlaneQuotaDecision {
  allowed: boolean;
  requested_brain_id: string;
  selected_brain_id: string | null;
  rerouted: boolean;
  state: ControlPlaneQuotaState;
  effective_remaining_pct: number;
  reason: string;
  alternatives: string[];
}

export interface ControlPlaneOverviewResponse {
  state: ControlPlaneStateRecord;
  quotas: ControlPlaneQuotaPolicyRecord[];
  goals: ControlPlaneGoalRecord[];
  agents: ControlPlaneAgentRecord[];
  actions: ControlPlaneActionRecord[];
  pending_upgrades: ControlPlaneActionRecord[];
  evaluated_upgrades: ControlPlaneActionRecord[];
  summary: {
    total_brains: number;
    healthy_brains: number;
    soft_reroute_brains: number;
    hard_reserved_brains: number;
    active_goals: number;
    active_agents: number;
    pending_upgrades: number;
    deferred_upgrades?: number;
    rejected_upgrades?: number;
    permission_denials?: number;
    max_agent_tier_ceiling?: ControlPlanePermissionTier;
    lowest_remaining_pct: number;
  };
}
