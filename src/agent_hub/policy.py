"""Declarative Policy-as-Code guardrails engine (`~/.config/agent-hub/policy.yaml`).

Enforces organization and personal security policies at runtime BEFORE any run,
goal campaign, or capability installation executes.
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from agent_hub.config import HubConfig


class PolicyViolationError(ValueError):
    """Raised when an action violates the active Agent Hub Policy-as-Code rules."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = list(violations)
        super().__init__("Policy violation: " + "; ".join(self.violations))


class LearningPolicy(BaseModel):
    enabled: bool = True
    auto_apply_lessons: bool = False
    require_inbox_for_skills: bool = True
    prefer_local_reflector: bool = True
    monthly_usd_cap: float = Field(default=5.0, ge=0.0)
    min_eval_delta: float = Field(default=0.01, ge=0.0, le=1.0)
    block_learning_from_quarantine: bool = True


class ControlPlanePolicy(BaseModel):
    """Filesystem ceiling (`policy.yaml`) capping every Control Plane agent's permissions."""

    max_agent_tier: str = "L3_delegator"  # L0_observer | L1_advisor | L2_sandboxed_executor | L3_delegator
    allow_agent_goal_launch: bool = True
    allow_agent_spawning: bool = True
    require_human_approval_for_upgrades: bool = True
    forbid_unrestricted_control_plane: bool = True
    global_denied_write_globs: list[str] = Field(
        default_factory=lambda: [
            ".github/workflows/**",
            "scripts/issue_license.py",
            "**/policy.yaml",
            "**/.env",
            "**/.env.*",
            "**/*.pem",
            "**/*.key",
        ]
    )
    global_allowed_domains: list[str] = Field(default_factory=list)
    max_agent_daily_tokens: int | None = Field(default=None, ge=0)
    max_agent_daily_usd: float | None = Field(default=None, ge=0.0)


class OrgPolicy(BaseModel):
    enabled: bool = True
    forbid_unrestricted: bool = False
    require_sandbox_for_goals: bool = False
    forbid_unvetted_installs: bool = False
    require_human_approval_for_adaptive: bool = False
    max_goal_tokens_budget: int | None = Field(default=None, ge=1000)
    max_monthly_usd_spend: float | None = Field(default=None, ge=0.0)
    blocked_domains: list[str] = Field(default_factory=list)
    allowed_domains_only: list[str] = Field(default_factory=list)
    learning: LearningPolicy = Field(default_factory=LearningPolicy)
    control_plane: ControlPlanePolicy = Field(default_factory=ControlPlanePolicy)


def policy_file_path(cfg: HubConfig) -> Path:
    override = os.environ.get("AGENT_HUB_POLICY_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return cfg.config_dir / "policy.yaml"


def load_policy(cfg: HubConfig) -> OrgPolicy:
    p = policy_file_path(cfg)
    if not p.is_file():
        return OrgPolicy()
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return OrgPolicy(**raw)
    except Exception:
        pass
    return OrgPolicy()


def save_policy(cfg: HubConfig, policy: OrgPolicy) -> Path:
    p = policy_file_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(policy.model_dump(), sort_keys=False), encoding="utf-8")
    return p


def _host_matches_pattern(host: str, pattern: str) -> bool:
    h = host.strip().lower().lstrip(".")
    pat = pattern.strip().lower()
    if not h or not pat:
        return False
    if fnmatch.fnmatch(h, pat):
        return True
    if pat.startswith("*.") and h == pat[2:]:
        return True
    return False


def _check_domains(policy: OrgPolicy, domains: list[str]) -> list[str]:
    violations: list[str] = []
    for d in domains:
        clean = d.strip().lower()
        if not clean:
            continue
        for blocked in policy.blocked_domains:
            if _host_matches_pattern(clean, blocked):
                violations.append(f"Domain '{clean}' is blocked by policy rule '{blocked}'.")
                break
        if policy.allowed_domains_only:
            if not any(_host_matches_pattern(clean, allow) for allow in policy.allowed_domains_only):
                violations.append(
                    f"Domain '{clean}' is not in policy allowed_domains_only list."
                )
    return violations


def evaluate_run_policy(
    policy: OrgPolicy,
    *,
    security_profile: str,
    network_allowlist: list[str],
    current_month_usd: float = 0.0,
) -> list[str]:
    if not policy.enabled:
        return []
    violations: list[str] = []
    if policy.forbid_unrestricted and security_profile == "unrestricted":
        violations.append("Security profile 'unrestricted' is forbidden by active policy.")
    violations.extend(_check_domains(policy, network_allowlist))
    if (
        policy.max_monthly_usd_spend is not None
        and policy.max_monthly_usd_spend > 0
        and current_month_usd >= policy.max_monthly_usd_spend
    ):
        violations.append(
            f"Monthly USD spend ceiling reached (${current_month_usd:.2f} / ${policy.max_monthly_usd_spend:.2f})."
        )
    return violations


def evaluate_goal_policy(
    policy: OrgPolicy,
    *,
    security_profile: str,
    network_allowlist: list[str],
    auto_approve_adaptive: bool,
    max_tokens_budget: int | None,
    current_month_usd: float = 0.0,
) -> list[str]:
    if not policy.enabled:
        return []
    violations = evaluate_run_policy(
        policy,
        security_profile=security_profile,
        network_allowlist=network_allowlist,
        current_month_usd=current_month_usd,
    )
    if policy.require_sandbox_for_goals and security_profile not in ("safe_sandbox", "airgapped"):
        violations.append(
            f"Goals must run in 'safe_sandbox' or 'airgapped' profile (got '{security_profile}')."
        )
    if policy.require_human_approval_for_adaptive and auto_approve_adaptive:
        violations.append("Adaptive auto-approval is disabled by policy; human approval is required.")
    if (
        policy.max_goal_tokens_budget is not None
        and max_tokens_budget is not None
        and max_tokens_budget > policy.max_goal_tokens_budget
    ):
        violations.append(
            f"Goal token budget ({max_tokens_budget:,}) exceeds policy maximum ({policy.max_goal_tokens_budget:,})."
        )
    return violations


def evaluate_install_policy(
    policy: OrgPolicy,
    *,
    install_kind: str,
    vetted: bool,
) -> list[str]:
    if not policy.enabled:
        return []
    violations: list[str] = []
    if install_kind == "github_repo":
        violations.extend(_check_domains(policy, ["github.com", "api.github.com"]))
        if policy.forbid_unvetted_installs and not vetted:
            violations.append("Cloning unvetted third-party GitHub repositories is forbidden by active policy.")
    elif policy.forbid_unvetted_installs and install_kind == "package_cli" and not vetted:
        violations.append("Installing unvetted third-party packages is forbidden by active policy.")
    return violations


def evaluate_learning_policy(
    policy: OrgPolicy,
    *,
    target_kind: str,
    current_month_usd: float = 0.0,
    from_quarantine: bool = False,
) -> list[str]:
    if not policy.enabled:
        return []
    violations: list[str] = []
    lp = policy.learning
    if not lp.enabled:
        violations.append("Self-learning mutations are disabled by active policy.")
    if lp.block_learning_from_quarantine and from_quarantine:
        violations.append("Positive learning from quarantined/untrusted runs is forbidden by policy.")
    if lp.monthly_usd_cap > 0 and current_month_usd >= lp.monthly_usd_cap:
        violations.append(
            f"Monthly self-learning USD cap reached (${current_month_usd:.2f} / ${lp.monthly_usd_cap:.2f})."
        )
    return violations


def enforce_policy_violations(violations: list[str]) -> None:
    if violations:
        raise PolicyViolationError(violations)


def policy_summary_dict(cfg: HubConfig) -> dict[str, Any]:
    pol = load_policy(cfg)
    p = policy_file_path(cfg)
    return {
        "policy": pol.model_dump(),
        "policy_path": str(p),
        "file_exists": p.is_file(),
    }
