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
    tags: list[str] = Field(default_factory=list)
    custom_tags: list[str] = Field(default_factory=list)
    component_count: int = 0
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
    tags: list[str] = Field(default_factory=list)
    custom_tags: list[str] = Field(default_factory=list)
    component_count: int = 0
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
    playbook_id: str | None = None
    use_default_playbook: bool = True
    pinned_asset_ids: list[str] = Field(default_factory=list)


class GoalPlaybookStage(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=140)
    objective_template: str = Field(min_length=1, max_length=1500)
    anchor: str = Field(default="playbook:stage", max_length=120)
    run_mode: Literal["direct", "agent"] = "agent"
    allow_edits: bool = True
    skip_if_exists: list[str] = Field(default_factory=list)
    depends_on_prev: bool = True
    acceptance_criteria: list[str] = Field(default_factory=list)


class GoalPlaybookRecord(BaseModel):
    id: str
    name: str
    description: str = ""
    source_repo: str | None = None
    asset_id: str | None = None
    asset_name: str | None = None
    mcp_server_id: str | None = None
    stages: list[GoalPlaybookStage] = Field(default_factory=list)
    instructions: str = ""
    is_default: bool = False
    repo_ids: list[str] = Field(default_factory=list)
    created_at: str
    updated_at: str


class GoalPlaybookCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    source_repo: str | None = Field(default=None, max_length=250)
    asset_id: str | None = None
    mcp_server_id: str | None = None
    stages: list[GoalPlaybookStage] = Field(default_factory=list)
    instructions: str = Field(default="", max_length=6000)
    is_default: bool = True
    repo_ids: list[str] = Field(default_factory=list)


class GoalPlaybookUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    stages: list[GoalPlaybookStage] | None = None
    instructions: str | None = Field(default=None, max_length=6000)
    is_default: bool | None = None
    repo_ids: list[str] | None = None


class GoalPlaybookFromGitHubRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=250)
    wrapper_kind: Literal["auto", "skill", "mcp"] = "auto"
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    set_as_default: bool = True
    repo_ids: list[str] = Field(default_factory=list)
    overwrite: bool = False
    allow_risky: bool = False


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
    selected_repo: str | None = None
    wrapper_kind: Literal["auto", "skill", "mcp"] | None = None
    allow_risky: bool = False


class GoalInstallRequestRecord(BaseModel):
    id: str
    campaign_id: str
    phase: int = 1
    capability_id: str | None = None
    name: str
    kind: Literal["cli-engine", "subagent", "skill", "mcp-server"] = "cli-engine"
    install_kind: Literal["builtin_agent", "package_cli", "skill_md", "subagent_md", "github_repo"] = "builtin_agent"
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
    source_repo: str | None = None
    search_query: str | None = None
    wrapper_kind: Literal["auto", "skill", "mcp"] = "auto"
    cloned_repo_path: str | None = None
    mcp_server_id: str | None = None
    candidate_repos: list[dict[str, Any]] = Field(default_factory=list)
    trust_score: int | None = None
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
    playbook_id: str | None = None
    playbook_name: str | None = None
    pinned_asset_ids: list[str] = Field(default_factory=list)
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


# ---------------------------------------------------------------------------
# Phase 1: Deterministic Inventory Tagging & SBOM Components (Threat Watchtower Foundation)
# ---------------------------------------------------------------------------

InventorySubjectKind = Literal["repo", "asset", "mcp"]
InventoryTagCategory = Literal[
    "lang", "framework", "runtime", "infra", "surface", "posture", "ai", "custom"
]
InventoryEcosystem = Literal[
    "pypi", "npm", "golang", "cargo", "oci", "github-actions", "cli", "mcp"
]


class InventoryTagRecord(BaseModel):
    subject_kind: InventorySubjectKind
    subject_id: str
    tag: str
    category: InventoryTagCategory = "custom"
    source: Literal["auto", "manual"] = "auto"
    created_at: str


class InventoryComponentRecord(BaseModel):
    id: str
    subject_kind: InventorySubjectKind
    subject_id: str
    subject_name: str
    ecosystem: InventoryEcosystem
    name: str
    version: str = ""
    purl: str
    is_direct: bool = True
    is_private: bool = False
    source_file: str = ""
    detected_at: str


class UpdateTagsRequest(BaseModel):
    custom_tags: list[str] = Field(default_factory=list)


class InventorySummaryResponse(BaseModel):
    repos_tagged: int = 0
    assets_tagged: int = 0
    mcps_tagged: int = 0
    total_components: int = 0
    direct_components: int = 0
    private_excluded_count: int = 0
    ecosystems: dict[str, int] = Field(default_factory=dict)
    top_tags: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Phase 1: Self-Learning Memory, Coverage & Multi-Agent Lease Models
# ---------------------------------------------------------------------------

LearningScope = Literal["global", "repo", "skill", "bundle"]
LearningMemoryKind = Literal["fact", "lesson", "anti_pattern"]
LearningTrustStatus = Literal["pending", "trusted", "quarantined", "retired"]


class LearningMemoryRecord(BaseModel):
    id: str
    scope_type: LearningScope = "global"
    scope_id: str = "*"
    kind: LearningMemoryKind = "lesson"
    title: str
    rule_text: str
    anchor_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    helpful_count: int = 0
    harmful_count: int = 0
    trust_status: LearningTrustStatus = "pending"
    source_run_ids: list[str] = Field(default_factory=list)
    version: int = 1
    created_at: str = ""
    updated_at: str = ""


class LearningEpisodeRecord(BaseModel):
    id: str
    run_id: str | None = None
    campaign_id: str | None = None
    repo_id: str | None = None
    task_signature: str = ""
    injected_memory_ids: list[str] = Field(default_factory=list)
    outcome_status: str = "succeeded"
    human_verdict: str | None = None
    reflection: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""


class CoverageRecord(BaseModel):
    id: str
    anchor_id: str
    repo_id: str | None = None
    tool_or_agent: str
    ruleset: str = ""
    git_sha: str = ""
    status: str = "clean"
    evidence_run_id: str | None = None
    expires_at: str | None = None
    created_at: str = ""
    updated_at: str = ""


class WorkLeaseRecord(BaseModel):
    id: str
    anchor_id: str
    owner_agent: str
    campaign_id: str | None = None
    expires_at: str
    created_at: str = ""


class LearningMemoryCreateRequest(BaseModel):
    scope_type: LearningScope = "global"
    scope_id: str = "*"
    kind: LearningMemoryKind = "lesson"
    title: str = Field(min_length=1, max_length=200)
    rule_text: str = Field(min_length=1, max_length=4000)
    anchor_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    source_run_id: str | None = None
    trust_status: LearningTrustStatus = "pending"


class MemoryVoteRequest(BaseModel):
    vote: Literal["helpful", "harmful"]


class MemoryStatusRequest(BaseModel):
    trust_status: LearningTrustStatus


class ContextPackRequest(BaseModel):
    task: str = ""
    repo_id: str | None = None
    anchor: str | None = None
    campaign_id: str | None = None
    token_budget: int = Field(default=3500, ge=200, le=20000)
    include_untrusted: bool = False


class CoverageCreateRequest(BaseModel):
    anchor_id: str = Field(min_length=1, max_length=240)
    repo_id: str | None = None
    tool_or_agent: str = Field(min_length=1, max_length=120)
    ruleset: str = ""
    git_sha: str = ""
    status: str = "clean"
    evidence_run_id: str | None = None
    ttl_hours: int = Field(default=24, ge=1, le=720)


class LeaseClaimRequest(BaseModel):
    anchor_id: str = Field(min_length=1, max_length=240)
    owner_agent: str = Field(min_length=1, max_length=120)
    campaign_id: str | None = None
    ttl_seconds: int = Field(default=300, ge=10, le=86400)


# ---------------------------------------------------------------------------
# Phase 2: Eval Suites, Eval Runs & GEPA Pareto Evolution Proposal Models
# ---------------------------------------------------------------------------

EvolutionTargetKind = Literal["skill", "agents_md", "playbook"]
EvolutionStatus = Literal["pending_review", "approved", "rejected", "rolled_back"]


class EvalSuiteRecord(BaseModel):
    id: str
    name: str
    scope_type: LearningScope = "repo"
    scope_id: str = "*"
    cases: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""


class EvalRunRecord(BaseModel):
    id: str
    suite_id: str
    asset_sha256: str = ""
    playbook_version: int = 1
    accuracy_score: float = 0.0
    security_passed: bool = True
    avg_cost_usd: float = 0.0
    avg_duration_s: float = 0.0
    details: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str = ""


class EvolutionProposalRecord(BaseModel):
    id: str
    suite_id: str
    target_kind: EvolutionTargetKind
    target_path: str
    base_sha256: str
    candidate_text: str
    diff_text: str
    summary: str = ""
    baseline_eval_id: str
    candidate_eval_id: str
    pareto_metrics: dict[str, Any] = Field(default_factory=dict)
    status: EvolutionStatus = "pending_review"
    snapshot_path: str = ""
    audit_bundle_path: str | None = None
    created_at: str = ""
    resolved_at: str | None = None


class EvalSuiteCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    scope_type: LearningScope = "repo"
    scope_id: str = "*"
    cases: list[dict[str, Any]] = Field(default_factory=list)


class ProposalResolveRequest(BaseModel):
    feedback: str = ""
    force: bool = False


# ---------------------------------------------------------------------------
# Phase 3: Adaptive Contextual Bandit Routing & Negative-Lift Pruning Models
# ---------------------------------------------------------------------------


class RoutingStatRecord(BaseModel):
    id: str
    task_cluster: str
    repo_id: str = "*"
    asset_id: str = "*"
    brain_id: str
    trials: int = 0
    successes: int = 0
    human_accepts: int = 0
    human_rejects: int = 0
    security_incidents: int = 0
    avg_cost_usd: float = 0.0
    avg_latency_s: float = 0.0
    updated_at: str = ""


class RoutingOutcomeRequest(BaseModel):
    task_text: str = Field(min_length=1, max_length=2000)
    brain_id: str = Field(min_length=1, max_length=160)
    succeeded: bool = True
    repo_id: str | None = None
    asset_id: str | None = None
    human_verdict: str | None = None
    security_incidents: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    latency_s: float = Field(default=0.0, ge=0.0)


class RoutingRecommendRequest(BaseModel):
    task_text: str = ""
    repo_id: str | None = None
    asset_id: str | None = None
    candidate_brain_ids: list[str] = Field(default_factory=list)
    local_parity_threshold: float = Field(default=0.85, ge=0.5, le=1.0)


class RetireMemoriesRequest(BaseModel):
    memory_ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Phase 4: Auto-Skill Synthesis, Security Hardening & Graph Event Triggers
# ---------------------------------------------------------------------------


class SkillSynthesizeRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    task_cluster: str = "general"
    description: str = Field(min_length=4, max_length=600)
    steps: list[str] = Field(default_factory=list)
    repo_id: str | None = None
    target_path: str | None = None
    guardrails: list[str] = Field(default_factory=list)


class SecurityIncidentRequest(BaseModel):
    incident_kind: str = Field(min_length=2, max_length=100)
    title: str = Field(min_length=2, max_length=200)
    detail: str = Field(min_length=1, max_length=2000)
    repo_id: str | None = None
    run_id: str | None = None
    target_host: str | None = None
    file_path: str | None = None


class GraphTriggerEvaluateRequest(BaseModel):
    repo_name: str = Field(min_length=1, max_length=160)
    repo_id: str | None = None
    failure_threshold: int = Field(default=3, ge=1, le=50)


# ---------------------------------------------------------------------------
# Always-On Control Plane: Main Orchestrator, LLM Quota Governor & Upgrades
# ---------------------------------------------------------------------------

ControlPlaneStatus = Literal["running", "paused", "degraded", "idle"]
ControlPlaneGoalCategory = Literal["quota_governance", "app_upgrade", "reliability", "security", "custom"]
ControlPlaneGoalStatus = Literal["active", "paused", "completed"]
ControlPlaneAgentRole = Literal["conductor", "llm_governor", "app_upgrader", "reliability", "custom"]
ControlPlaneAgentStatus = Literal["idle", "running", "throttled", "error"]
ControlPlaneExecutionMode = Literal["deterministic", "hybrid", "llm"]
ControlPlaneTriggerMode = Literal["every_tick", "interval", "on_failure", "manual"]
ControlPlaneAutonomyLevel = Literal["observe", "propose_upgrade", "run_goal"]
ControlPlanePermissionTier = Literal[
    "L0_observer",
    "L1_advisor",
    "L2_sandboxed_executor",
    "L3_delegator",
]
ControlPlanePermissionAction = Literal[
    "read_state",
    "run_probe",
    "call_llm",
    "propose_upgrade",
    "launch_goal",
    "invoke_asset",
    "spawn_agent",
    "modify_quota",
    "modify_core_goal",
    # L4 Human-Only immutable actions (always denied to agents)
    "push_main",
    "create_release_tag",
    "sign_license",
    "send_external_email",
    "disable_sandbox",
    "edit_own_permissions",
    "approve_own_upgrade",
    "modify_org_policy",
]
ControlPlaneQuotaState = Literal["healthy", "soft_reroute", "hard_reserved", "cooldown", "unlimited"]
ControlPlaneActionKind = Literal[
    "heartbeat",
    "quota_probe",
    "quota_reroute",
    "quota_block",
    "upgrade_proposal",
    "agent_spawn",
    "llm_reasoning",
    "health_check",
    "permission_denied",
]
ControlPlaneActionStatus = Literal[
    "completed",
    "pending_approval",
    "running",
    "deferred",
    "approved",
    "rejected",
    "failed",
]
ControlPlaneUpgradeLayer = Literal[
    "existing_capability",
    "skill_or_mcp",
    "specialist_agent",
    "core_app_upgrade",
]
ControlPlaneUpgradeVerdict = Literal["recommended", "deferred", "rejected"]


class ControlPlaneStateRecord(BaseModel):
    id: str = "default"
    enabled: bool = True
    paused: bool = False
    tick_interval_seconds: int = Field(default=60, ge=10, le=3600)
    soft_reserve_pct: float = Field(default=25.0, ge=5.0, le=80.0)
    hard_reserve_pct: float = Field(default=15.0, ge=1.0, le=60.0)
    auto_spawn_upgrades: bool = True
    max_concurrent_upgrades: int = Field(default=1, ge=1, le=5)
    status: ControlPlaneStatus = "running"
    tick_count: int = 0
    last_tick_at: str | None = None
    last_decision_summary: str = ""
    updated_at: str = ""


class ControlPlaneGoalRecord(BaseModel):
    id: str
    slug: str
    title: str
    description: str = ""
    category: ControlPlaneGoalCategory = "custom"
    priority: int = Field(default=50, ge=1, le=100)
    status: ControlPlaneGoalStatus = "active"
    assigned_agent_id: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    is_core: bool = False
    last_evaluated_at: str | None = None
    last_outcome: str = ""
    created_at: str = ""
    updated_at: str = ""


class AgentPermissionPolicy(BaseModel):
    """Deterministic, deny-by-default permission boundary for a Control Plane agent.

    Compiled directly into SHA-256 kernel-enforced `ExecutionMandate` objects whenever an
    agent launches a Goal or Run, and capped by the filesystem `policy.yaml` ceiling.
    """

    tier: ControlPlanePermissionTier = "L1_advisor"
    allowed_actions: list[str] = Field(default_factory=list)
    allowed_probes: list[str] = Field(default_factory=list)
    allowed_asset_ids: list[str] = Field(default_factory=list)
    allowed_repo_ids: list[str] = Field(default_factory=list)
    allow_edits: bool = False
    allowed_write_globs: list[str] = Field(default_factory=list)
    denied_write_globs: list[str] = Field(default_factory=list)
    security_profile: SecurityProfile = "safe_sandbox"
    allowed_domains: list[str] = Field(default_factory=list)
    allow_llm_calls: bool = False
    allow_goal_launch: bool = False
    allow_spawn_agents: bool = False
    max_runs_per_day: int = Field(default=48, ge=0, le=1000)
    max_tokens_per_day: int = Field(default=0, ge=0, le=50_000_000)
    max_cost_usd_per_day: float = Field(default=0.0, ge=0.0, le=500.0)
    max_duration_seconds: int = Field(default=600, ge=10, le=7200)
    policy_hash: str = ""


class PermissionDecision(BaseModel):
    allowed: bool
    agent_id: str
    action: str
    rule_id: str
    reason: str
    effective_tier: ControlPlanePermissionTier = "L0_observer"
    policy_hash: str = ""
    requires_human_approval: bool = False


class ControlPlanePermissionCheckRequest(BaseModel):
    action: str = Field(min_length=2, max_length=64)
    repo_id: str | None = None
    probe_id: str | None = None
    asset_id: str | None = None
    domains: list[str] = Field(default_factory=list)
    allow_edits: bool = False
    security_profile: SecurityProfile | None = None
    estimated_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    child_tier: ControlPlanePermissionTier | None = None


class ControlPlaneAgentRecord(BaseModel):
    id: str
    name: str
    role: ControlPlaneAgentRole = "custom"
    description: str = ""
    enabled: bool = True
    status: ControlPlaneAgentStatus = "idle"
    execution_mode: ControlPlaneExecutionMode = "deterministic"
    brain_preference: Literal["deterministic", "local-first", "auto"] = "deterministic"
    trigger_mode: ControlPlaneTriggerMode = "every_tick"
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    autonomy_level: ControlPlaneAutonomyLevel = "propose_upgrade"
    capabilities: list[str] = Field(default_factory=list)
    bound_asset_ids: list[str] = Field(default_factory=list)
    target_repo_ids: list[str] = Field(default_factory=list)
    permission_policy: AgentPermissionPolicy = Field(default_factory=AgentPermissionPolicy)
    is_builtin: bool = False
    last_run_at: str | None = None
    last_summary: str = ""
    run_count: int = 0
    created_at: str = ""
    updated_at: str = ""


class ControlPlaneQuotaPolicyRecord(BaseModel):
    brain_id: str
    provider: str = ""
    display_name: str = ""
    enabled: bool = True
    daily_token_limit: int | None = None
    rolling_5h_token_limit: int | None = None
    daily_cost_limit_usd: float | None = None
    soft_reserve_pct: float = Field(default=25.0, ge=5.0, le=80.0)
    hard_reserve_pct: float = Field(default=15.0, ge=1.0, le=60.0)
    live_remaining_pct: float | None = None
    live_window_label: str = ""
    live_reset_at: str | None = None
    tokens_used_24h: int = 0
    tokens_used_5h: int = 0
    cost_used_24h_usd: float = 0.0
    effective_remaining_pct: float = 100.0
    state: ControlPlaneQuotaState = "healthy"
    last_probed_at: str | None = None
    updated_at: str = ""


class ControlPlaneActionRecord(BaseModel):
    id: str
    agent_id: str
    goal_id: str | None = None
    action_kind: ControlPlaneActionKind = "heartbeat"
    severity: Literal["info", "warning", "high"] = "info"
    title: str
    detail: str = ""
    status: ControlPlaneActionStatus = "completed"
    campaign_id: str | None = None
    worktree_branch: str | None = None
    verification_status: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    resolved_at: str | None = None


class ControlPlaneConfigUpdateRequest(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None
    tick_interval_seconds: int | None = Field(default=None, ge=10, le=3600)
    soft_reserve_pct: float | None = Field(default=None, ge=5.0, le=80.0)
    hard_reserve_pct: float | None = Field(default=None, ge=1.0, le=60.0)
    auto_spawn_upgrades: bool | None = None
    max_concurrent_upgrades: int | None = Field(default=None, ge=1, le=5)


class ControlPlaneGoalCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=4000)
    category: ControlPlaneGoalCategory = "custom"
    priority: int = Field(default=50, ge=1, le=100)
    assigned_agent_id: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class ControlPlaneGoalUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category: ControlPlaneGoalCategory | None = None
    priority: int | None = Field(default=None, ge=1, le=100)
    status: ControlPlaneGoalStatus | None = None
    assigned_agent_id: str | None = None
    config: dict[str, Any] | None = None


class ControlPlaneAgentCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    role: ControlPlaneAgentRole = "custom"
    description: str = Field(default="", max_length=2000)
    execution_mode: ControlPlaneExecutionMode = "hybrid"
    brain_preference: Literal["deterministic", "local-first", "auto"] = "local-first"
    trigger_mode: ControlPlaneTriggerMode = "interval"
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    autonomy_level: ControlPlaneAutonomyLevel = "propose_upgrade"
    capabilities: list[str] = Field(default_factory=list)
    bound_asset_ids: list[str] = Field(default_factory=list)
    target_repo_ids: list[str] = Field(default_factory=list)
    permission_tier: ControlPlanePermissionTier | None = None
    permission_policy: AgentPermissionPolicy | None = None
    spawned_by_agent_id: str | None = None


class ControlPlaneAgentUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None
    execution_mode: ControlPlaneExecutionMode | None = None
    brain_preference: Literal["deterministic", "local-first", "auto"] | None = None
    trigger_mode: ControlPlaneTriggerMode | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    autonomy_level: ControlPlaneAutonomyLevel | None = None
    capabilities: list[str] | None = None
    bound_asset_ids: list[str] | None = None
    target_repo_ids: list[str] | None = None
    permission_tier: ControlPlanePermissionTier | None = None
    permission_policy: AgentPermissionPolicy | None = None


class ControlPlaneQuotaPolicyUpdateRequest(BaseModel):
    enabled: bool | None = None
    daily_token_limit: int | None = Field(default=None, ge=0)
    rolling_5h_token_limit: int | None = Field(default=None, ge=0)
    daily_cost_limit_usd: float | None = Field(default=None, ge=0.0)
    soft_reserve_pct: float | None = Field(default=None, ge=5.0, le=80.0)
    hard_reserve_pct: float | None = Field(default=None, ge=1.0, le=60.0)


class ControlPlaneQuotaCheckRequest(BaseModel):
    brain_id: str = "auto"
    candidate_brain_ids: list[str] = Field(default_factory=list)
    priority: Literal["interactive", "background", "control_plane"] = "background"
    allow_reroute: bool = True


class ControlPlaneQuotaDecision(BaseModel):
    allowed: bool
    requested_brain_id: str
    selected_brain_id: str | None = None
    rerouted: bool = False
    state: ControlPlaneQuotaState = "healthy"
    effective_remaining_pct: float = 100.0
    reason: str = ""
    alternatives: list[str] = Field(default_factory=list)


class UpgradeReasoningCriterion(BaseModel):
    id: str
    label: str
    score: int = Field(ge=0, le=25)
    max_score: int = 25
    rationale: str = ""


class UpgradeReasoningScorecard(BaseModel):
    total_score: int = Field(ge=0, le=100)
    acceptance_threshold: int = 75
    defer_threshold: int = 60
    verdict: ControlPlaneUpgradeVerdict = "deferred"
    recommended_layer: ControlPlaneUpgradeLayer = "core_app_upgrade"
    policy_veto: bool = False
    veto_reason: str = ""
    criteria: list[UpgradeReasoningCriterion] = Field(default_factory=list)
    goal_evidence: list[str] = Field(default_factory=list)
    existing_alternatives: list[str] = Field(default_factory=list)
    pros: list[str] = Field(default_factory=list)
    cons_and_risks: list[str] = Field(default_factory=list)
    critic_mode: Literal["deterministic", "hybrid_llm"] = "deterministic"
    critic_summary: str = ""


class ControlPlaneUpgradeRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    objective: str = Field(min_length=5, max_length=6000)
    goal_id: str | None = None
    target_repo_id: str | None = None
    launch_campaign: bool = True
    force_queue: bool = False
    use_llm_critic: bool = False


class ControlPlaneActionResolveRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    notes: str = ""
    launch_campaign: bool = True


class ControlPlaneOverviewResponse(BaseModel):
    state: ControlPlaneStateRecord
    quotas: list[ControlPlaneQuotaPolicyRecord] = Field(default_factory=list)
    goals: list[ControlPlaneGoalRecord] = Field(default_factory=list)
    agents: list[ControlPlaneAgentRecord] = Field(default_factory=list)
    actions: list[ControlPlaneActionRecord] = Field(default_factory=list)
    pending_upgrades: list[ControlPlaneActionRecord] = Field(default_factory=list)
    evaluated_upgrades: list[ControlPlaneActionRecord] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
