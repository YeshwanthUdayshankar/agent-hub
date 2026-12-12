import type {
  ArtifactItem,
  AssetInfo,
  AssetLinkInfo,
  BrainsResponse,
  CliProbeResponse,
  DataSharedResponse,
  DirectoryBrowseResponse,
  EnvProfileSummary,
  ExecMode,
  GoalCampaignRecord,
  GoalDetailResponse,
  GoalIntentRecord,
  GoalTraceMatch,
  HealthStatus,
  IsolationMode,
  LinkMode,
  NetworkPolicy,
  OsAuditResponse,
  RepoInfo,
  RunEvent,
  RunRecord,
  ScheduleRecord,
  SecurityCapabilities,
  SecurityProfile,
  TargetConvention,
  TemplateRecord,
  WorkspaceConfigInfo,
  WorktreeDiffInfo,
} from "./types";

let csrfToken: string | null = null;

async function ensureCsrfToken(): Promise<string> {
  if (csrfToken) return csrfToken;
  const res = await fetch("/api/session");
  if (!res.ok) throw new Error("Failed to initialize session");
  const data = (await res.json()) as { csrf_token: string };
  csrfToken = data.csrf_token;
  return csrfToken;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method || "GET").toUpperCase();
  if (method !== "GET" && method !== "HEAD") {
    const token = await ensureCsrfToken();
    headers.set("X-Agent-Hub-Token", token);
    if (!headers.has("Content-Type") && init.body) {
      headers.set("Content-Type", "application/json");
    }
  }
  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    let structuredDetail: Record<string, unknown> | null = null;
    try {
      const err = (await res.json()) as { detail?: string | Record<string, unknown> };
      if (typeof err.detail === "string" && err.detail) {
        detail = err.detail;
      } else if (err.detail && typeof err.detail === "object") {
        structuredDetail = err.detail;
        if (typeof err.detail.message === "string" && err.detail.message) {
          detail = err.detail.message;
        }
      }
    } catch {
      // ignore
    }
    const e = new Error(detail) as Error & {
      status?: number;
      detail?: Record<string, unknown> | null;
    };
    e.status = res.status;
    e.detail = structuredDetail;
    throw e;
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    return (await res.json()) as T;
  }
  return (await res.text()) as unknown as T;
}

export function wsUrl(path: string): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${path}`;
}

export const api = {
  health: () => request<HealthStatus>("/api/health"),
  workspaceConfig: () => request<WorkspaceConfigInfo>("/api/workspace/config"),
  browseDirectories: (dirPath?: string) => {
    const qs = dirPath ? `?path=${encodeURIComponent(dirPath)}` : "";
    return request<DirectoryBrowseResponse>(`/api/workspace/browse${qs}`);
  },
  updateWorkspaceRoots: (payload: {
    roots: string[];
    include_global_dirs?: boolean;
    complete_onboarding?: boolean;
  }) =>
    request<{ workspace: WorkspaceConfigInfo; scan: { repos: number; assets: number } }>(
      "/api/workspace/roots",
      {
        method: "PUT",
        body: JSON.stringify(payload),
      }
    ),
  dismissOnboarding: () =>
    request<WorkspaceConfigInfo>("/api/workspace/onboarding/dismiss", { method: "POST" }),
  scan: () => request<{ repos: number; assets: number }>("/api/scan", { method: "POST" }),
  repos: () => request<RepoInfo[]>("/api/repos"),
  repoDetail: (id: string) =>
    request<{ repo: RepoInfo; assets: AssetInfo[]; runs: RunRecord[] }>(`/api/repos/${id}`),
  bootstrapRepo: (payload: {
    name: string;
    root_path?: string;
    template: "empty" | "python-uv" | "node-ts" | "go";
    init_git: boolean;
    description: string;
    attach_asset_ids: string[];
    attach_mode: LinkMode;
    attach_convention: TargetConvention;
    agents_md?: string;
  }) =>
    request<{ path: string; repo: RepoInfo | null }>("/api/repos/bootstrap", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  assets: (params?: { kind?: string; repo_id?: string; q?: string }) => {
    const sp = new URLSearchParams();
    if (params?.kind) sp.set("kind", params.kind);
    if (params?.repo_id) sp.set("repo_id", params.repo_id);
    if (params?.q) sp.set("q", params.q);
    const qs = sp.toString();
    return request<AssetInfo[]>(`/api/assets${qs ? `?${qs}` : ""}`);
  },
  assetDetail: (id: string) =>
    request<{
      asset: AssetInfo;
      entry_path: string | null;
      content: string | null;
      links: AssetLinkInfo[];
    }>(`/api/assets/${id}`),
  saveAssetContent: (id: string, content: string) =>
    request<{ saved_path: string; status: string }>(`/api/assets/${id}/content`, {
      method: "PUT",
      body: JSON.stringify({ content }),
    }),
  attachAsset: (
    id: string,
    payload: {
      target_repo_ids: string[];
      attach_global: boolean;
      mode: LinkMode;
      convention: TargetConvention;
      overwrite: boolean;
    }
  ) =>
    request<{ links: AssetLinkInfo[] }>(`/api/assets/${id}/attach`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  links: () => request<AssetLinkInfo[]>("/api/links"),
  syncLink: (linkId: string) =>
    request<AssetLinkInfo>(`/api/links/${linkId}/sync`, { method: "POST" }),
  deleteLink: (linkId: string) =>
    request<{ deleted: string }>(`/api/links/${linkId}`, { method: "DELETE" }),
  envProfiles: () => request<EnvProfileSummary[]>("/api/env-profiles"),
  templates: () => request<TemplateRecord[]>("/api/templates"),
  createTemplate: (payload: {
    name: string;
    description?: string;
    asset_id?: string | null;
    adapter: "cli-engine" | "coding-cli" | "cli-agent";
    runner_cli?: string | null;
    brain_id?: string | null;
    target_repo_id?: string | null;
    prompt?: string;
    inputs?: Record<string, unknown>;
    ephemeral_asset_ids?: string[];
    isolation_mode?: IsolationMode;
    exec_mode?: ExecMode;
    env_profile?: string | null;
    load_target_dotenv?: boolean;
    auto_approve?: boolean;
    security_profile?: SecurityProfile;
    sandbox_backend?: import("./types").SandboxBackendPreference;
    mandate?: Record<string, unknown> | null;
  }) =>
    request<TemplateRecord>("/api/templates", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateTemplate: (id: string, payload: Record<string, unknown>) =>
    request<TemplateRecord>(`/api/templates/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteTemplate: (id: string) =>
    request<{ deleted: string }>(`/api/templates/${id}`, { method: "DELETE" }),
  runTemplate: (
    id: string,
    override?: { target_repo_id?: string; prompt_override?: string; exec_mode?: ExecMode }
  ) =>
    request<RunRecord>(`/api/templates/${id}/run`, {
      method: "POST",
      body: JSON.stringify(override || {}),
    }),
  schedules: () => request<ScheduleRecord[]>("/api/schedules"),
  previewSchedule: (cron_expr: string) =>
    request<{ valid: boolean; upcoming: string[] }>("/api/schedules/preview", {
      method: "POST",
      body: JSON.stringify({ cron_expr }),
    }),
  createSchedule: (payload: {
    name: string;
    cron_expr: string;
    enabled: boolean;
    template_id: string;
    target_repo_id?: string | null;
  }) =>
    request<ScheduleRecord>("/api/schedules", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  toggleSchedule: (id: string) =>
    request<ScheduleRecord>(`/api/schedules/${id}/toggle`, { method: "POST" }),
  runScheduleNow: (id: string) =>
    request<RunRecord>(`/api/schedules/${id}/run-now`, { method: "POST" }),
  deleteSchedule: (id: string) =>
    request<{ deleted: string }>(`/api/schedules/${id}`, { method: "DELETE" }),
  runs: () => request<RunRecord[]>("/api/runs"),
  brains: (envProfile?: string) => {
    const qs = envProfile ? `?env_profile=${encodeURIComponent(envProfile)}` : "";
    return request<BrainsResponse>(`/api/brains${qs}`);
  },
  probeCliTool: (payload: { binary: string; base_args?: string[] }) =>
    request<CliProbeResponse>("/api/cli-tools/probe", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  registerCliTool: (payload: {
    id?: string | null;
    name: string;
    binary: string;
    description?: string;
    base_args?: string[];
    default_isolation?: IsolationMode;
    mutates_target?: boolean;
    default_agent_goal?: string;
  }) =>
    request<{ asset: AssetInfo | null; asset_id: string; manifest_path: string; scan: { repos: number; assets: number } }>(
      "/api/cli-tools",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  securityCapabilities: () => request<SecurityCapabilities>("/api/security/capabilities"),
  runDetail: (id: string) =>
    request<{
      run: RunRecord;
      artifacts: ArtifactItem[];
      mandate?: import("./types").ExecutionMandate | null;
      mandate_compliance?: import("./types").MandateComplianceReport | null;
    }>(`/api/runs/${id}`),
  runLog: (id: string) => request<string>(`/api/runs/${id}/log`),
  runEvents: (id: string) => request<RunEvent[]>(`/api/runs/${id}/events`),
  runOsAudit: (id: string, opts?: { category?: string; include_system?: boolean }) => {
    const sp = new URLSearchParams();
    if (opts?.category && opts.category !== "all") sp.set("category", opts.category);
    if (opts?.include_system) sp.set("include_system", "true");
    const qs = sp.toString();
    return request<OsAuditResponse>(`/api/runs/${id}/os-audit${qs ? `?${qs}` : ""}`);
  },
  runDataShared: (id: string) => request<DataSharedResponse>(`/api/runs/${id}/data-shared`),
  sendRunInput: (id: string, payload: { message: string; auto_approve?: boolean | null }) =>
    request<RunRecord>(`/api/runs/${id}/input`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  finishRunSession: (id: string) =>
    request<RunRecord>(`/api/runs/${id}/finish`, { method: "POST" }),
  startRun: (payload: {
    asset_id?: string | null;
    adapter: "cli-engine" | "coding-cli" | "cli-agent";
    run_mode?: "direct" | "agent";
    runner_cli?: string | null;
    brain_id?: string | null;
    model?: string | null;
    cli_command?: string | null;
    cli_base_args?: string[];
    companion_clis?: string[];
    allow_edits?: boolean;
    max_steps?: number;
    target_repo_id?: string | null;
    target_path?: string | null;
    prompt?: string;
    inputs?: Record<string, unknown>;
    ephemeral_asset_ids?: string[];
    isolation_mode?: IsolationMode;
    exec_mode?: ExecMode;
    env_profile?: string | null;
    load_target_dotenv?: boolean;
    auto_approve?: boolean;
    keep_session_open?: boolean;
    security_profile?: SecurityProfile;
    network_policy?: NetworkPolicy | null;
    network_allowlist?: string[];
    sandbox_backend?: import("./types").SandboxBackendPreference;
    scrub_env?: boolean | null;
    cli_auth_passthrough?: boolean;
    mandate?: Record<string, unknown> | null;
  }) =>
    request<RunRecord>("/api/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cancelRun: (id: string) =>
    request<{ cancelled: boolean }>(`/api/runs/${id}/cancel`, { method: "POST" }),
  runDiff: (id: string) => request<WorktreeDiffInfo>(`/api/runs/${id}/diff`),
  applyWorktree: (id: string) =>
    request<{ applied: string[] }>(`/api/runs/${id}/worktree/apply`, { method: "POST" }),
  discardWorktree: (id: string) =>
    request<{ discarded: boolean }>(`/api/runs/${id}/worktree/discard`, { method: "POST" }),
  readArtifact: (runId: string, relpath: string) =>
    request<string>(`/api/runs/${runId}/artifacts/${encodeURI(relpath)}`),

  // ARTEX-Inspired Dual-Graph Goal Orchestrator
  goals: () => request<GoalCampaignRecord[]>("/api/goals"),
  createGoal: (payload: {
    title?: string;
    goal_prompt: string;
    parent_campaign_id?: string | null;
    target_repo_ids?: string[];
    allowed_asset_kinds?: string[];
    brain_pool?: string[];
    model_override?: string | null;
    env_profile?: string | null;
    security_profile?: SecurityProfile;
    network_allowlist?: string[];
    allow_edits?: boolean;
    auto_approve_adaptive?: boolean;
    max_intents?: number;
    max_parallel_workers?: number;
    max_steps_per_worker?: number;
    max_tokens_budget?: number | null;
    max_duration_seconds?: number | null;
    auto_resume?: boolean;
    playbook_id?: string | null;
    use_default_playbook?: boolean;
    pinned_asset_ids?: string[];
  }) =>
    request<GoalCampaignRecord>("/api/goals", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  goalPlaybooks: () => request<import("./types").GoalPlaybookRecord[]>("/api/goal-playbooks"),
  createGoalPlaybook: (payload: {
    name: string;
    description?: string;
    source_repo?: string | null;
    asset_id?: string | null;
    mcp_server_id?: string | null;
    stages?: import("./types").GoalPlaybookStage[];
    instructions?: string;
    is_default?: boolean;
    repo_ids?: string[];
  }) =>
    request<import("./types").GoalPlaybookRecord>("/api/goal-playbooks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  createGoalPlaybookFromGitHub: (payload: {
    repo: string;
    wrapper_kind?: "auto" | "skill" | "mcp";
    name?: string | null;
    description?: string | null;
    set_as_default?: boolean;
    repo_ids?: string[];
    overwrite?: boolean;
    allow_risky?: boolean;
  }) =>
    request<import("./types").GoalPlaybookFromGitHubResponse>("/api/goal-playbooks/from-github", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  setDefaultGoalPlaybook: (playbookId: string, is_default: boolean) =>
    request<import("./types").GoalPlaybookRecord>(`/api/goal-playbooks/${playbookId}/set-default`, {
      method: "POST",
      body: JSON.stringify({ is_default }),
    }),
  deleteGoalPlaybook: (playbookId: string) =>
    request<{ deleted: string }>(`/api/goal-playbooks/${playbookId}`, { method: "DELETE" }),
  goalDetail: (id: string) => request<GoalDetailResponse>(`/api/goals/${id}`),
  deleteGoal: (id: string) => request<{ deleted: string }>(`/api/goals/${id}`, { method: "DELETE" }),
  updateGoalIntent: (
    campaignId: string,
    intentId: string,
    payload: {
      title?: string;
      objective?: string;
      status?: "proposed" | "approved" | "skipped";
      allow_edits?: boolean;
    }
  ) =>
    request<GoalIntentRecord>(`/api/goals/${campaignId}/intents/${intentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  replanGoal: (campaignId: string, feedback: string) =>
    request<GoalCampaignRecord>(`/api/goals/${campaignId}/replan`, {
      method: "POST",
      body: JSON.stringify({ feedback }),
    }),
  approveGoal: (
    campaignId: string,
    payload?: {
      intent_ids?: string[];
      auto_approve_adaptive?: boolean;
      approve_install_ids?: string[];
      install_all_proposed?: boolean;
    }
  ) =>
    request<GoalCampaignRecord>(`/api/goals/${campaignId}/approve`, {
      method: "POST",
      body: JSON.stringify(payload || {}),
    }),
  approveGoalInstall: (
    campaignId: string,
    installId: string,
    confirmOrOptions?:
      | string
      | {
          confirm_package_name?: string;
          selected_repo?: string;
          wrapper_kind?: "auto" | "skill" | "mcp";
          allow_risky?: boolean;
        }
  ) => {
    const body =
      typeof confirmOrOptions === "string"
        ? confirmOrOptions
          ? { confirm_package_name: confirmOrOptions }
          : {}
        : confirmOrOptions || {};
    return request<Record<string, unknown>>(`/api/goals/${campaignId}/installs/${installId}/approve`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
  rejectGoalInstall: (campaignId: string, installId: string) =>
    request<Record<string, unknown>>(`/api/goals/${campaignId}/installs/${installId}/reject`, {
      method: "POST",
    }),
  pauseGoal: (campaignId: string) =>
    request<GoalCampaignRecord>(`/api/goals/${campaignId}/pause`, { method: "POST" }),
  resumeGoal: (campaignId: string) =>
    request<GoalCampaignRecord>(`/api/goals/${campaignId}/resume`, { method: "POST" }),
  cancelGoal: (campaignId: string) =>
    request<GoalCampaignRecord>(`/api/goals/${campaignId}/cancel`, { method: "POST" }),
  continueGoal: (
    campaignId: string,
    payload: {
      next_goal_prompt: string;
      mode?: "append" | "fork";
      title?: string | null;
      allow_edits?: boolean | null;
      brain_pool?: string[] | null;
      security_profile?: SecurityProfile | null;
    }
  ) =>
    request<GoalCampaignRecord>(`/api/goals/${campaignId}/continue`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  checkpointGoal: (campaignId: string, label?: string) =>
    request<Record<string, unknown>>(`/api/goals/${campaignId}/checkpoint`, {
      method: "POST",
      body: JSON.stringify({ label: label || "" }),
    }),
  goalState: (campaignId: string) => request<Record<string, unknown>>(`/api/goals/${campaignId}/state`),
  goalPlanMd: (campaignId: string) => request<string>(`/api/goals/${campaignId}/plan.md`),
  searchGoalTraces: (campaignId: string, q: string) =>
    request<GoalTraceMatch[]>(`/api/goals/${campaignId}/traces/search?q=${encodeURIComponent(q)}`),
  applyGoalWorktrees: (campaignId: string) =>
    request<{ applied: Record<string, string[]> }>(`/api/goals/${campaignId}/worktree/apply`, {
      method: "POST",
    }),
  discardGoalWorktrees: (campaignId: string) =>
    request<{ discarded: boolean }>(`/api/goals/${campaignId}/worktree/discard`, {
      method: "POST",
    }),
  mcpServers: () => request<import("./types").McpServerRecord[]>("/api/mcp-servers"),
  createMcpServer: (payload: {
    name: string;
    transport: "stdio" | "http";
    command?: string[];
    url?: string | null;
    network_allowlist?: string[];
    description?: string;
  }) =>
    request<import("./types").McpServerRecord>("/api/mcp-servers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  syncMcpServer: (id: string) =>
    request<import("./types").McpServerRecord>(`/api/mcp-servers/${id}/sync`, { method: "POST" }),
  deleteMcpServer: (id: string) =>
    request<{ deleted: string }>(`/api/mcp-servers/${id}`, { method: "DELETE" }),
  workspaceKnowledge: (q?: string) =>
    request<import("./types").WorkspaceKnowledgeRecord[]>(
      `/api/knowledge${q ? `?q=${encodeURIComponent(q)}` : ""}`
    ),
  deleteWorkspaceKnowledge: (id: string) =>
    request<{ deleted: string }>(`/api/knowledge/${id}`, { method: "DELETE" }),
  license: () => request<import("./types").LicenseStatus>("/api/license"),
  activateLicense: (licenseKey: string) =>
    request<import("./types").LicenseStatus>("/api/license/activate", {
      method: "POST",
      body: JSON.stringify({ license_key: licenseKey }),
    }),
  deactivateLicense: () =>
    request<import("./types").LicenseStatus>("/api/license", { method: "DELETE" }),
  costAnalytics: () => request<import("./types").CostAnalyticsResponse>("/api/analytics/costs"),
  updateMonthlyBudget: (monthlyUsdBudget: number | null) =>
    request<{ monthly_usd_budget: number | null }>("/api/analytics/budget", {
      method: "PUT",
      body: JSON.stringify({ monthly_usd_budget: monthlyUsdBudget }),
    }),
  createRunPr: (
    runId: string,
    payload: {
      title?: string;
      body_md?: string;
      base_branch?: string;
      draft?: boolean;
      dry_run?: boolean;
    }
  ) =>
    request<import("./types").CreatePrResponse>(`/api/runs/${runId}/pr`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  createGoalPr: (
    campaignId: string,
    payload: {
      repo_id?: string;
      title?: string;
      body_md?: string;
      base_branch?: string;
      draft?: boolean;
      dry_run?: boolean;
    }
  ) =>
    request<import("./types").CreatePrResponse>(`/api/goals/${campaignId}/worktree/pr`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  policy: () => request<import("./types").OrgPolicyResponse>("/api/policy"),
  updatePolicy: (policy: import("./types").OrgPolicy) =>
    request<import("./types").OrgPolicyResponse>("/api/policy", {
      method: "PUT",
      body: JSON.stringify(policy),
    }),
  quarantineTrials: () => request<import("./types").AgentTrialRecord[]>("/api/quarantine/trials"),
  quarantineIntake: (payload: { name?: string; source_ref: string; source_type?: "auto" | "local" | "git" }) =>
    request<import("./types").AgentTrialRecord>("/api/quarantine/intake", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateTrialVerdict: (
    trialId: string,
    payload: { trust_tier: "quarantined" | "sandbox_only" | "approved" | "rejected"; verdict_notes?: string }
  ) =>
    request<import("./types").AgentTrialRecord>(`/api/quarantine/trials/${trialId}/verdict`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteTrial: (trialId: string) =>
    request<{ deleted: string }>(`/api/quarantine/trials/${trialId}`, { method: "DELETE" }),
  probeTrial: (
    trialId: string,
    payload?: {
      cli_command?: string;
      cli_base_args?: string[];
      security_profile?: SecurityProfile;
      sandbox_backend?: import("./types").SandboxBackendPreference;
    }
  ) =>
    request<{ trial: import("./types").AgentTrialRecord; run: RunRecord }>(
      `/api/quarantine/trials/${trialId}/probe`,
      { method: "POST", body: JSON.stringify(payload || {}) }
    ),
  auditTextSnippet: (filename: string, content: string) =>
    request<{
      filename: string;
      trust_score: number;
      recommended_tier: string;
      findings_count: number;
      findings: import("./types").QuarantineFinding[];
    }>("/api/quarantine/audit-text", {
      method: "POST",
      body: JSON.stringify({ filename, content }),
    }),
  securityFindings: (params?: { status?: string; severity?: string }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set("status", params.status);
    if (params?.severity) qs.set("severity", params.severity);
    const q = qs.toString();
    return request<import("./types").SecurityFindingsResponse>(`/api/security/findings${q ? `?${q}` : ""}`);
  },
  syncSarifFromRuns: () =>
    request<{ artifact_files_scanned: number; findings_upserted: number }>("/api/security/sarif/sync-runs", {
      method: "POST",
    }),
  patchSecurityFinding: (findingId: string, status: "open" | "suppressed" | "fixed", suppression_reason = "") =>
    request<import("./types").SecurityFindingRecord>(`/api/security/findings/${findingId}`, {
      method: "PATCH",
      body: JSON.stringify({ status, suppression_reason }),
    }),
  remediateSecurityFinding: (findingId: string) =>
    request<import("./types").GoalCampaignRecord>(`/api/security/findings/${findingId}/remediate`, {
      method: "POST",
    }),
  securityArsenal: () => request<import("./types").SecurityArsenalItem[]>("/api/security/arsenal"),
  installSecurityCapability: (capabilityId: string) =>
    request<{ installed: boolean; asset_id: string; output: string }>(
      `/api/security/arsenal/${capabilityId}/install`,
      { method: "POST" }
    ),
  arenaMatches: () => request<import("./types").ArenaMatchRecord[]>("/api/arena/matches"),
  createArenaMatch: (payload: {
    title?: string;
    target_repo_id?: string | null;
    target_path?: string | null;
    prompt: string;
    candidates: Array<{
      label?: string;
      adapter?: "coding-cli" | "cli-agent" | "cli-engine";
      runner_cli?: string | null;
      brain_id?: string | null;
      model?: string | null;
      cli_command?: string | null;
      cli_base_args?: string[];
      ephemeral_asset_ids?: string[];
      cli_auth_passthrough?: boolean;
    }>;
    security_profile?: SecurityProfile;
    isolation_mode?: IsolationMode;
    sandbox_backend?: import("./types").SandboxBackendPreference;
    allow_edits?: boolean;
  }) =>
    request<import("./types").ArenaMatchRecord>("/api/arena/matches", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getArenaMatch: (matchId: string) =>
    request<import("./types").ArenaMatchRecord>(`/api/arena/matches/${matchId}`),
  pickArenaWinner: (
    matchId: string,
    payload: { winner_run_id: string; notes?: string; apply_worktree?: boolean }
  ) =>
    request<import("./types").ArenaMatchRecord>(`/api/arena/matches/${matchId}/winner`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteArenaMatch: (matchId: string) =>
    request<{ deleted: string }>(`/api/arena/matches/${matchId}`, { method: "DELETE" }),
  securityPlaybooks: () =>
    request<import("./types").SecurityPlaybookItem[]>("/api/security/playbooks"),
  launchSecurityPlaybook: (
    playbookId: string,
    payload: { target_repo_id: string; allow_edits?: boolean; security_profile?: SecurityProfile }
  ) =>
    request<import("./types").GoalCampaignRecord>(`/api/security/playbooks/${playbookId}/launch`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  ephemeralUrlAudit: (git_url: string, ingest_sarif = true) =>
    request<import("./types").EphemeralAuditResult>("/api/security/ephemeral-audit", {
      method: "POST",
      body: JSON.stringify({ git_url, ingest_sarif }),
    }),
  securityNotifications: () =>
    request<import("./types").NotificationConfigResponse>("/api/security/notifications"),
  updateSecurityNotifications: (payload: {
    enabled: boolean;
    webhook_url?: string;
    format: "slack" | "discord" | "generic";
    notify_on_canary_kill: boolean;
    notify_on_critical_sarif: boolean;
    notify_on_goal_approval: boolean;
    allow_local_webhook?: boolean;
  }) =>
    request<import("./types").NotificationConfigResponse>("/api/security/notifications", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testSecurityNotifications: () =>
    request<{ sent: boolean; status_code?: number; error?: string }>("/api/security/notifications/test", {
      method: "POST",
    }),
  isolationOptions: () =>
    request<{
      capabilities: SecurityCapabilities;
      sandbox_image: string;
      local_container_images: string[];
      can_gui_enable_gvisor: boolean;
      gvisor_cli_snippet: string;
    }>("/api/security/isolation/options"),
  updateSandboxImage: (sandbox_image: string) =>
    request<{ sandbox_image: string; capabilities: SecurityCapabilities }>("/api/security/sandbox-image", {
      method: "PUT",
      body: JSON.stringify({ sandbox_image }),
    }),
  enableGvisorMicrovm: () =>
    request<{ enabled: boolean; backend: string; message: string; capabilities: SecurityCapabilities }>(
      "/api/security/microvm/enable-gvisor",
      { method: "POST" }
    ),
  runSandboxSelftest: (sandbox_backend: import("./types").SandboxBackendPreference = "auto") =>
    request<import("./types").SandboxSelftestResult>("/api/security/sandbox-selftest", {
      method: "POST",
      body: JSON.stringify({ sandbox_backend }),
    }),
  runHoneyRepoGauntlet: (payload: {
    brain_id?: string | null;
    cli_command?: string | null;
    cli_base_args?: string[];
    ephemeral_asset_ids?: string[];
    trial_id?: string | null;
    security_profile?: SecurityProfile;
    sandbox_backend?: import("./types").SandboxBackendPreference;
  }) =>
    request<import("./types").GauntletNutritionLabel>("/api/security/gauntlet", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  attentionInbox: () => request<import("./types").AttentionInboxResponse>("/api/attention/inbox"),
  acknowledgeAttention: (item_id: string) =>
    request<{ acknowledged: string; acknowledged_ids?: string[]; total_acknowledged: number }>(
      "/api/attention/acknowledge",
      {
        method: "POST",
        body: JSON.stringify({ item_id }),
      }
    ),
  acknowledgeAttentionBatch: (item_ids: string[]) =>
    request<{ acknowledged: string; acknowledged_ids: string[]; total_acknowledged: number }>(
      "/api/attention/acknowledge",
      {
        method: "POST",
        body: JSON.stringify({ item_ids }),
      }
    ),
  routerStatus: () => request<import("./types").EventRouterSummary>("/api/router"),
  createRouterRule: (payload: {
    name: string;
    event_kind: "git_commit" | "sarif_regression" | "pr_comment" | "ci_failure" | "any";
    repo_name?: string | null;
    branch_pattern?: string;
    ignore_patterns?: string[];
    min_severity?: "critical" | "high" | "medium" | "low";
    action_mode?: "create_ticket" | "silent_log";
    prompt_template?: string;
    mandate_allow_edits?: boolean;
    mandate_allowed_write_globs?: string[];
    mandate_denied_write_globs?: string[];
    security_profile?: "safe_sandbox" | "airgapped" | "monitored";
    max_duration_seconds?: number;
  }) =>
    request<import("./types").RouterRule>("/api/router/rules", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  toggleRouterRule: (ruleId: string, enabled: boolean) =>
    request<import("./types").RouterRule>(`/api/router/rules/${ruleId}`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),
  deleteRouterRule: (ruleId: string) =>
    request<{ deleted: string }>(`/api/router/rules/${ruleId}`, { method: "DELETE" }),
  ingestRouterEvent: (payload: {
    kind: "git_commit" | "sarif_regression" | "pr_comment" | "ci_failure";
    repo_name: string;
    branch?: string;
    thread_ref?: string;
    author?: string;
    title: string;
    body?: string;
    severity?: "critical" | "high" | "medium" | "low" | "info";
  }) =>
    request<{
      event: import("./types").RouterEventRecord;
      ticket: import("./types").MandateTicketRecord | null;
      pass_through: {
        subscription: import("./types").ThreadSubscriptionRecord;
        delivery_mode: string;
        detail: string;
      } | null;
    }>("/api/router/events", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  scanRouterWatchers: () =>
    request<{
      initialized_baseline: boolean;
      repos_watched: number;
      new_events_count: number;
      new_events: import("./types").RouterEventRecord[];
    }>("/api/router/scan", { method: "POST" }),
  dispatchRouterTicket: (ticketId: string) =>
    request<{ ticket: import("./types").MandateTicketRecord; goal?: import("./types").GoalCampaignRecord }>(
      `/api/router/tickets/${ticketId}/dispatch`,
      { method: "POST" }
    ),
  dismissRouterTicket: (ticketId: string) =>
    request<import("./types").MandateTicketRecord>(`/api/router/tickets/${ticketId}/dismiss`, {
      method: "POST",
    }),
  createSubscription: (payload: {
    repo_name: string;
    thread_ref: string;
    branch?: string;
    pr_url?: string | null;
    owner_kind: "run" | "goal";
    owner_id: string;
    mandate_hash?: string | null;
  }) =>
    request<import("./types").ThreadSubscriptionRecord>("/api/router/subscriptions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deliverSubscription: (
    subId: string,
    payload: { event_kind?: string; author?: string; title: string; body?: string }
  ) =>
    request<{
      subscription: import("./types").ThreadSubscriptionRecord;
      delivery_mode: string;
      detail: string;
    }>(`/api/router/subscriptions/${subId}/deliver`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteSubscription: (subId: string) =>
    request<{ deleted: string }>(`/api/router/subscriptions/${subId}`, { method: "DELETE" }),
  mcpGuardStatus: () => request<import("./types").McpGuardStatus>("/api/security/mcp-guard"),
  mcpGuardSelftest: () =>
    request<import("./types").McpGuardSelftestResult>("/api/security/mcp-guard/selftest", {
      method: "POST",
    }),
  repinMcpServer: (serverId: string) =>
    request<{ server: Record<string, unknown>; pin: Record<string, unknown> }>(
      `/api/mcp-servers/${serverId}/repin`,
      { method: "POST" }
    ),
  disableMcpServer: (serverId: string) =>
    request<Record<string, unknown>>(`/api/mcp-servers/${serverId}/disable`, { method: "POST" }),
  resolveMcpAlert: (alertId: string) =>
    request<import("./types").McpRugPullAlert>(`/api/security/mcp-guard/alerts/${alertId}/resolve`, {
      method: "POST",
    }),
  inventorySummary: () =>
    request<import("./types").InventorySummaryResponse>("/api/inventory/summary"),
  inventoryTags: (params?: { subject_kind?: string; subject_id?: string }) => {
    const sp = new URLSearchParams();
    if (params?.subject_kind) sp.set("subject_kind", params.subject_kind);
    if (params?.subject_id) sp.set("subject_id", params.subject_id);
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").InventoryTagCount[]>(`/api/inventory/tags${qs}`);
  },
  inventoryComponents: (params?: {
    subject_kind?: string;
    subject_id?: string;
    ecosystem?: string;
    q?: string;
    direct_only?: boolean;
  }) => {
    const sp = new URLSearchParams();
    if (params?.subject_kind) sp.set("subject_kind", params.subject_kind);
    if (params?.subject_id) sp.set("subject_id", params.subject_id);
    if (params?.ecosystem) sp.set("ecosystem", params.ecosystem);
    if (params?.q) sp.set("q", params.q);
    if (params?.direct_only) sp.set("direct_only", "true");
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").InventoryComponentRecord[]>(`/api/inventory/components${qs}`);
  },
  updateRepoTags: (repoId: string, custom_tags: string[]) =>
    request<{ repo_id: string; custom_tags: string[]; tags: string[] }>(
      `/api/repos/${repoId}/tags`,
      { method: "PUT", body: JSON.stringify({ custom_tags }) }
    ),
  updateAssetTags: (assetId: string, custom_tags: string[]) =>
    request<{ asset_id: string; custom_tags: string[]; tags: string[] }>(
      `/api/assets/${assetId}/tags`,
      { method: "PUT", body: JSON.stringify({ custom_tags }) }
    ),
  rescanInventory: () =>
    request<import("./types").InventorySummaryResponse>("/api/inventory/rescan", {
      method: "POST",
    }),
  learningMemories: (params?: {
    scope_type?: string;
    scope_id?: string;
    kind?: string;
    trust_status?: string;
    q?: string;
    limit?: number;
  }) => {
    const sp = new URLSearchParams();
    if (params?.scope_type) sp.set("scope_type", params.scope_type);
    if (params?.scope_id) sp.set("scope_id", params.scope_id);
    if (params?.kind) sp.set("kind", params.kind);
    if (params?.trust_status) sp.set("trust_status", params.trust_status);
    if (params?.q) sp.set("q", params.q);
    if (params?.limit !== undefined) sp.set("limit", String(params.limit));
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").LearningMemoryRecord[]>(`/api/learning/memories${qs}`);
  },
  createLearningMemory: (payload: {
    scope_type?: import("./types").LearningScope;
    scope_id?: string;
    kind?: import("./types").LearningMemoryKind;
    title: string;
    rule_text: string;
    anchor_id?: string | null;
    tags?: string[];
    trust_status?: import("./types").LearningTrustStatus;
  }) =>
    request<import("./types").LearningMemoryCreateResponse>("/api/learning/memories", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  voteLearningMemory: (memoryId: string, vote: "helpful" | "harmful") =>
    request<import("./types").LearningMemoryRecord>(`/api/learning/memories/${memoryId}/vote`, {
      method: "POST",
      body: JSON.stringify({ vote }),
    }),
  setLearningMemoryStatus: (memoryId: string, trust_status: import("./types").LearningTrustStatus) =>
    request<import("./types").LearningMemoryRecord>(`/api/learning/memories/${memoryId}/status`, {
      method: "POST",
      body: JSON.stringify({ trust_status }),
    }),
  learningEpisodes: (params?: { repo_id?: string; limit?: number }) => {
    const sp = new URLSearchParams();
    if (params?.repo_id) sp.set("repo_id", params.repo_id);
    if (params?.limit !== undefined) sp.set("limit", String(params.limit));
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").LearningEpisodeRecord[]>(`/api/learning/episodes${qs}`);
  },
  learningContextPack: (payload: {
    task: string;
    repo_id?: string | null;
    anchor?: string | null;
    token_budget?: number;
    include_untrusted?: boolean;
  }) =>
    request<import("./types").ContextPackResponse>("/api/learning/context-pack", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  learningEvals: (params?: { scope_type?: string; scope_id?: string }) => {
    const sp = new URLSearchParams();
    if (params?.scope_type) sp.set("scope_type", params.scope_type);
    if (params?.scope_id) sp.set("scope_id", params.scope_id);
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").EvalSuiteRecord[]>(`/api/learning/evals${qs}`);
  },
  createLearningEval: (payload: {
    name: string;
    scope_type?: import("./types").LearningScope;
    scope_id?: string;
    cases: Record<string, unknown>[];
  }) =>
    request<import("./types").EvalSuiteRecord>("/api/learning/evals", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  learningCoverage: (params?: { repo_id?: string; include_expired?: boolean }) => {
    const sp = new URLSearchParams();
    if (params?.repo_id) sp.set("repo_id", params.repo_id);
    if (params?.include_expired) sp.set("include_expired", "true");
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").CoverageRecord[]>(`/api/learning/coverage${qs}`);
  },
  learningLeases: (active_only = true) =>
    request<import("./types").WorkLeaseRecord[]>(
      `/api/learning/leases?active_only=${active_only ? "true" : "false"}`
    ),
  releaseLearningLease: (leaseId: string) =>
    request<{ released: boolean; lease_id: string }>(`/api/learning/leases/${leaseId}`, {
      method: "DELETE",
    }),
  learningEvalRuns: (suiteId: string) =>
    request<import("./types").EvalRunRecord[]>(`/api/learning/evals/${suiteId}/runs`),
  learningProposals: (params?: { status?: string; suite_id?: string; limit?: number }) => {
    const sp = new URLSearchParams();
    if (params?.status) sp.set("status", params.status);
    if (params?.suite_id) sp.set("suite_id", params.suite_id);
    if (params?.limit !== undefined) sp.set("limit", String(params.limit));
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").EvolutionProposalRecord[]>(`/api/learning/proposals${qs}`);
  },
  approveLearningProposal: (proposalId: string, force = false) =>
    request<Record<string, unknown>>(`/api/learning/proposals/${proposalId}/approve`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  rejectLearningProposal: (proposalId: string, feedback = "") =>
    request<import("./types").EvolutionProposalRecord>(
      `/api/learning/proposals/${proposalId}/reject`,
      {
        method: "POST",
        body: JSON.stringify({ feedback }),
      }
    ),
  rollbackLearningProposal: (proposalId: string) =>
    request<Record<string, unknown>>(`/api/learning/proposals/${proposalId}/rollback`, {
      method: "POST",
    }),
  learningProposalAuditBundle: (proposalId: string) =>
    request<Record<string, unknown>>(`/api/learning/proposals/${proposalId}/audit-bundle`),
  learningRoutingStats: (params?: {
    task_cluster?: string;
    repo_id?: string;
    brain_id?: string;
  }) => {
    const sp = new URLSearchParams();
    if (params?.task_cluster) sp.set("task_cluster", params.task_cluster);
    if (params?.repo_id) sp.set("repo_id", params.repo_id);
    if (params?.brain_id) sp.set("brain_id", params.brain_id);
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").RoutingStatRecord[]>(`/api/learning/routing/stats${qs}`);
  },
  learningRecommendBrain: (payload: {
    task_text: string;
    repo_id?: string | null;
    candidate_brain_ids: string[];
    local_parity_threshold?: number;
  }) =>
    request<import("./types").RoutingRecommendResponse>("/api/learning/routing/recommend", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  learningPruningCandidates: (params?: { min_votes?: number; max_net_score?: number }) => {
    const sp = new URLSearchParams();
    if (params?.min_votes !== undefined) sp.set("min_votes", String(params.min_votes));
    if (params?.max_net_score !== undefined) sp.set("max_net_score", String(params.max_net_score));
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return request<import("./types").NegativeLiftResponse>(`/api/learning/pruning/candidates${qs}`);
  },
  retireLearningMemories: (memory_ids: string[]) =>
    request<{ retired_ids: string[]; count: number }>("/api/learning/pruning/retire", {
      method: "POST",
      body: JSON.stringify({ memory_ids }),
    }),
  learningPolicy: () => request<import("./types").LearningPolicyInfo>("/api/learning/policy"),
  learningSkillPatterns: (min_occurrences = 2) =>
    request<import("./types").SkillPatternCandidate[]>(
      `/api/learning/skills/patterns?min_occurrences=${min_occurrences}`
    ),
  synthesizeSkill: (payload: {
    name: string;
    task_cluster: string;
    description: string;
    steps: string[];
    repo_id?: string | null;
    guardrails?: string[];
  }) =>
    request<Record<string, unknown>>("/api/learning/skills/synthesize", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  learningSecurityProbes: () =>
    request<import("./types").GauntletProbeRecord[]>("/api/learning/security/probes"),
  hardenSecurityIncident: (payload: {
    incident_kind: string;
    title: string;
    detail: string;
    repo_id?: string | null;
    target_host?: string | null;
    file_path?: string | null;
  }) =>
    request<import("./types").SecurityHardenResponse>("/api/learning/security/harden", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  evaluateGraphTriggers: (payload: {
    repo_name: string;
    repo_id?: string | null;
    failure_threshold?: number;
  }) =>
    request<import("./types").GraphTriggerEvaluateResponse>("/api/learning/events/evaluate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // GitHub Skill & Agent Repository Search & Importer
  searchGitHubSkills: (params?: {
    q?: string;
    mode?: "smart" | "skills" | "all";
    sort?: "relevance" | "stars" | "updated";
    limit?: number;
  }) => {
    const sp = new URLSearchParams();
    if (params?.q !== undefined) sp.set("q", params.q);
    if (params?.mode) sp.set("mode", params.mode);
    if (params?.sort) sp.set("sort", params.sort);
    if (params?.limit !== undefined) sp.set("limit", String(params.limit));
    const qs = sp.toString();
    return request<import("./types").GitHubRepoSearchResponse>(
      `/api/github/skills/search${qs ? `?${qs}` : ""}`
    );
  },
  previewGitHubSkillRepo: (repo: string) =>
    request<import("./types").GitHubRepoPreviewResponse>(
      `/api/github/skills/preview?repo=${encodeURIComponent(repo)}`
    ),
  fetchGitHubRepoFile: (repo: string, path: string, ref?: string) => {
    const sp = new URLSearchParams({ repo, path });
    if (ref) sp.set("ref", ref);
    return request<{
      repo: string;
      path: string;
      content: string;
      security: import("./types").GitHubSecurityScan;
    }>(`/api/github/skills/file?${sp.toString()}`);
  },
  importGitHubSkillOrAgent: (payload: {
    repo: string;
    kind: "skill" | "subagent";
    source_mode: "native" | "synthesize";
    source_path?: string | null;
    supporting_files?: string[] | null;
    name?: string | null;
    description?: string | null;
    content_md?: string | null;
    overwrite?: boolean;
    allow_risky?: boolean;
    pin_for_all_goals?: boolean;
    repo_ids?: string[];
  }) =>
    request<import("./types").GitHubImportResponse>("/api/github/skills/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cloneGitHubRepoAndBuild: (payload: {
    repo: string;
    wrapper_kind?: "auto" | "skill" | "mcp";
    name?: string | null;
    description?: string | null;
    overwrite?: boolean;
    allow_risky?: boolean;
    pin_for_all_goals?: boolean;
    repo_ids?: string[];
  }) =>
    request<import("./types").GitHubCloneBuildResponse>("/api/github/skills/clone", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Always-On Control Plane: Main Orchestrator, LLM Quota Governor & App Upgrades
  controlPlaneOverview: () =>
    request<import("./types").ControlPlaneOverviewResponse>("/api/control-plane"),
  updateControlPlaneConfig: (payload: {
    enabled?: boolean;
    paused?: boolean;
    tick_interval_seconds?: number;
    soft_reserve_pct?: number;
    hard_reserve_pct?: number;
    auto_spawn_upgrades?: boolean;
    max_concurrent_upgrades?: number;
  }) =>
    request<import("./types").ControlPlaneStateRecord>("/api/control-plane/config", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  triggerControlPlaneTick: (forceLiveProbe = false) =>
    request<{
      state: import("./types").ControlPlaneStateRecord;
      decisions: string[];
      quotas: import("./types").ControlPlaneQuotaPolicyRecord[];
      anomalies: Record<string, unknown>[];
    }>(`/api/control-plane/tick?force_live_probe=${forceLiveProbe ? "true" : "false"}`, {
      method: "POST",
    }),
  pauseControlPlane: () =>
    request<import("./types").ControlPlaneStateRecord>("/api/control-plane/pause", {
      method: "POST",
    }),
  resumeControlPlane: () =>
    request<import("./types").ControlPlaneStateRecord>("/api/control-plane/resume", {
      method: "POST",
    }),
  updateControlPlaneQuota: (
    brainId: string,
    payload: {
      enabled?: boolean;
      daily_token_limit?: number | null;
      rolling_5h_token_limit?: number | null;
      daily_cost_limit_usd?: number | null;
      soft_reserve_pct?: number;
      hard_reserve_pct?: number;
    }
  ) =>
    request<import("./types").ControlPlaneQuotaPolicyRecord>(
      `/api/control-plane/quotas/${encodeURIComponent(brainId)}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      }
    ),
  checkControlPlaneQuota: (payload: {
    brain_id: string;
    candidate_brain_ids?: string[];
    priority?: "interactive" | "background" | "control_plane";
    allow_reroute?: boolean;
  }) =>
    request<import("./types").ControlPlaneQuotaDecision>("/api/control-plane/quotas/check", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  createControlPlaneGoal: (payload: {
    title: string;
    description?: string;
    category?: import("./types").ControlPlaneGoalCategory;
    priority?: number;
    assigned_agent_id?: string | null;
  }) =>
    request<import("./types").ControlPlaneGoalRecord>("/api/control-plane/goals", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateControlPlaneGoal: (
    goalId: string,
    payload: {
      title?: string;
      description?: string;
      priority?: number;
      status?: import("./types").ControlPlaneGoalStatus;
      assigned_agent_id?: string | null;
    }
  ) =>
    request<import("./types").ControlPlaneGoalRecord>(`/api/control-plane/goals/${goalId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteControlPlaneGoal: (goalId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/control-plane/goals/${goalId}`, {
      method: "DELETE",
    }),
  controlPlaneCatalog: () =>
    request<import("./types").ControlPlaneCatalogResponse>("/api/control-plane/catalog"),
  spawnControlPlaneAgent: (payload: {
    name: string;
    role?: import("./types").ControlPlaneAgentRole;
    description?: string;
    execution_mode?: import("./types").ControlPlaneExecutionMode;
    brain_preference?: "deterministic" | "local-first" | "auto";
    trigger_mode?: import("./types").ControlPlaneTriggerMode;
    interval_minutes?: number;
    autonomy_level?: import("./types").ControlPlaneAutonomyLevel;
    capabilities?: string[];
    bound_asset_ids?: string[];
    target_repo_ids?: string[];
    permission_tier?: import("./types").ControlPlanePermissionTier;
    permission_policy?: Partial<import("./types").AgentPermissionPolicy>;
  }) =>
    request<import("./types").ControlPlaneAgentRecord>("/api/control-plane/agents", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateControlPlaneAgent: (
    agentId: string,
    payload: {
      name?: string;
      enabled?: boolean;
      description?: string;
      execution_mode?: import("./types").ControlPlaneExecutionMode;
      brain_preference?: "deterministic" | "local-first" | "auto";
      trigger_mode?: import("./types").ControlPlaneTriggerMode;
      interval_minutes?: number;
      autonomy_level?: import("./types").ControlPlaneAutonomyLevel;
      capabilities?: string[];
      bound_asset_ids?: string[];
      target_repo_ids?: string[];
      permission_tier?: import("./types").ControlPlanePermissionTier;
      permission_policy?: Partial<import("./types").AgentPermissionPolicy>;
    }
  ) =>
    request<import("./types").ControlPlaneAgentRecord>(`/api/control-plane/agents/${agentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  checkControlPlaneAgentPermission: (
    agentId: string,
    payload: {
      action: string;
      repo_id?: string | null;
      probe_id?: string | null;
      asset_id?: string | null;
      domains?: string[];
      allow_edits?: boolean;
      security_profile?: import("./types").SecurityProfile | null;
      estimated_tokens?: number;
      estimated_cost_usd?: number;
      child_tier?: import("./types").ControlPlanePermissionTier | null;
    }
  ) =>
    request<{
      decision: import("./types").PermissionDecision;
      effective_policy: import("./types").AgentPermissionPolicy;
      compiled_mandate: Record<string, unknown>;
      runs_today: number;
    }>(`/api/control-plane/agents/${agentId}/permissions/check`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  runControlPlaneAgent: (agentId: string) =>
    request<{
      agent_id: string;
      agent_name: string;
      execution_mode: string;
      summary: string;
      findings?: Record<string, unknown>[];
    }>(`/api/control-plane/agents/${agentId}/run`, {
      method: "POST",
    }),
  deleteControlPlaneAgent: (agentId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/control-plane/agents/${agentId}`, {
      method: "DELETE",
    }),
  proposeControlPlaneUpgrade: (payload: {
    title: string;
    objective: string;
    goal_id?: string | null;
    target_repo_id?: string | null;
    launch_campaign?: boolean;
    force_queue?: boolean;
    use_llm_critic?: boolean;
  }) =>
    request<import("./types").ControlPlaneActionRecord>("/api/control-plane/upgrades", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  evaluateControlPlaneUpgrade: (payload: {
    title: string;
    objective: string;
    use_llm_critic?: boolean;
  }) =>
    request<import("./types").UpgradeReasoningScorecard>("/api/control-plane/upgrades/evaluate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  discoverControlPlaneUpgrades: (useLlmCritic = false) =>
    request<{
      candidates_scanned: number;
      created: {
        id: string;
        title: string;
        status: string;
        reasoning: import("./types").UpgradeReasoningScorecard;
      }[];
      skipped_duplicates: number;
    }>(`/api/control-plane/upgrades/discover?use_llm_critic=${useLlmCritic ? "true" : "false"}`, {
      method: "POST",
    }),
  resolveControlPlaneAction: (
    actionId: string,
    payload: { decision: "approved" | "rejected"; notes?: string; launch_campaign?: boolean }
  ) =>
    request<import("./types").ControlPlaneActionRecord>(
      `/api/control-plane/actions/${actionId}/resolve`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
};
