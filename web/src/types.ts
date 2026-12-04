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
  kind: "cli-engine" | "subagent" | "skill";
  install_kind: "builtin_agent" | "package_cli" | "skill_md" | "subagent_md";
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
  | "router_ticket";

export interface AttentionInboxItem {
  id: string;
  kind: AttentionItemKind;
  priority: "critical" | "high" | "medium";
  title: string;
  summary: string;
  created_at: string;
  subject_type: "goal" | "run" | "finding" | "mcp_server" | "router_ticket";
  subject_id: string;
  meta: Record<string, unknown>;
}

export interface AttentionInboxResponse {
  total_decisions: number;
  counts_by_priority: { critical: number; high: number; medium: number };
  counts_by_kind: Record<AttentionItemKind, number>;
  background_activity: {
    active_runs: number;
    active_goals: number;
    succeeded_runs_recent: number;
  };
  items: AttentionInboxItem[];
}

export interface RouterRule {
  id: string;
  name: string;
  event_kind: "git_commit" | "sarif_regression" | "pr_comment" | "ci_failure" | "any";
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
  kind: "git_commit" | "sarif_regression" | "pr_comment" | "ci_failure";
  repo_name: string;
  branch: string;
  thread_ref: string;
  author: string;
  title: string;
  body: string;
  severity: string;
  disposition: "filtered_noise" | "ticket_issued" | "pass_through_routed" | "unmatched";
  disposition_detail: string;
  ticket_id: string | null;
  subscription_id: string | null;
  created_at: string;
}

export interface MandateTicketRecord {
  id: string;
  rule_id: string;
  rule_name: string;
  event_id: string;
  event_kind: string;
  repo_name: string;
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
  };
  rules: RouterRule[];
  tickets: MandateTicketRecord[];
  subscriptions: ThreadSubscriptionRecord[];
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
