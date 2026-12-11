"""LLM Quota & Exhaustion Governor Agent (`agent_llm_governor`).

Tracks real provider usage (live `agy usage` windows, HTTP rate-limit headers, and
rolling 5h/24h token & USD spend in SQLite) across every configured LLM brain and
enforces soft-reroute (default 25% remaining) and hard-reserve (default 15% remaining)
guardrails so background automation never exhausts a provider completely.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from typing import Any

from agent_hub.analytics import estimate_cost_usd, is_local_brain
from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.models import (
    ControlPlaneActionRecord,
    ControlPlaneQuotaDecision,
    ControlPlaneQuotaPolicyRecord,
    ControlPlaneQuotaPolicyUpdateRequest,
    ControlPlaneQuotaState,
)
from agent_hub.runner.providers import detect_brains

logger = logging.getLogger(__name__)

# Default conservative daily token budgets when a cloud provider has no live quota API.
# Users can customize or clear these per provider from the Control Plane UI / API.
DEFAULT_PROVIDER_LIMITS: dict[str, dict[str, Any]] = {
    "anthropic": {"daily_token_limit": 2_000_000, "rolling_5h_token_limit": 500_000, "daily_cost_limit_usd": 15.0},
    "openai": {"daily_token_limit": 2_000_000, "rolling_5h_token_limit": 500_000, "daily_cost_limit_usd": 15.0},
    "gemini": {"daily_token_limit": 3_000_000, "rolling_5h_token_limit": 800_000, "daily_cost_limit_usd": 10.0},
    "openrouter": {"daily_token_limit": 2_000_000, "rolling_5h_token_limit": 500_000, "daily_cost_limit_usd": 10.0},
    "coding-cli": {"daily_token_limit": 2_500_000, "rolling_5h_token_limit": 600_000, "daily_cost_limit_usd": None},
}

_AGY_USAGE_ROW_RE = re.compile(
    r"^(?P<bucket>.+?)\t+(?P<window>(?:Weekly|Five Hour|Daily|Hourly)\s+Limit\s+Remaining)\t+(?P<pct>\d+(?:\.\d+)?)%(?:\t+(?P<reset>\S+))?",
    re.IGNORECASE,
)


def parse_agy_usage_output(text: str) -> dict[str, Any] | None:
    """Parse tab-separated `agy usage` output into structured remaining percentages & resets.

    Example line:
      Gemini Models\\tWeekly Limit Remaining\\t42%\\t2026-12-13T00:28:30Z
      Gemini Models\\tFive Hour Limit Remaining\\t53%\\t2026-12-11T20:08:49Z
    """
    windows: list[dict[str, Any]] = []
    for raw_ln in (text or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        m = _AGY_USAGE_ROW_RE.match(ln)
        if not m:
            continue
        pct = float(m.group("pct"))
        bucket = m.group("bucket").strip()
        win = m.group("window").strip()
        reset = (m.group("reset") or "").strip() or None
        windows.append(
            {
                "bucket": bucket,
                "window": win,
                "remaining_pct": max(0.0, min(100.0, pct)),
                "reset_at": reset,
            }
        )
    if not windows:
        return None
    # Take the tightest active window so neither 5h nor weekly quota drains to 0%
    tightest = min(windows, key=lambda w: w["remaining_pct"])
    parts: list[str] = []
    for w in windows:
        short_b = "Gemini" if "gemini" in w["bucket"].lower() else "Claude/GPT" if "claude" in w["bucket"].lower() else w["bucket"][:16]
        short_w = "5h" if "five hour" in w["window"].lower() else "7d" if "weekly" in w["window"].lower() else w["window"][:8]
        parts.append(f"{short_b} {short_w}: {int(round(w['remaining_pct']))}%")
    return {
        "remaining_pct": tightest["remaining_pct"],
        "reset_at": tightest["reset_at"],
        "label": " · ".join(parts[:4]),
        "windows": windows,
    }


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _compute_policy_state(
    policy: ControlPlaneQuotaPolicyRecord,
    *,
    in_cooldown: bool = False,
) -> tuple[float, ControlPlaneQuotaState, str]:
    """Compute `(effective_remaining_pct, state, reason_label)` deterministically."""
    if is_local_brain(policy.brain_id) or is_local_brain(policy.provider):
        if (
            policy.daily_token_limit is None
            and policy.rolling_5h_token_limit is None
            and policy.daily_cost_limit_usd is None
            and policy.live_remaining_pct is None
        ):
            return 100.0, "unlimited", "Local model (unlimited)"

    candidates: list[tuple[float, str]] = []
    if policy.live_remaining_pct is not None:
        candidates.append(
            (
                max(0.0, min(100.0, float(policy.live_remaining_pct))),
                policy.live_window_label or "Live provider quota",
            )
        )
    if policy.daily_token_limit and policy.daily_token_limit > 0:
        rem = max(0.0, 100.0 * (1.0 - (policy.tokens_used_24h / float(policy.daily_token_limit))))
        candidates.append((rem, f"24h tokens: {policy.tokens_used_24h:,}/{policy.daily_token_limit:,}"))
    if policy.rolling_5h_token_limit and policy.rolling_5h_token_limit > 0:
        rem = max(0.0, 100.0 * (1.0 - (policy.tokens_used_5h / float(policy.rolling_5h_token_limit))))
        candidates.append((rem, f"5h tokens: {policy.tokens_used_5h:,}/{policy.rolling_5h_token_limit:,}"))
    if policy.daily_cost_limit_usd and policy.daily_cost_limit_usd > 0:
        rem = max(0.0, 100.0 * (1.0 - (policy.cost_used_24h_usd / float(policy.daily_cost_limit_usd))))
        candidates.append((rem, f"24h spend: ${policy.cost_used_24h_usd:.2f}/${policy.daily_cost_limit_usd:.2f}"))

    if not candidates:
        effective = 100.0
        label = policy.live_window_label or "Unbounded"
    else:
        effective, label = min(candidates, key=lambda x: x[0])

    effective = round(max(0.0, min(100.0, effective)), 1)
    if in_cooldown:
        return effective, "cooldown", f"Rate-limited / cooldown ({label})"
    if not policy.enabled:
        return 0.0, "hard_reserved", "Disabled by Control Plane policy"
    if effective <= float(policy.hard_reserve_pct):
        return effective, "hard_reserved", f"Hard reserve floor reached ({effective:.0f}% <= {policy.hard_reserve_pct:.0f}% · {label})"
    if effective <= float(policy.soft_reserve_pct):
        return effective, "soft_reroute", f"Soft reroute zone ({effective:.0f}% <= {policy.soft_reserve_pct:.0f}% · {label})"
    return effective, "healthy", label


class LLMGovernor:
    """Specialized Control Plane agent that monitors all configured LLMs and enforces
    soft-reroute & hard-reserve exhaustion protection."""

    def __init__(self, config: HubConfig, db: HubDatabase) -> None:
        self.config = config
        self.db = db
        self._last_agy_probe_mono: float = 0.0
        self._cached_agy_usage: dict[str, Any] | None = None
        # Ephemeral live header telemetry reported by llm_client / ModelPool (brain_id -> dict)
        self._live_header_telemetry: dict[str, dict[str, Any]] = {}
        self._cooldown_until: dict[str, float] = {}

    def record_provider_rate_limit(
        self,
        brain_id: str,
        *,
        remaining_pct: float | None = None,
        reset_at: str | None = None,
        label: str = "",
        cooldown_seconds: float | None = None,
    ) -> None:
        """Ingest live rate-limit telemetry or 429 cooldown signal from an API/CLI call."""
        bid = (brain_id or "").strip()
        if not bid:
            return
        if remaining_pct is not None:
            self._live_header_telemetry[bid] = {
                "remaining_pct": max(0.0, min(100.0, float(remaining_pct))),
                "reset_at": reset_at,
                "label": label or "API rate-limit header",
                "ts": time.monotonic(),
            }
        if cooldown_seconds and cooldown_seconds > 0:
            self._cooldown_until[bid] = time.monotonic() + float(cooldown_seconds)

    def _is_in_cooldown(self, brain_id: str) -> bool:
        return self._cooldown_until.get(brain_id, 0.0) > time.monotonic()

    def _probe_agy_usage_sync(self) -> dict[str, Any] | None:
        agy_bin = shutil.which("agy")
        if not agy_bin:
            return None
        try:
            res = subprocess.run(
                [agy_bin, "usage"],
                capture_output=True,
                text=True,
                timeout=8.0,
                check=False,
            )
            combined = f"{res.stdout}\n{res.stderr}"
            return parse_agy_usage_output(combined)
        except Exception as exc:
            logger.debug("agy usage probe failed: %s", exc)
            return None

    async def refresh_quotas(
        self,
        *,
        probe_live_clis: bool = True,
        force_live_probe: bool = False,
    ) -> list[ControlPlaneQuotaPolicyRecord]:
        """Synchronize quota policies for all detected brains and refresh usage & states."""
        now_iso = _utc_now()
        cp_state = await self.db.get_control_plane_state()
        detected = await asyncio.to_thread(detect_brains, self.config, env=dict(os.environ))
        existing_map = {p.brain_id: p for p in await self.db.list_control_plane_quotas()}
        usage_24h = await self.db.get_brain_usage_window(hours=24)
        usage_5h = await self.db.get_brain_usage_window(hours=5)

        # Throttled live probe for `agy usage` (at most once every 120s unless forced)
        if probe_live_clis:
            now_mono = time.monotonic()
            has_agy = any(b.id == "cli:agy" and b.available for b in detected.brains)
            if has_agy and (force_live_probe or (now_mono - self._last_agy_probe_mono) >= 120.0):
                parsed = await asyncio.to_thread(self._probe_agy_usage_sync)
                self._last_agy_probe_mono = now_mono
                if parsed is not None:
                    self._cached_agy_usage = parsed

        updated_records: list[ControlPlaneQuotaPolicyRecord] = []
        seen_ids: set[str] = set()

        for b in detected.brains:
            if not b.available and b.id not in existing_map:
                continue
            seen_ids.add(b.id)
            prev = existing_map.get(b.id)
            local = is_local_brain(b.id) or is_local_brain(b.provider)
            defaults = {} if local else DEFAULT_PROVIDER_LIMITS.get(b.provider, DEFAULT_PROVIDER_LIMITS["coding-cli"])

            u24 = usage_24h.get(b.id, {})
            u5 = usage_5h.get(b.id, {})
            tok24 = int(u24.get("tokens", 0))
            tok5 = int(u5.get("tokens", 0))
            cost24 = float(u24.get("cost_usd", 0.0))
            if cost24 <= 0.0 and tok24 > 0 and not local:
                est_c, _ = estimate_cost_usd(tok24, brain_or_model=b.id)
                cost24 = est_c

            live_pct = prev.live_remaining_pct if prev else None
            live_label = prev.live_window_label if prev else ""
            live_reset = prev.live_reset_at if prev else None
            probed_at = prev.last_probed_at if prev else None

            if b.id == "cli:agy" and self._cached_agy_usage is not None:
                live_pct = float(self._cached_agy_usage["remaining_pct"])
                live_label = str(self._cached_agy_usage["label"])
                live_reset = self._cached_agy_usage.get("reset_at")
                probed_at = now_iso
            elif b.id in self._live_header_telemetry:
                telem = self._live_header_telemetry[b.id]
                # Expire stale API rate-limit header snapshots after 15 minutes
                if (time.monotonic() - float(telem["ts"])) <= 900.0:
                    live_pct = float(telem["remaining_pct"])
                    live_label = str(telem["label"])
                    live_reset = telem.get("reset_at")
                    probed_at = now_iso

            pol = ControlPlaneQuotaPolicyRecord(
                brain_id=b.id,
                provider=b.provider,
                display_name=b.name,
                enabled=prev.enabled if prev is not None else True,
                daily_token_limit=(
                    prev.daily_token_limit if prev is not None else defaults.get("daily_token_limit")
                ),
                rolling_5h_token_limit=(
                    prev.rolling_5h_token_limit if prev is not None else defaults.get("rolling_5h_token_limit")
                ),
                daily_cost_limit_usd=(
                    prev.daily_cost_limit_usd if prev is not None else defaults.get("daily_cost_limit_usd")
                ),
                soft_reserve_pct=prev.soft_reserve_pct if prev is not None else cp_state.soft_reserve_pct,
                hard_reserve_pct=prev.hard_reserve_pct if prev is not None else cp_state.hard_reserve_pct,
                live_remaining_pct=live_pct,
                live_window_label=live_label,
                live_reset_at=live_reset,
                tokens_used_24h=tok24,
                tokens_used_5h=tok5,
                cost_used_24h_usd=round(cost24, 4),
                last_probed_at=probed_at or now_iso,
                updated_at=now_iso,
            )
            eff_pct, st, reason_lbl = _compute_policy_state(
                pol, in_cooldown=self._is_in_cooldown(pol.brain_id)
            )
            pol.effective_remaining_pct = eff_pct
            pol.state = st
            if not pol.live_window_label:
                pol.live_window_label = reason_lbl
            await self.db.upsert_control_plane_quota(pol)
            updated_records.append(pol)

        # Also refresh any custom/previously tracked policies not in detected list
        for bid, prev in existing_map.items():
            if bid in seen_ids:
                continue
            eff_pct, st, _ = _compute_policy_state(prev, in_cooldown=self._is_in_cooldown(bid))
            prev.effective_remaining_pct = eff_pct
            prev.state = st
            prev.updated_at = now_iso
            await self.db.upsert_control_plane_quota(prev)
            updated_records.append(prev)

        updated_records.sort(key=lambda p: (p.effective_remaining_pct, p.brain_id))
        return updated_records

    async def update_policy(
        self, brain_id: str, req: ControlPlaneQuotaPolicyUpdateRequest
    ) -> ControlPlaneQuotaPolicyRecord:
        now_iso = _utc_now()
        cp_state = await self.db.get_control_plane_state()
        cur = await self.db.get_control_plane_quota(brain_id)
        if cur is None:
            cur = ControlPlaneQuotaPolicyRecord(
                brain_id=brain_id,
                provider=brain_id.split(":", 1)[0] if ":" in brain_id else "custom",
                display_name=brain_id,
                soft_reserve_pct=cp_state.soft_reserve_pct,
                hard_reserve_pct=cp_state.hard_reserve_pct,
                updated_at=now_iso,
            )
        fields_set = req.model_fields_set
        if "enabled" in fields_set and req.enabled is not None:
            cur.enabled = req.enabled
        if "daily_token_limit" in fields_set:
            cur.daily_token_limit = req.daily_token_limit if (req.daily_token_limit or 0) > 0 else None
        if "rolling_5h_token_limit" in fields_set:
            cur.rolling_5h_token_limit = req.rolling_5h_token_limit if (req.rolling_5h_token_limit or 0) > 0 else None
        if "daily_cost_limit_usd" in fields_set:
            cur.daily_cost_limit_usd = req.daily_cost_limit_usd if (req.daily_cost_limit_usd or 0) > 0 else None
        if "soft_reserve_pct" in fields_set and req.soft_reserve_pct is not None:
            cur.soft_reserve_pct = float(req.soft_reserve_pct)
        if "hard_reserve_pct" in fields_set and req.hard_reserve_pct is not None:
            cur.hard_reserve_pct = float(req.hard_reserve_pct)
        # Ensure hard_reserve_pct <= soft_reserve_pct
        if cur.hard_reserve_pct > cur.soft_reserve_pct:
            cur.hard_reserve_pct = cur.soft_reserve_pct
        eff_pct, st, _ = _compute_policy_state(cur, in_cooldown=self._is_in_cooldown(cur.brain_id))
        cur.effective_remaining_pct = eff_pct
        cur.state = st
        cur.updated_at = now_iso
        return await self.db.upsert_control_plane_quota(cur)

    async def admit_brain_call(
        self,
        *,
        requested_brain_id: str,
        candidate_brain_ids: list[str] | None = None,
        priority: str = "background",
        allow_reroute: bool = True,
        record_action: bool = False,
        prefer_coding_cli: bool = False,
    ) -> ControlPlaneQuotaDecision:
        """Evaluate pre-flight quota admission for an LLM call.

        Policy:
        - `healthy` / `unlimited`: admit requested brain immediately.
        - `soft_reroute` (<= soft_reserve_pct, default 25%): prefer healthiest alternative
          above soft reserve (local or healthier cloud) when `allow_reroute=True`; otherwise
          admit with advisory warning.
        - `hard_reserved` / `cooldown` (<= hard_reserve_pct, default 15%):
          - For `background` & `control_plane` calls: block the exhausted brain and failover
            to a healthy alternative (or reject if none remain, preserving the last 15% for
            manual human use!).
          - For `interactive` calls: failover if `allow_reroute=True` and a healthy alternative
            exists; if user explicitly pinned the brain (`allow_reroute=False`), admit with
            a strong reserve warning so the human retains manual override control.
        """
        cp_state = await self.db.get_control_plane_state()
        policies = await self.db.list_control_plane_quotas()
        if not policies:
            policies = await self.refresh_quotas(probe_live_clis=False)
        by_id = {p.brain_id: p for p in policies}

        # Normalize requested brain id
        req_id = (requested_brain_id or "auto").strip()
        if req_id and not req_id.startswith(("cli:", "api:")) and req_id != "auto":
            if f"cli:{req_id}" in by_id:
                req_id = f"cli:{req_id}"
            elif f"api:{req_id}" in by_id:
                req_id = f"api:{req_id}"

        # Rank healthy alternatives (unlimited local models & highest remaining headroom first)
        pool_ids = list(candidate_brain_ids) if candidate_brain_ids else list(by_id.keys())

        def _alt_score(bid: str) -> tuple[int, float]:
            p = by_id.get(bid)
            if p is None:
                if prefer_coding_cli and bid.startswith("cli:"):
                    return (0, -100.0)
                return (1, -100.0)
            if prefer_coding_cli:
                # For heavy coding/edit steps, prefer another healthy coding CLI over a small
                # unlimited local model; spill over to local models only when no CLI is healthy.
                if bid.startswith("cli:") and p.state == "healthy":
                    return (0, -float(p.effective_remaining_pct))
                rank_map = {
                    "unlimited": 1,
                    "healthy": 2,
                    "soft_reroute": 3,
                    "cooldown": 4,
                    "hard_reserved": 5,
                }
                return (rank_map.get(p.state, 3), -float(p.effective_remaining_pct))
            rank_map = {"unlimited": 0, "healthy": 1, "soft_reroute": 2, "cooldown": 3, "hard_reserved": 4}
            return (rank_map.get(p.state, 2), -float(p.effective_remaining_pct))

        healthy_alts = [
            bid
            for bid in pool_ids
            if bid != req_id
            and (bid not in by_id or by_id[bid].state in ("healthy", "unlimited"))
        ]
        healthy_alts.sort(key=_alt_score)

        # Auto selection picks the healthiest available brain directly
        if req_id in ("", "auto"):
            ordered_all = sorted(pool_ids, key=_alt_score)
            best = ordered_all[0] if ordered_all else None
            if best is None:
                return ControlPlaneQuotaDecision(
                    allowed=False,
                    requested_brain_id=req_id,
                    selected_brain_id=None,
                    state="hard_reserved",
                    effective_remaining_pct=0.0,
                    reason="No configured LLM brains available.",
                )
            p_best = by_id.get(best)
            if (
                p_best is not None
                and p_best.state in ("hard_reserved", "cooldown")
                and priority != "interactive"
                and cp_state.enabled
            ):
                return ControlPlaneQuotaDecision(
                    allowed=False,
                    requested_brain_id=req_id,
                    selected_brain_id=None,
                    state=p_best.state,
                    effective_remaining_pct=p_best.effective_remaining_pct,
                    reason=(
                        f"All configured LLMs are at or below hard reserve floor "
                        f"({p_best.brain_id}: {p_best.effective_remaining_pct:.0f}% <= {p_best.hard_reserve_pct:.0f}%). "
                        "Background call deferred to protect manual quota headroom."
                    ),
                )
            return ControlPlaneQuotaDecision(
                allowed=True,
                requested_brain_id=req_id,
                selected_brain_id=best,
                state=p_best.state if p_best else "healthy",
                effective_remaining_pct=p_best.effective_remaining_pct if p_best else 100.0,
                reason=f"Selected healthiest brain '{best}'.",
                alternatives=healthy_alts[:4],
            )

        pol = by_id.get(req_id)
        if pol is None or not cp_state.enabled:
            return ControlPlaneQuotaDecision(
                allowed=True,
                requested_brain_id=req_id,
                selected_brain_id=req_id,
                state=pol.state if pol else "healthy",
                effective_remaining_pct=pol.effective_remaining_pct if pol else 100.0,
                reason="Admitted (Control Plane governor bypassed or brain untracked).",
                alternatives=healthy_alts[:4],
            )

        if pol.state in ("healthy", "unlimited"):
            return ControlPlaneQuotaDecision(
                allowed=True,
                requested_brain_id=req_id,
                selected_brain_id=req_id,
                state=pol.state,
                effective_remaining_pct=pol.effective_remaining_pct,
                reason=f"Brain '{req_id}' healthy ({pol.effective_remaining_pct:.0f}% remaining).",
                alternatives=healthy_alts[:4],
            )

        if pol.state == "soft_reroute":
            if allow_reroute and healthy_alts:
                alt = healthy_alts[0]
                msg = (
                    f"Soft-rerouted '{req_id}' ({pol.effective_remaining_pct:.0f}% <= {pol.soft_reserve_pct:.0f}% soft reserve) "
                    f"to healthier brain '{alt}'."
                )
                if record_action:
                    await self._log_governor_action("quota_reroute", "warning", f"Rerouted {req_id} -> {alt}", msg)
                return ControlPlaneQuotaDecision(
                    allowed=True,
                    requested_brain_id=req_id,
                    selected_brain_id=alt,
                    rerouted=True,
                    state="soft_reroute",
                    effective_remaining_pct=pol.effective_remaining_pct,
                    reason=msg,
                    alternatives=healthy_alts[:4],
                )
            return ControlPlaneQuotaDecision(
                allowed=True,
                requested_brain_id=req_id,
                selected_brain_id=req_id,
                state="soft_reroute",
                effective_remaining_pct=pol.effective_remaining_pct,
                reason=f"Brain '{req_id}' is in soft-reserve zone ({pol.effective_remaining_pct:.0f}% remaining); no healthier fallback available.",
                alternatives=healthy_alts[:4],
            )

        # Hard-reserved or cooldown state
        if allow_reroute and healthy_alts:
            alt = healthy_alts[0]
            msg = (
                f"Blocked '{req_id}' at hard reserve floor ({pol.effective_remaining_pct:.0f}% <= {pol.hard_reserve_pct:.0f}%) "
                f"and failed over to '{alt}'."
            )
            if record_action:
                await self._log_governor_action("quota_reroute", "high", f"Failover {req_id} -> {alt} (hard reserve)", msg)
            return ControlPlaneQuotaDecision(
                allowed=True,
                requested_brain_id=req_id,
                selected_brain_id=alt,
                rerouted=True,
                state=pol.state,
                effective_remaining_pct=pol.effective_remaining_pct,
                reason=msg,
                alternatives=healthy_alts[:4],
            )

        if priority == "interactive" and not allow_reroute:
            return ControlPlaneQuotaDecision(
                allowed=True,
                requested_brain_id=req_id,
                selected_brain_id=req_id,
                state=pol.state,
                effective_remaining_pct=pol.effective_remaining_pct,
                reason=(
                    f"WARNING: Brain '{req_id}' is inside hard reserve floor ({pol.effective_remaining_pct:.0f}% remaining), "
                    "admitted via explicit interactive override."
                ),
                alternatives=healthy_alts[:4],
            )

        block_msg = (
            f"Blocked {priority} call to '{req_id}': {pol.effective_remaining_pct:.0f}% remaining "
            f"(hard reserve floor is {pol.hard_reserve_pct:.0f}%), and no healthy alternative brain is available."
        )
        if record_action:
            await self._log_governor_action("quota_block", "high", f"Blocked {req_id} at hard reserve", block_msg)
        return ControlPlaneQuotaDecision(
            allowed=False,
            requested_brain_id=req_id,
            selected_brain_id=None,
            state=pol.state,
            effective_remaining_pct=pol.effective_remaining_pct,
            reason=block_msg,
            alternatives=healthy_alts[:4],
        )

    async def _log_governor_action(
        self, kind: str, severity: str, title: str, detail: str
    ) -> None:
        import uuid

        try:
            await self.db.insert_control_plane_action(
                ControlPlaneActionRecord(
                    id=f"cpa_{uuid.uuid4().hex[:10]}",
                    agent_id="agent_llm_governor",
                    goal_id="cpg_preserve_llm_quota",
                    action_kind=kind,  # type: ignore[arg-type]
                    severity=severity,  # type: ignore[arg-type]
                    title=title[:180],
                    detail=detail[:1200],
                    status="completed",
                    created_at=_utc_now(),
                )
            )
        except Exception:
            pass
