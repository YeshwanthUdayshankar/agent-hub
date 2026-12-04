from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

AssetKind = Literal["skill", "subagent", "instruction", "cli-engine"]
AssetScope = Literal["repo", "workspace", "global", "registry"]
LinkMode = Literal["symlink", "copy"]
DriftStatus = Literal["in_sync", "source_updated", "locally_modified", "broken_symlink", "untracked"]
IsolationMode = Literal["direct", "worktree"]
ExecMode = Literal["stream", "pty"]
RunStatus = Literal["queued", "running", "awaiting_input", "succeeded", "failed", "cancelled"]
TargetConvention = Literal["agents", "claude", "both"]
SecurityProfile = Literal["safe_sandbox", "airgapped", "monitored", "unrestricted"]
NetworkPolicy = Literal["none", "allowlist", "monitored", "unrestricted"]
SandboxBackendPreference = Literal["auto", "bwrap", "seatbelt", "docker", "podman", "microvm"]


class RepoInfo(BaseModel):
    id: str
    name: str
    path: str
    is_git: bool = False
    git_branch: str | None = None
    git_dirty: bool = False
    git_remote: str | None = None
    stack: list[str] = Field(default_factory=list)
    readme_excerpt: str | None = None
    asset_counts: dict[str, int] = Field(default_factory=dict)
    last_scanned_at: str


class EngineInputSpec(BaseModel):
    type: Literal["repo", "path", "string", "enum", "boolean", "integer"] = "string"
    label: str | None = None
    description: str | None = None
    required: bool = False
    default: Any = None
    values: list[str] = Field(default_factory=list)


class EngineExecutionConfig(BaseModel):
    mode: ExecMode = "stream"
    default_isolation: IsolationMode = "direct"
    mutates_target: bool = False
    timeout_seconds: int = 1800


class EngineEnvConfig(BaseModel):
    load_engine_dotenv: bool = False
    load_target_dotenv: bool = False


class EngineDefinition(BaseModel):
    id: str
    name: str
    description: str = ""
    kind: Literal["cli-engine"] = "cli-engine"
    cwd: str
    command: list[str]
    execution: EngineExecutionConfig = Field(default_factory=EngineExecutionConfig)
    env: EngineEnvConfig = Field(default_factory=EngineEnvConfig)
    inputs: dict[str, EngineInputSpec] = Field(default_factory=dict)
    artifacts: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    source_manifest: str | None = None


class AssetInfo(BaseModel):
    id: str
    kind: AssetKind
    name: str
    description: str = ""
    repo_id: str | None = None
    repo_name: str | None = None
    scope: AssetScope = "repo"
    path: str
    content_sha256: str | None = None
    symlink_target: str | None = None
    symlink_broken: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    drift_status: DriftStatus | None = None
    link_id: str | None = None
    link_source_path: str | None = None
    last_scanned_at: str


class AssetLinkInfo(BaseModel):
    id: str
    source_asset_id: str
    source_path: str
    target_repo_id: str | None = None
    target_path: str
    mode: LinkMode
    copied_sha256: str | None = None
    drift_status: DriftStatus = "in_sync"
    created_at: str


class AttachAssetRequest(BaseModel):
    target_repo_ids: list[str] = Field(default_factory=list)
    attach_global: bool = False
    mode: LinkMode = "symlink"
    convention: TargetConvention = "agents"
    overwrite: bool = False


class UpdateContentRequest(BaseModel):
    content: str


class BootstrapRepoRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    root_path: str | None = None
    template: Literal["empty", "python-uv", "node-ts", "go"] = "empty"
    init_git: bool = True
    description: str = ""
    attach_asset_ids: list[str] = Field(default_factory=list)
    attach_mode: LinkMode = "symlink"
    attach_convention: TargetConvention = "agents"
    agents_md: str | None = None


class RunnerAdapterInfo(BaseModel):
    id: str
    name: str
    kind: Literal["cli-engine", "coding-cli"]
    available: bool
    executable: str | None = None
    version: str | None = None
    supports_pty: bool = True
    supports_stream: bool = True


class BrainInfo(BaseModel):
    id: str  # e.g. "cli:claude", "cli:agy", "api:anthropic", "api:openai", "api:gemini", "api:openrouter", "api:ollama"
    kind: Literal["coding-cli", "model-api"]
    provider: str  # "coding-cli" | "anthropic" | "openai" | "gemini" | "openrouter" | "openai-compat"
    name: str
    available: bool
    reason: str = ""
    default_model: str | None = None
    models: list[str] = Field(default_factory=list)
    base_url: str | None = None
    env_var: str | None = None
    api_host: str | None = None
    executable: str | None = None


class BrainsResponse(BaseModel):
    brains: list[BrainInfo] = Field(default_factory=list)
    recommended_brain_id: str | None = None


class CliProbeRequest(BaseModel):
    binary: str = Field(min_length=1)
    base_args: list[str] = Field(default_factory=list)


class CliProbeResponse(BaseModel):
    binary: str
    resolved_path: str | None = None
    available: bool = False
    version: str | None = None
    help_text: str = ""
    error: str | None = None


class RegisterCliToolRequest(BaseModel):
    id: str | None = None
    name: str = Field(min_length=1)
    binary: str = Field(min_length=1)
    description: str = ""
    base_args: list[str] = Field(default_factory=list)
    default_isolation: IsolationMode = "worktree"
    mutates_target: bool = True
    default_agent_goal: str = ""


class RunRequest(BaseModel):
    asset_id: str | None = None
    adapter: Literal["cli-engine", "coding-cli", "cli-agent"] = "coding-cli"
    run_mode: Literal["direct", "agent"] = "direct"
    runner_cli: str | None = None
    brain_id: str | None = None
    model: str | None = None
    cli_command: str | None = None
    cli_base_args: list[str] = Field(default_factory=list)
    companion_clis: list[str] = Field(default_factory=list)
    allow_edits: bool = True
    max_steps: int = Field(default=10, ge=1, le=50)
    target_repo_id: str | None = None
    target_path: str | None = None
    prompt: str = ""
    inputs: dict[str, Any] = Field(default_factory=dict)
    ephemeral_asset_ids: list[str] = Field(default_factory=list)
    isolation_mode: IsolationMode | None = None
    exec_mode: ExecMode | None = None
    env_profile: str | None = None
    load_target_dotenv: bool = False
    load_engine_dotenv: bool | None = None
    auto_approve: bool = False
    keep_session_open: bool = False
    security_profile: SecurityProfile | None = None
    network_policy: NetworkPolicy | None = None
    network_allowlist: list[str] = Field(default_factory=list)
    sandbox_backend: SandboxBackendPreference = "auto"
    scrub_env: bool | None = None
    cli_auth_passthrough: bool = True
    mandate: dict[str, Any] | None = None


class SecurityCapabilities(BaseModel):
    platform: str
    bwrap_available: bool = False
    bwrap_works: bool = False
    strace_available: bool = False
    strace_works: bool = False
    docker_available: bool = False
    podman_available: bool = False
    container_runtime: str | None = None
    seatbelt_available: bool = False
    seatbelt_works: bool = False
    kvm_available: bool = False
    firecracker_available: bool = False
    qemu_available: bool = False
    lima_available: bool = False
    kata_available: bool = False
    gvisor_available: bool = False
    microvm_backend: str | None = None
    microvm_ready: bool = False
    microvm_setup_hint: str = ""
    recommended_backend: str = "host-monitored"
    default_allowlist: list[str] = Field(default_factory=list)


class OsAuditEvent(BaseModel):
    seq: int
    ts: str
    pid: int | None = None
    category: Literal["process", "file_read", "file_write", "file_delete", "network", "permission", "blocked"]
    action: str
    target: str
    detail: str = ""
    scope: str = "system"
    verdict: Literal["allowed", "blocked", "error"] = "allowed"
    severity: Literal["info", "warning", "high"] = "info"
    is_system_noise: bool = False
    alert_reason: str | None = None


class OsAuditSummary(BaseModel):
    total_events: int = 0
    processes_spawned: int = 0
    files_read_workspace: int = 0
    files_read_outside: int = 0
    files_written: int = 0
    network_allowed: int = 0
    network_blocked: int = 0
    blocked_total: int = 0
    alerts_total: int = 0


class RunInputRequest(BaseModel):
    message: str = Field(min_length=1)
    auto_approve: bool | None = None


class RunEvent(BaseModel):
    seq: int
    ts: str
    turn: int = 1
    kind: Literal[
        "lifecycle",
        "user",
        "session",
        "thinking",
        "assistant",
        "tool_start",
        "tool_end",
        "usage",
        "error",
        "result",
        "raw",
    ]
    text: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


class RunRecord(BaseModel):
    id: str
    asset_id: str | None = None
    asset_name: str
    adapter: str
    run_mode: Literal["direct", "agent"] = "direct"
    runner_cli: str | None = None
    brain_id: str | None = None
    cli_command: str | None = None
    target_repo_id: str | None = None
    target_path: str
    isolation_mode: IsolationMode
    worktree_path: str | None = None
    worktree_branch: str | None = None
    exec_mode: ExecMode
    status: RunStatus
    command_argv: list[str] = Field(default_factory=list)
    inputs: dict[str, Any] = Field(default_factory=dict)
    env_profile: str | None = None
    exit_code: int | None = None
    log_path: str
    artifact_dir: str
    langfuse_url: str | None = None
    session_id: str | None = None
    turn_count: int = 1
    awaiting_input_prompt: str | None = None
    total_tokens: int | None = None
    total_cost_usd: float | None = None
    security_profile: SecurityProfile = "monitored"
    network_policy: NetworkPolicy | None = None
    sandbox_backend: str | None = None
    security_alerts_count: int = 0
    blocked_actions_count: int = 0
    started_at: str
    finished_at: str | None = None


class ArtifactItem(BaseModel):
    relpath: str
    size_bytes: int
    kind: str


class WorktreeDiffInfo(BaseModel):
    run_id: str
    worktree_path: str | None = None
    branch: str | None = None
    has_changes: bool = False
    files: list[str] = Field(default_factory=list)
    diff: str = ""


class EnvProfileSummary(BaseModel):
    name: str
    path: str
    keys: list[str] = Field(default_factory=list)


class ScheduleCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    cron_expr: str = Field(min_length=5, max_length=80)
    enabled: bool = True
    template_id: str = Field(min_length=1)
    target_repo_id: str | None = None
    target_path: str | None = None


class ScheduleUpdateRequest(BaseModel):
    name: str | None = None
    cron_expr: str | None = None
    enabled: bool | None = None
    template_id: str | None = None
    prompt: str | None = None
    inputs: dict[str, Any] | None = None
    isolation_mode: IsolationMode | None = None
    env_profile: str | None = None
    load_target_dotenv: bool | None = None
    auto_approve: bool | None = None


class ScheduleRecord(BaseModel):
    id: str
    name: str
    cron_expr: str
    enabled: bool = True
    template_id: str | None = None
    asset_id: str | None = None
    adapter: Literal["cli-engine", "coding-cli"] = "coding-cli"
    runner_cli: str | None = None
    target_repo_id: str | None = None
    target_path: str | None = None
    prompt: str = ""
    inputs: dict[str, Any] = Field(default_factory=dict)
    ephemeral_asset_ids: list[str] = Field(default_factory=list)
    isolation_mode: IsolationMode | None = None
    env_profile: str | None = None
    load_target_dotenv: bool = False
    auto_approve: bool = False
    last_run_id: str | None = None
    last_run_at: str | None = None
    next_run_at: str | None = None
    run_count: int = 0
    created_at: str
    updated_at: str


class TemplateCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    asset_id: str | None = None
    adapter: Literal["cli-engine", "coding-cli", "cli-agent"] = "coding-cli"
    runner_cli: str | None = None
    brain_id: str | None = None
    target_repo_id: str | None = None
    target_path: str | None = None
    prompt: str = ""
    inputs: dict[str, Any] = Field(default_factory=dict)
    ephemeral_asset_ids: list[str] = Field(default_factory=list)
    isolation_mode: IsolationMode | None = None
    exec_mode: ExecMode = "stream"
    env_profile: str | None = None
    load_target_dotenv: bool = False
    auto_approve: bool = False
    security_profile: SecurityProfile = "safe_sandbox"
    sandbox_backend: SandboxBackendPreference = "auto"
    mandate: dict[str, Any] | None = None


class TemplateUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    asset_id: str | None = None
    adapter: Literal["cli-engine", "coding-cli", "cli-agent"] | None = None
    runner_cli: str | None = None
    brain_id: str | None = None
    target_repo_id: str | None = None
    target_path: str | None = None
    prompt: str | None = None
    inputs: dict[str, Any] | None = None
    ephemeral_asset_ids: list[str] | None = None
    isolation_mode: IsolationMode | None = None
    exec_mode: ExecMode | None = None
    env_profile: str | None = None
    load_target_dotenv: bool | None = None
    auto_approve: bool | None = None
    security_profile: SecurityProfile | None = None
    sandbox_backend: SandboxBackendPreference | None = None
    mandate: dict[str, Any] | None = None


class TemplateRecord(BaseModel):
    id: str
    name: str
    description: str = ""
    asset_id: str | None = None
    adapter: Literal["cli-engine", "coding-cli", "cli-agent"] = "coding-cli"
    runner_cli: str | None = None
    brain_id: str | None = None
    target_repo_id: str | None = None
    target_path: str | None = None
    prompt: str = ""
    inputs: dict[str, Any] = Field(default_factory=dict)
    ephemeral_asset_ids: list[str] = Field(default_factory=list)
    isolation_mode: IsolationMode | None = None
    exec_mode: ExecMode = "stream"
    env_profile: str | None = None
    load_target_dotenv: bool = False
    auto_approve: bool = False
    security_profile: SecurityProfile = "safe_sandbox"
    sandbox_backend: SandboxBackendPreference = "auto"
    mandate: dict[str, Any] | None = None
    created_at: str
    updated_at: str


class TemplateRunRequest(BaseModel):
    target_repo_id: str | None = None
    target_path: str | None = None
    prompt_override: str | None = None
    inputs_override: dict[str, Any] = Field(default_factory=dict)
    exec_mode: ExecMode | None = None


class ServiceStatusInfo(BaseModel):
    platform: str
    unit_path: str
    installed: bool = False
    enabled: bool = False
    active: bool = False
    linger_enabled: bool | None = None


class WorkspaceRootDetail(BaseModel):
    path: str
    exists: bool = True
    repo_count: int = 0


class WorkspaceConfigInfo(BaseModel):
    roots: list[str] = Field(default_factory=list)
    root_details: list[WorkspaceRootDetail] = Field(default_factory=list)
    include_global_dirs: bool = True
    global_dirs: list[str] = Field(default_factory=list)
    config_path: str
    needs_onboarding: bool = False
    onboarding_completed: bool = True
    suggested_dirs: list[str] = Field(default_factory=list)


class WorkspaceRootsUpdateRequest(BaseModel):
    roots: list[str] = Field(default_factory=list)
    include_global_dirs: bool | None = None
    complete_onboarding: bool = True


class DirectoryBrowseItem(BaseModel):
    name: str
    path: str
    is_git: bool = False
    already_monitored: bool = False


class DirectoryBrowseResponse(BaseModel):
    current_path: str
    parent_path: str | None = None
    entries: list[DirectoryBrowseItem] = Field(default_factory=list)


class HealthStatus(BaseModel):
    status: str = "ok"
    version: str
    roots: list[str]
    global_dirs: list[str]
    runners: list[RunnerAdapterInfo]
    langfuse_url: str | None = None
    langfuse_reachable: bool = False
    active_runs: int = 0
    active_schedules: int = 0
    active_goals: int = 0
    needs_onboarding: bool = False
    service_status: ServiceStatusInfo | None = None


# ---------------------------------------------------------------------------
# ARTEX-Inspired Dual-Graph Goal Orchestrator Models
# ---------------------------------------------------------------------------

GoalStatus = Literal[
    "planning",
    "awaiting_approval",
    "running",
    "paused",
    "awaiting_replan",
    "succeeded",
    "failed",
    "cancelled",
]
GoalIntentStatus = Literal[
    "proposed",
    "approved",
    "queued",
    "running",
    "completed",
    "failed",
    "skipped",
]
GoalFactKind = Literal[
    "verified_fact",
    "finding",
    "artifact",
    "blocker",
    "hypothesis",
    "diff_summary",
]


class GoalCreateRequest(BaseModel):
    title: str = ""
    goal_prompt: str = Field(min_length=3)
    parent_campaign_id: str | None = None
    target_repo_ids: list[str] = Field(default_factory=list)
    allowed_asset_kinds: list[str] = Field(
        default_factory=lambda: ["cli-engine", "subagent", "skill", "cli-agent"]
    )
    brain_pool: list[str] = Field(default_factory=list)
    model_override: str | None = None
    env_profile: str | None = None
    security_profile: SecurityProfile = "safe_sandbox"
    network_allowlist: list[str] = Field(default_factory=list)
    allow_edits: bool = True
    auto_approve_adaptive: bool = False
    max_intents: int = Field(default=12, ge=1, le=50)
    max_parallel_workers: int = Field(default=2, ge=1, le=6)
    max_steps_per_worker: int = Field(default=10, ge=1, le=30)
    max_tokens_budget: int | None = Field(default=None, ge=100)
    max_duration_seconds: int | None = Field(default=None, ge=10)
    auto_resume: bool = True


class GoalContinueRequest(BaseModel):
    next_goal_prompt: str = Field(min_length=3)
    mode: Literal["append", "fork"] = "append"
    title: str | None = None
    allow_edits: bool | None = None
    brain_pool: list[str] | None = None
    security_profile: SecurityProfile | None = None


class GoalCheckpointRequest(BaseModel):
    label: str = ""


class GoalCheckpointInfo(BaseModel):
    label: str
    phase: int = 1
    saved_at: str
    goal_prompt: str
    status: str
    intents_total: int = 0
    intents_completed: int = 0
    facts_count: int = 0
    snapshot_file: str
    plan_file: str | None = None


class GoalIntentUpdateRequest(BaseModel):
    title: str | None = None
    objective: str | None = None
    status: Literal["proposed", "approved", "skipped"] | None = None
    allow_edits: bool | None = None


class GoalReplanRequest(BaseModel):
    feedback: str = Field(min_length=1)


class GoalApproveRequest(BaseModel):
    intent_ids: list[str] = Field(default_factory=list)
    auto_approve_adaptive: bool | None = None
    approve_install_ids: list[str] = Field(default_factory=list)
    install_all_proposed: bool = False


GoalInstallStatus = Literal["proposed", "installing", "installed", "rejected", "failed"]


class GoalInstallApproveRequest(BaseModel):
    confirm_package_name: str | None = None


class GoalInstallRequestRecord(BaseModel):
    id: str
    campaign_id: str
    phase: int = 1
    capability_id: str | None = None
    name: str
    kind: Literal["cli-engine", "subagent", "skill"] = "cli-engine"
    install_kind: Literal["builtin_agent", "package_cli", "skill_md", "subagent_md"] = "builtin_agent"
    vetted: bool = True
    description: str = ""
    reason: str = ""
    command_preview: str = ""
    package_manager: str | None = None
    package_name: str | None = None
    binary: str | None = None
    base_args: list[str] = Field(default_factory=list)
    content_md: str | None = None
    network_hosts: list[str] = Field(default_factory=list)
    used_by_intent_ids: list[str] = Field(default_factory=list)
    status: GoalInstallStatus = "proposed"
    installed_asset_id: str | None = None
    install_output: str = ""
    created_at: str
    resolved_at: str | None = None


class GoalCampaignRecord(BaseModel):
    id: str
    title: str
    goal_prompt: str
    status: GoalStatus
    phase: int = 1
    parent_campaign_id: str | None = None
    goal_history: list[dict[str, Any]] = Field(default_factory=list)
    snapshot_path: str | None = None
    target_repo_ids: list[str] = Field(default_factory=list)
    allowed_asset_kinds: list[str] = Field(default_factory=list)
    brain_pool: list[str] = Field(default_factory=list)
    model_override: str | None = None
    env_profile: str | None = None
    security_profile: SecurityProfile = "safe_sandbox"
    network_allowlist: list[str] = Field(default_factory=list)
    allow_edits: bool = True
    auto_approve_adaptive: bool = False
    max_intents: int = 12
    max_parallel_workers: int = 2
    max_steps_per_worker: int = 10
    max_tokens_budget: int | None = None
    max_duration_seconds: int | None = None
    auto_resume: bool = True
    campaign_worktrees: dict[str, dict[str, str]] = Field(default_factory=dict)
    planner_summary: str = ""
    final_report_md: str = ""
    error_message: str | None = None
    total_tokens: int = 0
    intents_total: int = 0
    intents_completed: int = 0
    facts_count: int = 0
    created_at: str
    updated_at: str
    finished_at: str | None = None


class GoalIntentRecord(BaseModel):
    id: str
    campaign_id: str
    seq: int
    phase: int = 1
    title: str
    objective: str
    anchor: str
    dedup_key: str
    depends_on: list[str] = Field(default_factory=list)
    assigned_asset_id: str | None = None
    assigned_asset_name: str = ""
    assigned_asset_kind: str = "coding-cli"
    cli_command: str | None = None
    companion_clis: list[str] = Field(default_factory=list)
    run_mode: Literal["direct", "agent"] = "agent"
    target_repo_id: str | None = None
    target_repo_name: str = ""
    allow_edits: bool = True
    is_adaptive: bool = False
    status: GoalIntentStatus = "proposed"
    acceptance_criteria: list[str] = Field(default_factory=list)
    verification_status: Literal["pending", "verified", "failed", "skipped"] = "pending"
    verification_notes: str = ""
    claimed_at: str | None = None
    lease_expires_at: str | None = None
    run_id: str | None = None
    brain_used: str | None = None
    result_summary: str = ""
    created_at: str
    finished_at: str | None = None


class GoalFactRecord(BaseModel):
    id: str
    campaign_id: str
    source_intent_id: str | None = None
    source_run_id: str | None = None
    anchor: str
    kind: GoalFactKind = "verified_fact"
    confidence: Literal["high", "medium", "low"] = "high"
    trust: Literal["trusted", "untrusted"] = "trusted"
    title: str
    detail: str = ""
    evidence_ref: str | None = None
    created_at: str


class GoalEventRecord(BaseModel):
    id: str
    campaign_id: str
    seq: int
    ts: str
    kind: Literal[
        "planner",
        "approval",
        "worker",
        "fact",
        "verify",
        "budget",
        "failover",
        "replan",
        "error",
        "complete",
    ]
    title: str
    detail: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


class GoalTraceMatch(BaseModel):
    intent_id: str
    intent_title: str
    run_id: str
    line_number: int
    snippet: str


class GoalDetailResponse(BaseModel):
    campaign: GoalCampaignRecord
    intents: list[GoalIntentRecord] = Field(default_factory=list)
    facts: list[GoalFactRecord] = Field(default_factory=list)
    events: list[GoalEventRecord] = Field(default_factory=list)
    install_requests: list[GoalInstallRequestRecord] = Field(default_factory=list)
    brain_pool_status: list[dict[str, Any]] = Field(default_factory=list)
    worktree_diffs: list[dict[str, Any]] = Field(default_factory=list)
    checkpoints: list[GoalCheckpointInfo] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# MCP Consumer & Workspace Knowledge Store Models
# ---------------------------------------------------------------------------


class McpServerCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    transport: Literal["stdio", "http"] = "stdio"
    command: list[str] = Field(default_factory=list)
    url: str | None = None
    env_profile: str | None = None
    network_allowlist: list[str] = Field(default_factory=list)
    description: str = ""
    enabled: bool = True


class McpServerRecord(BaseModel):
    id: str
    name: str
    transport: Literal["stdio", "http"] = "stdio"
    command: list[str] = Field(default_factory=list)
    url: str | None = None
    env_profile: str | None = None
    network_allowlist: list[str] = Field(default_factory=list)
    description: str = ""
    enabled: bool = True
    tools: list[dict[str, Any]] = Field(default_factory=list)
    last_synced_at: str | None = None
    last_error: str | None = None
    created_at: str
    updated_at: str


class WorkspaceKnowledgeRecord(BaseModel):
    id: str
    anchor: str
    kind: str = "verified_fact"
    title: str
    detail: str = ""
    source_campaign_id: str | None = None
    source_goal_title: str = ""
    confidence: Literal["high", "medium", "low"] = "high"
    tags: list[str] = Field(default_factory=list)
    created_at: str
    updated_at: str
