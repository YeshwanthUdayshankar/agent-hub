"""USD cost attribution, token usage, and local-model savings analytics."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from agent_hub.models import GoalCampaignRecord, RepoInfo, RunRecord

# Blended USD per 1M tokens (assuming typical ~75% input / 25% output mix when only total_tokens is known).
# Local endpoints (ollama / vllm / lmstudio / localhost) cost $0.00 and generate estimated cloud savings!
BLENDED_RATES_USD_PER_1M: list[tuple[str, float]] = [
    ("ollama", 0.0),
    ("local", 0.0),
    ("vllm", 0.0),
    ("lmstudio", 0.0),
    ("qwen", 0.0),
    ("llama", 0.0),
    ("deepseek-r1", 0.0),
    ("claude-opus", 30.0),
    ("claude-sonnet", 6.0),
    ("claude-haiku", 1.6),
    ("claude", 6.0),
    ("gpt-5", 5.0),
    ("gpt-4.1-mini", 0.7),
    ("gpt-4.1", 3.5),
    ("gpt-4o-mini", 0.3),
    ("gpt-4o", 4.4),
    ("o3", 12.0),
    ("o4-mini", 2.0),
    ("openai", 4.0),
    ("gemini-2.5-pro", 3.5),
    ("gemini-2.5-flash", 0.45),
    ("gemini-2.0-flash", 0.25),
    ("gemini", 1.5),
    ("agy", 2.0),
    ("codex", 4.0),
    ("openrouter", 3.0),
]

# Baseline cloud frontier rate ($/1M blended tokens) used to quantify savings from local/Ollama runs.
CLOUD_BASELINE_USD_PER_1M = 3.50


def is_local_brain(brain_or_model: str | None) -> bool:
    s = (brain_or_model or "").lower()
    if not s:
        return False
    return any(tok in s for tok in ("ollama", "local", "vllm", "lmstudio", "127.0.0.1", "localhost"))


def estimate_cost_usd(
    tokens: int,
    *,
    brain_or_model: str | None = None,
    reported_cost_usd: float | None = None,
) -> tuple[float, float]:
    """Return `(actual_or_est_usd, local_savings_usd)` for a run or campaign."""
    if reported_cost_usd is not None and reported_cost_usd >= 0:
        return round(float(reported_cost_usd), 6), 0.0
    if tokens <= 0:
        return 0.0, 0.0

    key = (brain_or_model or "").lower()
    if is_local_brain(key):
        saved = (tokens / 1_000_000.0) * CLOUD_BASELINE_USD_PER_1M
        return 0.0, round(saved, 6)

    rate = CLOUD_BASELINE_USD_PER_1M
    for pattern, r in BLENDED_RATES_USD_PER_1M:
        if pattern in key:
            rate = r
            break
    if rate == 0.0:
        saved = (tokens / 1_000_000.0) * CLOUD_BASELINE_USD_PER_1M
        return 0.0, round(saved, 6)
    return round((tokens / 1_000_000.0) * rate, 6), 0.0


class CostBreakdownItem(BaseModel):
    label: str
    tokens: int = 0
    cost_usd: float = 0.0
    saved_usd: float = 0.0
    count: int = 0


class GoalCostItem(BaseModel):
    id: str
    title: str
    status: str
    tokens: int = 0
    cost_usd: float = 0.0
    saved_usd: float = 0.0
    created_at: str


class CostAnalyticsResponse(BaseModel):
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    month_tokens: int = 0
    month_cost_usd: float = 0.0
    local_tokens: int = 0
    estimated_saved_usd: float = 0.0
    monthly_usd_budget: float | None = None
    budget_used_pct: float | None = None
    runs_counted: int = 0
    goals_counted: int = 0
    by_repo: list[CostBreakdownItem] = Field(default_factory=list)
    by_brain: list[CostBreakdownItem] = Field(default_factory=list)
    top_goals: list[GoalCostItem] = Field(default_factory=list)


def _is_current_month(iso_ts: str | None, now: datetime) -> bool:
    if not iso_ts:
        return False
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.year == now.year and dt.month == now.month
    except ValueError:
        return False


def compute_cost_analytics(
    *,
    runs: list[RunRecord],
    goals: list[GoalCampaignRecord],
    repos: list[RepoInfo],
    monthly_usd_budget: float | None = None,
    now: datetime | None = None,
) -> CostAnalyticsResponse:
    ref_now = now or datetime.now(UTC)
    repo_name_by_id = {r.id: r.name for r in repos}

    total_tokens = 0
    total_cost = 0.0
    month_tokens = 0
    month_cost = 0.0
    local_tokens = 0
    saved_usd = 0.0

    by_repo: dict[str, CostBreakdownItem] = {}
    by_brain: dict[str, CostBreakdownItem] = {}
    top_goals: list[GoalCostItem] = []

    def _add_bucket(
        store: dict[str, CostBreakdownItem],
        label: str,
        tok: int,
        cost: float,
        saved: float,
    ) -> None:
        item = store.get(label)
        if item is None:
            item = CostBreakdownItem(label=label)
            store[label] = item
        item.tokens += tok
        item.cost_usd = round(item.cost_usd + cost, 6)
        item.saved_usd = round(item.saved_usd + saved, 6)
        item.count += 1

    for r in runs:
        tok = int(r.total_tokens or 0)
        brain_label = r.brain_id or r.runner_cli or r.adapter
        cost, saved = estimate_cost_usd(
            tok, brain_or_model=brain_label, reported_cost_usd=r.total_cost_usd
        )
        total_tokens += tok
        total_cost += cost
        saved_usd += saved
        if saved > 0:
            local_tokens += tok
        if _is_current_month(r.started_at, ref_now):
            month_tokens += tok
            month_cost += cost

        repo_label = (
            repo_name_by_id.get(r.target_repo_id)
            if r.target_repo_id
            else Path(r.target_path).name or "Workspace"
        ) or "Workspace"
        _add_bucket(by_repo, repo_label, tok, cost, saved)
        _add_bucket(by_brain, brain_label, tok, cost, saved)

    for g in goals:
        tok = int(g.total_tokens or 0)
        brain_hint = (
            g.model_override
            or (g.brain_pool[0] if g.brain_pool else None)
            or "api:ollama"
        )
        cost, saved = estimate_cost_usd(tok, brain_or_model=brain_hint)
        total_tokens += tok
        total_cost += cost
        saved_usd += saved
        if saved > 0:
            local_tokens += tok
        if _is_current_month(g.created_at, ref_now):
            month_tokens += tok
            month_cost += cost

        _add_bucket(by_brain, f"goal:{brain_hint}", tok, cost, saved)
        top_goals.append(
            GoalCostItem(
                id=g.id,
                title=g.title,
                status=g.status,
                tokens=tok,
                cost_usd=round(cost, 4),
                saved_usd=round(saved, 4),
                created_at=g.created_at,
            )
        )

    top_goals.sort(key=lambda item: (item.cost_usd, item.tokens), reverse=True)
    by_repo_sorted = sorted(by_repo.values(), key=lambda x: (x.cost_usd, x.tokens, x.count), reverse=True)
    by_brain_sorted = sorted(by_brain.values(), key=lambda x: (x.cost_usd, x.tokens, x.count), reverse=True)

    pct: float | None = None
    if monthly_usd_budget and monthly_usd_budget > 0:
        pct = round(min(999.0, (month_cost / monthly_usd_budget) * 100.0), 1)

    return CostAnalyticsResponse(
        total_tokens=total_tokens,
        total_cost_usd=round(total_cost, 4),
        month_tokens=month_tokens,
        month_cost_usd=round(month_cost, 4),
        local_tokens=local_tokens,
        estimated_saved_usd=round(saved_usd, 4),
        monthly_usd_budget=monthly_usd_budget,
        budget_used_pct=pct,
        runs_counted=len(runs),
        goals_counted=len(goals),
        by_repo=by_repo_sorted[:12],
        by_brain=by_brain_sorted[:12],
        top_goals=top_goals[:10],
    )


def render_costs_csv(
    *,
    runs: list[RunRecord],
    goals: list[GoalCampaignRecord],
    repos: list[RepoInfo],
) -> str:
    repo_name_by_id = {r.id: r.name for r in repos}
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["kind", "id", "title_or_asset", "repo", "brain_or_adapter", "status", "tokens", "cost_usd", "saved_usd", "timestamp"]
    )
    for r in runs:
        tok = int(r.total_tokens or 0)
        brain = r.brain_id or r.runner_cli or r.adapter
        cost, saved = estimate_cost_usd(tok, brain_or_model=brain, reported_cost_usd=r.total_cost_usd)
        repo_name = (
            repo_name_by_id.get(r.target_repo_id)
            if r.target_repo_id
            else Path(r.target_path).name
        ) or "Workspace"
        writer.writerow(["run", r.id, r.asset_name, repo_name, brain, r.status, tok, f"{cost:.6f}", f"{saved:.6f}", r.started_at])
    for g in goals:
        tok = int(g.total_tokens or 0)
        brain = g.model_override or (g.brain_pool[0] if g.brain_pool else "api:ollama")
        cost, saved = estimate_cost_usd(tok, brain_or_model=brain)
        writer.writerow(["goal", g.id, g.title, "multi-repo", brain, g.status, tok, f"{cost:.6f}", f"{saved:.6f}", g.created_at])
    return buf.getvalue()
