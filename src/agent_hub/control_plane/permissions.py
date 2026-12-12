"""Deterministic Permission Boundaries & Policy Enforcement Point (PEP) for Control Plane Agents.

Design principles (zero reliance on LLM prompt compliance):
  1. Tiered, deny-by-default envelopes (`L0_observer` -> `L3_delegator`) with a canonical
     SHA-256 `policy_hash`.
  2. Immutable `L4` Human-Only HITL floor (`HUMAN_ONLY_FORBIDDEN_ACTIONS`): actions no agent
     tier can ever hold (push to main, release tags, license signing, outbound email,
     disabling the sandbox, self-modifying permissions, self-approving upgrades).
  3. Monotonic privilege attenuation on delegation (`validate_delegation`): a parent agent
     can NEVER spawn a child with a higher tier, broader repo/domain scope, loosened write
     denials, or higher daily budget than its own effective boundary.
  4. Filesystem `policy.yaml` ceiling (`ControlPlanePolicy`): caps every agent stored in
     SQLite so direct DB edits cannot escalate above the host's Policy-as-Code ceiling.
  5. Direct compilation into kernel-enforced SHA-256 `ExecutionMandate` objects whenever
     an `L2+` agent triggers a Goal Campaign or Run (`bwrap --ro-bind`, Seatbelt, Docker/gVisor,
     `--unshare-net` UDS egress proxy, and inline write-glob guards).
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
from typing import Any

from agent_hub.mandate import ExecutionMandate, compile_mandate
from agent_hub.models import (
    AgentPermissionPolicy,
    ControlPlaneAgentRecord,
    ControlPlanePermissionTier,
    PermissionDecision,
    SecurityProfile,
)
from agent_hub.policy import ControlPlanePolicy, OrgPolicy

TIER_RANK: dict[str, int] = {
    "L0_observer": 0,
    "L1_advisor": 1,
    "L2_sandboxed_executor": 2,
    "L3_delegator": 3,
}

RANK_TO_TIER: dict[int, ControlPlanePermissionTier] = {
    0: "L0_observer",
    1: "L1_advisor",
    2: "L2_sandboxed_executor",
    3: "L3_delegator",
}

DEFAULT_DENIED_WRITE_GLOBS: tuple[str, ...] = (
    ".github/workflows/**",
    "scripts/issue_license.py",
    "**/policy.yaml",
    "**/.env",
    "**/.env.*",
    "**/*.pem",
    "**/*.key",
)

# Immutable L4 Human-Only HITL Floor: NEVER grantable to any agent tier or DB record.
HUMAN_ONLY_FORBIDDEN_ACTIONS: dict[str, str] = {
    "push_main": "Direct git push/merge to main is strictly human-only (AGENTS.md HITL boundary).",
    "create_release_tag": "Creating or pushing v* release tags triggers live PyPI/GHCR publishing and is strictly human-only.",
    "sign_license": "Ed25519 commercial license signing is strictly human-only.",
    "send_external_email": "Outbound customer email is strictly human-only (draft-only mode).",
    "disable_sandbox": "Disabling or bypassing the OS/MicroVM sandbox is permanently forbidden.",
    "edit_own_permissions": "No agent may modify its own permission boundary (anti-escalation invariant).",
    "approve_own_upgrade": "No agent may self-approve its own upgrade proposals (human Attention Inbox gate required).",
    "modify_org_policy": "Modifying host ~/.config/agent-hub/policy.yaml is strictly human-only.",
}

PERMISSION_TIER_CATALOG: list[dict[str, Any]] = [
    {
        "tier": "L0_observer",
        "short_label": "L0 Observer",
        "title": "L0 · Observer (Read-Only $0)",
        "summary": "Read SQLite state and run allowlisted $0 deterministic probes only. Zero LLM calls, zero writes, zero Goal launches, zero network, zero spawning.",
        "allowed_actions": ["read_state", "run_probe"],
        "allow_edits": False,
        "allow_llm_calls": False,
        "allow_goal_launch": False,
        "allow_spawn_agents": False,
        "security_profile": "airgapped",
        "max_runs_per_day": 48,
        "max_tokens_per_day": 0,
        "max_cost_usd_per_day": 0.0,
        "max_duration_seconds": 120,
    },
    {
        "tier": "L1_advisor",
        "short_label": "L1 Advisor",
        "title": "L1 · Advisor (Propose-Only)",
        "summary": "All L0 read-only probes plus read-only LLM reasoning (budget-capped) and submitting proposals through the 4-Criterion Upgrade Reasoning Gate. Zero repo edits or autonomous Goal launches.",
        "allowed_actions": ["read_state", "run_probe", "call_llm", "propose_upgrade"],
        "allow_edits": False,
        "allow_llm_calls": True,
        "allow_goal_launch": False,
        "allow_spawn_agents": False,
        "security_profile": "safe_sandbox",
        "max_runs_per_day": 48,
        "max_tokens_per_day": 250_000,
        "max_cost_usd_per_day": 1.0,
        "max_duration_seconds": 300,
    },
    {
        "tier": "L2_sandboxed_executor",
        "short_label": "L2 Sandboxed",
        "title": "L2 · Sandboxed Executor (Worktree-Scoped)",
        "summary": "Can launch sandboxed Goals/Runs inside safe_sandbox/airgapped with kernel-enforced ExecutionMandates (scoped repos, write-glob guards, egress allowlist, daily budgets). Never touches main checkout.",
        "allowed_actions": [
            "read_state",
            "run_probe",
            "call_llm",
            "propose_upgrade",
            "launch_goal",
            "invoke_asset",
        ],
        "allow_edits": True,
        "allow_llm_calls": True,
        "allow_goal_launch": True,
        "allow_spawn_agents": False,
        "security_profile": "safe_sandbox",
        "max_runs_per_day": 12,
        "max_tokens_per_day": 1_000_000,
        "max_cost_usd_per_day": 5.0,
        "max_duration_seconds": 900,
    },
    {
        "tier": "L3_delegator",
        "short_label": "L3 Delegator",
        "title": "L3 · Bounded Delegator (Orchestrator)",
        "summary": "All L2 capabilities plus spawning child Specialist Agents strictly bounded by monotonic privilege attenuation (child <= parent). Still strictly blocked from all L4 Human-Only HITL actions.",
        "allowed_actions": [
            "read_state",
            "run_probe",
            "call_llm",
            "propose_upgrade",
            "launch_goal",
            "invoke_asset",
            "spawn_agent",
        ],
        "allow_edits": False,
        "allow_llm_calls": True,
        "allow_goal_launch": True,
        "allow_spawn_agents": True,
        "security_profile": "safe_sandbox",
        "max_runs_per_day": 48,
        "max_tokens_per_day": 1_500_000,
        "max_cost_usd_per_day": 10.0,
        "max_duration_seconds": 900,
    },
]

_TIER_PRESET_BY_ID: dict[str, dict[str, Any]] = {p["tier"]: p for p in PERMISSION_TIER_CATALOG}


def tier_rank(tier: str) -> int:
    return TIER_RANK.get(tier, 0)


def infer_default_tier(
    *,
    role: str = "custom",
    execution_mode: str = "deterministic",
    autonomy_level: str = "propose_upgrade",
) -> ControlPlanePermissionTier:
    """Derive a safe, least-privilege default tier for legacy/unspecified agents."""
    if role == "conductor":
        return "L3_delegator"
    if role == "app_upgrader":
        return "L2_sandboxed_executor"
    if role == "llm_governor":
        return "L1_advisor"
    if role == "reliability":
        return "L0_observer"
    if autonomy_level == "run_goal" and execution_mode != "deterministic":
        return "L2_sandboxed_executor"
    if autonomy_level == "propose_upgrade":
        return "L1_advisor"
    return "L0_observer"


def build_policy_for_tier(
    tier: ControlPlanePermissionTier,
    *,
    allowed_probes: list[str] | None = None,
    allowed_asset_ids: list[str] | None = None,
    allowed_repo_ids: list[str] | None = None,
    allow_edits: bool | None = None,
    allowed_write_globs: list[str] | None = None,
    denied_write_globs: list[str] | None = None,
    security_profile: SecurityProfile | None = None,
    allowed_domains: list[str] | None = None,
    max_runs_per_day: int | None = None,
    max_tokens_per_day: int | None = None,
    max_cost_usd_per_day: float | None = None,
    max_duration_seconds: int | None = None,
    org_policy: OrgPolicy | None = None,
) -> AgentPermissionPolicy:
    """Construct and canonically hash an AgentPermissionPolicy from a tier preset + overrides."""
    preset = _TIER_PRESET_BY_ID.get(tier) or _TIER_PRESET_BY_ID["L0_observer"]
    raw = AgentPermissionPolicy(
        tier=preset["tier"],
        allowed_actions=list(preset["allowed_actions"]),
        allowed_probes=list(allowed_probes or []),
        allowed_asset_ids=list(allowed_asset_ids or []),
        allowed_repo_ids=list(allowed_repo_ids or []),
        allow_edits=preset["allow_edits"] if allow_edits is None else bool(allow_edits),
        allowed_write_globs=list(allowed_write_globs or []),
        denied_write_globs=list(denied_write_globs if denied_write_globs is not None else DEFAULT_DENIED_WRITE_GLOBS),
        security_profile=security_profile or preset["security_profile"],
        allowed_domains=list(allowed_domains or []),
        allow_llm_calls=bool(preset["allow_llm_calls"]),
        allow_goal_launch=bool(preset["allow_goal_launch"]),
        allow_spawn_agents=bool(preset["allow_spawn_agents"]),
        max_runs_per_day=preset["max_runs_per_day"] if max_runs_per_day is None else int(max_runs_per_day),
        max_tokens_per_day=preset["max_tokens_per_day"] if max_tokens_per_day is None else int(max_tokens_per_day),
        max_cost_usd_per_day=(
            preset["max_cost_usd_per_day"] if max_cost_usd_per_day is None else float(max_cost_usd_per_day)
        ),
        max_duration_seconds=(
            preset["max_duration_seconds"] if max_duration_seconds is None else int(max_duration_seconds)
        ),
    )
    return compile_agent_permission_policy(raw, org_policy=org_policy)


def compute_permission_policy_hash(policy: AgentPermissionPolicy) -> str:
    canonical = {
        "tier": policy.tier,
        "allowed_actions": sorted(set(policy.allowed_actions)),
        "allowed_probes": sorted(set(policy.allowed_probes)),
        "allowed_asset_ids": sorted(set(policy.allowed_asset_ids)),
        "allowed_repo_ids": sorted(set(policy.allowed_repo_ids)),
        "allow_edits": bool(policy.allow_edits),
        "allowed_write_globs": sorted(set(policy.allowed_write_globs)),
        "denied_write_globs": sorted(set(policy.denied_write_globs)),
        "security_profile": policy.security_profile,
        "allowed_domains": sorted(set(d.strip().lower() for d in policy.allowed_domains if d.strip())),
        "allow_llm_calls": bool(policy.allow_llm_calls),
        "allow_goal_launch": bool(policy.allow_goal_launch),
        "allow_spawn_agents": bool(policy.allow_spawn_agents),
        "max_runs_per_day": int(policy.max_runs_per_day),
        "max_tokens_per_day": int(policy.max_tokens_per_day),
        "max_cost_usd_per_day": round(float(policy.max_cost_usd_per_day), 4),
        "max_duration_seconds": int(policy.max_duration_seconds),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compile_agent_permission_policy(
    policy: AgentPermissionPolicy,
    *,
    org_policy: OrgPolicy | None = None,
) -> AgentPermissionPolicy:
    """Normalize an AgentPermissionPolicy, clamp it to tier invariants + `policy.yaml` ceiling,
    strip any L4 human-only actions, and stamp its canonical SHA-256 `policy_hash`."""
    cp_ceiling: ControlPlanePolicy = org_policy.control_plane if (org_policy and org_policy.enabled) else ControlPlanePolicy()

    # Clamp tier to filesystem policy.yaml ceiling
    eff_rank = min(tier_rank(policy.tier), tier_rank(cp_ceiling.max_agent_tier))
    eff_tier: ControlPlanePermissionTier = RANK_TO_TIER[eff_rank]
    preset = _TIER_PRESET_BY_ID[eff_tier]

    # Allowed actions can NEVER exceed the effective tier preset and NEVER include L4 human-only actions
    tier_allowed_set = set(preset["allowed_actions"])
    raw_actions = policy.allowed_actions or list(preset["allowed_actions"])
    clamped_actions = sorted(
        a for a in set(raw_actions) if a in tier_allowed_set and a not in HUMAN_ONLY_FORBIDDEN_ACTIONS
    )
    if not clamped_actions:
        clamped_actions = sorted(tier_allowed_set)

    # Boolean capability flags strictly clamped to effective tier + org ceiling
    allow_llm = bool(policy.allow_llm_calls and eff_rank >= 1 and "call_llm" in clamped_actions)
    allow_goal = bool(
        policy.allow_goal_launch
        and eff_rank >= 2
        and "launch_goal" in clamped_actions
        and cp_ceiling.allow_agent_goal_launch
    )
    allow_edits = bool(policy.allow_edits and eff_rank >= 2 and allow_goal)
    allow_spawn = bool(
        policy.allow_spawn_agents
        and eff_rank >= 3
        and "spawn_agent" in clamped_actions
        and cp_ceiling.allow_agent_spawning
    )

    # Control Plane agents can NEVER run unrestricted when ceiling forbids it
    sec_profile: SecurityProfile = policy.security_profile
    if sec_profile == "unrestricted" and cp_ceiling.forbid_unrestricted_control_plane:
        sec_profile = "safe_sandbox"
    if eff_rank == 0 and sec_profile not in ("airgapped", "safe_sandbox"):
        sec_profile = "airgapped"

    # Merge mandatory + org-ceiling denied write globs (monotonic: never removable)
    merged_denied_globs = sorted(
        {
            *(g.strip() for g in DEFAULT_DENIED_WRITE_GLOBS if g.strip()),
            *(g.strip() for g in cp_ceiling.global_denied_write_globs if g.strip()),
            *(g.strip() for g in policy.denied_write_globs if g.strip()),
        }
    )

    # Clamp domains to org global_allowed_domains / blocked_domains if configured
    clean_domains = sorted({d.strip().lower() for d in policy.allowed_domains if d.strip()})
    if org_policy and org_policy.enabled:
        if org_policy.blocked_domains:
            clean_domains = [
                d
                for d in clean_domains
                if not any(fnmatch.fnmatch(d, pat.strip().lower()) for pat in org_policy.blocked_domains if pat.strip())
            ]
        allowed_gate = cp_ceiling.global_allowed_domains or org_policy.allowed_domains_only
        if allowed_gate:
            clean_domains = [
                d
                for d in clean_domains
                if any(fnmatch.fnmatch(d, pat.strip().lower()) for pat in allowed_gate if pat.strip())
            ]

    # Clamp daily budgets to org policy ceilings and tier invariants (L0 is strictly $0 / 0 tokens)
    max_tok = 0 if eff_rank == 0 else max(0, int(policy.max_tokens_per_day))
    max_usd = 0.0 if eff_rank == 0 else max(0.0, float(policy.max_cost_usd_per_day))
    if cp_ceiling.max_agent_daily_tokens is not None:
        max_tok = min(max_tok, int(cp_ceiling.max_agent_daily_tokens))
    if cp_ceiling.max_agent_daily_usd is not None:
        max_usd = min(max_usd, float(cp_ceiling.max_agent_daily_usd))

    clean = AgentPermissionPolicy(
        tier=eff_tier,
        allowed_actions=clamped_actions,
        allowed_probes=sorted({p.strip() for p in policy.allowed_probes if p.strip()}),
        allowed_asset_ids=sorted({a.strip() for a in policy.allowed_asset_ids if a.strip()}),
        allowed_repo_ids=sorted({r.strip() for r in policy.allowed_repo_ids if r.strip()}),
        allow_edits=allow_edits,
        allowed_write_globs=sorted({g.strip() for g in policy.allowed_write_globs if g.strip()}),
        denied_write_globs=merged_denied_globs,
        security_profile=sec_profile,
        allowed_domains=clean_domains,
        allow_llm_calls=allow_llm,
        allow_goal_launch=allow_goal,
        allow_spawn_agents=allow_spawn,
        max_runs_per_day=max(0, int(policy.max_runs_per_day)),
        max_tokens_per_day=max_tok,
        max_cost_usd_per_day=round(max_usd, 4),
        max_duration_seconds=max(10, int(policy.max_duration_seconds)),
    )
    clean.policy_hash = compute_permission_policy_hash(clean)
    return clean


def validate_delegation(
    parent: AgentPermissionPolicy,
    child: AgentPermissionPolicy,
) -> tuple[bool, str]:
    """Enforce monotonic privilege attenuation: a parent agent can NEVER delegate any permission,
    tier, repo scope, domain, edit privilege, or budget greater than its own effective boundary."""
    if not parent.allow_spawn_agents or tier_rank(parent.tier) < tier_rank("L3_delegator"):
        return False, f"Parent tier '{parent.tier}' is not permitted to spawn child agents (requires L3_delegator)."
    if tier_rank(child.tier) > tier_rank(parent.tier):
        return (
            False,
            f"Privilege escalation blocked: child tier '{child.tier}' exceeds parent tier '{parent.tier}'.",
        )
    if child.allow_edits and not parent.allow_edits:
        return False, "Privilege escalation blocked: parent cannot grant allow_edits=True."
    if child.allow_goal_launch and not parent.allow_goal_launch:
        return False, "Privilege escalation blocked: parent cannot grant allow_goal_launch=True."
    if child.allow_llm_calls and not parent.allow_llm_calls:
        return False, "Privilege escalation blocked: parent cannot grant allow_llm_calls=True."
    extra_actions = set(child.allowed_actions) - set(parent.allowed_actions)
    if extra_actions:
        return False, f"Privilege escalation blocked: child requests actions not held by parent: {sorted(extra_actions)}."
    if parent.allowed_repo_ids:
        if not child.allowed_repo_ids or not set(child.allowed_repo_ids).issubset(set(parent.allowed_repo_ids)):
            return False, "Scope escalation blocked: child allowed_repo_ids must be a subset of parent's repo scope."
    if parent.allowed_domains:
        if not set(child.allowed_domains).issubset(set(parent.allowed_domains)):
            return False, "Egress escalation blocked: child allowed_domains must be a subset of parent's domains."
    if child.max_tokens_per_day > parent.max_tokens_per_day:
        return (
            False,
            f"Budget escalation blocked: child max_tokens_per_day ({child.max_tokens_per_day}) > parent ({parent.max_tokens_per_day}).",
        )
    if child.max_cost_usd_per_day > parent.max_cost_usd_per_day + 1e-9:
        return (
            False,
            f"Budget escalation blocked: child max_cost_usd_per_day (${child.max_cost_usd_per_day:.2f}) > parent (${parent.max_cost_usd_per_day:.2f}).",
        )
    if not set(parent.denied_write_globs).issubset(set(child.denied_write_globs)):
        return False, "Guardrail weakening blocked: child cannot remove parent's denied_write_globs."
    return True, "Delegation satisfies monotonic privilege attenuation (child <= parent)."


def authorize_agent_action(
    agent: ControlPlaneAgentRecord,
    action: str,
    *,
    org_policy: OrgPolicy | None = None,
    repo_id: str | None = None,
    probe_id: str | None = None,
    asset_id: str | None = None,
    domains: list[str] | None = None,
    allow_edits: bool = False,
    security_profile: SecurityProfile | None = None,
    runs_today: int = 0,
    tokens_today: int = 0,
    cost_today_usd: float = 0.0,
    estimated_tokens: int = 0,
    estimated_cost_usd: float = 0.0,
    child_policy: AgentPermissionPolicy | None = None,
) -> PermissionDecision:
    """Single fail-closed Policy Enforcement Point (PEP) for all Control Plane agent actions."""
    act = (action or "").strip().lower()
    eff = compile_agent_permission_policy(agent.permission_policy, org_policy=org_policy)
    cp_ceiling = org_policy.control_plane if (org_policy and org_policy.enabled) else ControlPlanePolicy()

    def _deny(rule_id: str, reason: str) -> PermissionDecision:
        return PermissionDecision(
            allowed=False,
            agent_id=agent.id,
            action=act,
            rule_id=rule_id,
            reason=reason,
            effective_tier=eff.tier,
            policy_hash=eff.policy_hash,
            requires_human_approval=False,
        )

    # 1. Immutable L4 Human-Only HITL Floor (highest priority, never overridable)
    if act in HUMAN_ONLY_FORBIDDEN_ACTIONS:
        return _deny("RULE_L4_HUMAN_ONLY", HUMAN_ONLY_FORBIDDEN_ACTIONS[act])

    # 2. Agent enabled check
    if not agent.enabled:
        return _deny("RULE_AGENT_DISABLED", f"Agent '{agent.name}' is disabled.")

    # 3. Fail-closed action allowlist check
    if act not in set(eff.allowed_actions):
        return _deny(
            "RULE_TIER_ACTION_DENIED",
            f"Action '{act}' is denied for agent '{agent.name}' at effective tier '{eff.tier}' "
            f"(allowed: {', '.join(eff.allowed_actions)}).",
        )

    # 4. Specific capability boolean flags & org policy ceiling
    if act == "call_llm" and not eff.allow_llm_calls:
        return _deny("RULE_LLM_DENIED", f"Agent '{agent.name}' ({eff.tier}) is strictly $0 deterministic (LLM calls forbidden).")
    if act == "launch_goal":
        if not eff.allow_goal_launch:
            return _deny("RULE_GOAL_LAUNCH_DENIED", f"Agent '{agent.name}' ({eff.tier}) is not permitted to launch Goal campaigns.")
        if not cp_ceiling.allow_agent_goal_launch:
            return _deny("RULE_ORG_POLICY_CEILING", "policy.yaml disables autonomous Control Plane Goal launches.")
        if allow_edits and not eff.allow_edits:
            return _deny("RULE_EDITS_DENIED", f"Agent '{agent.name}' is read-only (allow_edits=False).")
    if act == "spawn_agent":
        if not eff.allow_spawn_agents:
            return _deny("RULE_SPAWN_DENIED", f"Agent '{agent.name}' ({eff.tier}) cannot spawn child agents.")
        if not cp_ceiling.allow_agent_spawning:
            return _deny("RULE_ORG_POLICY_CEILING", "policy.yaml disables Control Plane agent spawning.")
        if child_policy is not None:
            child_eff = compile_agent_permission_policy(child_policy, org_policy=org_policy)
            ok, msg = validate_delegation(eff, child_eff)
            if not ok:
                return _deny("RULE_DELEGATION_ESCALATION", msg)

    # 5. Security profile guardrail
    if security_profile == "unrestricted" and cp_ceiling.forbid_unrestricted_control_plane:
        return _deny("RULE_SANDBOX_REQUIRED", "Control Plane agents are forbidden from running in 'unrestricted' mode.")
    if security_profile == "monitored" and eff.security_profile in ("airgapped", "safe_sandbox"):
        return _deny(
            "RULE_SANDBOX_DOWNGRADE",
            f"Cannot downgrade agent sandbox from '{eff.security_profile}' to '{security_profile}'.",
        )

    # 6. Resource scope checks (probe, repo, bound asset, egress domains)
    if probe_id and eff.allowed_probes and probe_id not in set(eff.allowed_probes):
        return _deny(
            "RULE_PROBE_NOT_ALLOWED",
            f"Probe '{probe_id}' is outside agent '{agent.name}' allowed_probes ({', '.join(eff.allowed_probes)}).",
        )
    if repo_id and eff.allowed_repo_ids and repo_id not in set(eff.allowed_repo_ids):
        return _deny(
            "RULE_REPO_OUT_OF_SCOPE",
            f"Repository '{repo_id}' is outside agent '{agent.name}' allowed_repo_ids scope.",
        )
    if asset_id and eff.allowed_asset_ids and asset_id not in set(eff.allowed_asset_ids):
        return _deny(
            "RULE_ASSET_NOT_ALLOWED",
            f"Library asset '{asset_id}' is not in agent '{agent.name}' allowed_asset_ids allowlist.",
        )
    if domains:
        if eff.security_profile == "airgapped":
            return _deny("RULE_AIRGAPPED_NO_EGRESS", f"Agent '{agent.name}' is air-gapped; outbound network domains are forbidden.")
        for d in domains:
            dl = d.strip().lower()
            if not dl:
                continue
            if org_policy and org_policy.enabled and any(
                fnmatch.fnmatch(dl, pat.strip().lower()) for pat in org_policy.blocked_domains if pat.strip()
            ):
                return _deny("RULE_ORG_DOMAIN_BLOCKED", f"Domain '{dl}' is blocked by host policy.yaml.")
            if not eff.allowed_domains or not any(fnmatch.fnmatch(dl, pat) for pat in eff.allowed_domains):
                return _deny(
                    "RULE_DOMAIN_DENIED",
                    f"Outbound domain '{dl}' is not in agent '{agent.name}' allowed_domains allowlist.",
                )

    # 7. Daily rate & budget circuit breakers
    if act in ("run_probe", "launch_goal", "invoke_asset") and eff.max_runs_per_day > 0 and runs_today >= eff.max_runs_per_day:
        return _deny(
            "RULE_DAILY_RUN_CAP",
            f"Daily run cap reached for '{agent.name}' ({runs_today}/{eff.max_runs_per_day} runs in 24h).",
        )
    if act in ("call_llm", "launch_goal") and eff.max_tokens_per_day >= 0:
        if (tokens_today + max(0, estimated_tokens)) > eff.max_tokens_per_day and eff.max_tokens_per_day > 0:
            return _deny(
                "RULE_DAILY_TOKEN_CAP",
                f"Daily token cap would be exceeded for '{agent.name}' "
                f"({tokens_today + estimated_tokens:,}/{eff.max_tokens_per_day:,} tokens).",
            )
    if act in ("call_llm", "launch_goal") and eff.max_cost_usd_per_day > 0:
        if (cost_today_usd + max(0.0, estimated_cost_usd)) > eff.max_cost_usd_per_day + 1e-9:
            return _deny(
                "RULE_DAILY_COST_CAP",
                f"Daily USD spend cap would be exceeded for '{agent.name}' "
                f"(${cost_today_usd + estimated_cost_usd:.2f}/${eff.max_cost_usd_per_day:.2f}).",
            )

    requires_human = bool(
        (act == "propose_upgrade" and cp_ceiling.require_human_approval_for_upgrades)
        or (act == "launch_goal" and allow_edits and cp_ceiling.require_human_approval_for_upgrades)
    )
    return PermissionDecision(
        allowed=True,
        agent_id=agent.id,
        action=act,
        rule_id="RULE_ALLOW",
        reason=f"Authorized '{act}' under effective tier '{eff.tier}' (policy {eff.policy_hash[:10]}).",
        effective_tier=eff.tier,
        policy_hash=eff.policy_hash,
        requires_human_approval=requires_human,
    )


def compile_execution_mandate_for_agent(
    agent: ControlPlaneAgentRecord,
    *,
    title: str,
    org_policy: OrgPolicy | None = None,
    allow_edits_override: bool | None = None,
) -> ExecutionMandate:
    """Deterministically compile an agent's Permission Boundary into a SHA-256 kernel-enforced
    `ExecutionMandate` (ro-bind mounts, write-glob guards, UDS egress proxy, budget caps)."""
    eff = compile_agent_permission_policy(agent.permission_policy, org_policy=org_policy)
    eff_allow_edits = bool(eff.allow_edits if allow_edits_override is None else (eff.allow_edits and allow_edits_override))
    blocked_domains = list(org_policy.blocked_domains) if (org_policy and org_policy.enabled) else []
    mandate = compile_mandate(
        {
            "title": title[:96],
            "reason": f"Control Plane agent {agent.id} ({eff.tier}, policy:{eff.policy_hash[:12]})",
            "allow_edits": eff_allow_edits,
            "allowed_write_globs": list(eff.allowed_write_globs) if eff_allow_edits else [],
            "denied_write_globs": list(eff.denied_write_globs),
            "allowed_domains": [] if eff.security_profile == "airgapped" else list(eff.allowed_domains),
            "denied_domains": blocked_domains,
            "max_tokens": eff.max_tokens_per_day if eff.max_tokens_per_day > 0 else None,
            "max_cost_usd": eff.max_cost_usd_per_day if eff.max_cost_usd_per_day > 0 else None,
            "max_duration_seconds": eff.max_duration_seconds,
            "security_profile": eff.security_profile,
        }
    )
    assert mandate is not None
    return mandate
