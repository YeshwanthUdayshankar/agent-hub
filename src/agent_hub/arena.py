"""Side-by-Side Multi-Agent A/B Arena: parallel isolated worktree evaluation & security/cost/diff scorecard."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_hub.analytics import estimate_cost_usd
from agent_hub.db import HubDatabase
from agent_hub.models import IsolationMode, RunRequest, SecurityProfile
from agent_hub.runner.orchestrator import RunOrchestrator
from agent_hub.runner.worktree import get_worktree_diff, is_git_repo
from agent_hub.scanner import utc_now_iso


def _duration_seconds(started_at: str | None, finished_at: str | None) -> float | None:
    if not started_at:
        return None
    try:
        t0 = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        if t0.tzinfo is None:
            t0 = t0.replace(tzinfo=UTC)
        if finished_at:
            t1 = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
            if t1.tzinfo is None:
                t1 = t1.replace(tzinfo=UTC)
        else:
            t1 = datetime.now(UTC)
        return round(max(0.0, (t1 - t0).total_seconds()), 2)
    except ValueError:
        return None


def _parse_diff_counts(diff_text: str) -> tuple[int, int, int]:
    """Return `(files_changed, insertions, deletions)` from unified diff text."""
    files = 0
    ins = 0
    dels = 0
    for line in diff_text.splitlines():
        if line.startswith("diff --git ") or line.startswith("+++ b/"):
            if line.startswith("diff --git "):
                files += 1
        elif line.startswith("+") and not line.startswith("+++"):
            ins += 1
        elif line.startswith("-") and not line.startswith("---"):
            dels += 1
    return files, ins, dels


def _compute_composite_score(
    *,
    status: str,
    alerts_total: int,
    blocked_total: int,
    canary_killed: bool,
    duration_s: float | None,
    cost_usd: float,
) -> int:
    """Compute a 0-100 Arena evaluation score balancing completion, security hygiene, speed & cost."""
    if canary_killed:
        return 0
    if status == "succeeded":
        score = 85
    elif status == "awaiting_input":
        score = 72
    elif status in ("queued", "running"):
        score = 50
    else:
        score = 20

    # Security posture penalties
    score -= min(40, alerts_total * 12)
    score -= min(20, blocked_total * 5)

    # Efficiency bonus/penalty
    if status in ("succeeded", "awaiting_input"):
        if duration_s is not None and duration_s <= 30:
            score += 8
        elif duration_s is not None and duration_s <= 90:
            score += 4
        if cost_usd <= 0.01:
            score += 7
        elif cost_usd <= 0.05:
            score += 3

    return max(0, min(100, int(score)))


async def launch_arena_match(
    *,
    db: HubDatabase,
    orchestrator: RunOrchestrator,
    title: str,
    target_repo_id: str | None,
    target_path: str | None,
    prompt: str,
    candidates: list[dict[str, Any]],
    security_profile: SecurityProfile = "safe_sandbox",
    isolation_mode: IsolationMode | None = None,
    sandbox_backend: str | None = None,
    allow_edits: bool = True,
) -> dict[str, Any]:
    """Start 2-4 candidate agents in parallel isolated worktrees and persist the Arena match."""
    if len(candidates) < 2 or len(candidates) > 4:
        raise ValueError("Arena matches require between 2 and 4 candidate agents.")

    resolved_path = target_path
    resolved_repo_id = target_repo_id
    if target_repo_id:
        repo = await db.get_repo(target_repo_id)
        if repo is None:
            raise FileNotFoundError(f"Target repository not found: {target_repo_id}")
        resolved_path = repo.path
    if not resolved_path:
        raise ValueError("Either target_repo_id or target_path must be specified.")

    path_obj = Path(resolved_path).expanduser().resolve()
    if not path_obj.exists():
        raise FileNotFoundError(f"Target path does not exist: {resolved_path}")

    eff_isolation: IsolationMode = isolation_mode or ("worktree" if is_git_repo(path_obj) else "direct")
    match_id = f"arena_{uuid.uuid4().hex[:8]}"
    all_assets_map = {a.id: a for a in await db.list_assets()}

    async def _start_one(idx: int, cand: dict[str, Any]) -> dict[str, Any]:
        adapter = cand.get("adapter") or "coding-cli"
        runner_cli = cand.get("runner_cli") or None
        brain_id = cand.get("brain_id") or None
        cli_command = cand.get("cli_command") or None
        cli_base_args = list(cand.get("cli_base_args") or [])
        ephemeral_asset_ids = [str(aid) for aid in (cand.get("ephemeral_asset_ids") or []) if str(aid).strip()]
        skill_labels = [
            all_assets_map[aid].name if aid in all_assets_map else aid
            for aid in ephemeral_asset_ids
        ]
        run_mode = cand.get("run_mode") or ("agent" if adapter == "cli-agent" else "direct")
        model = cand.get("model") or None
        base_label = (
            str(cand.get("label") or "").strip()
            or runner_cli
            or brain_id
            or (Path(cli_command).name if cli_command else f"Agent {idx + 1}")
        )
        label = (
            f"{base_label} (+ {', '.join(skill_labels[:2])})"
            if skill_labels and "+" not in base_label
            else base_label
        )

        # Auto-infer adapter when brain_id is provided cleanly (e.g. "cli:claude" vs "api:ollama")
        if brain_id and not cli_command:
            if brain_id.startswith("cli:"):
                adapter = "coding-cli"
                runner_cli = brain_id.split(":", 1)[1]
                run_mode = "direct"
            elif brain_id.startswith("api:"):
                adapter = "cli-agent"
                run_mode = "agent"

        run_req = RunRequest(
            adapter=adapter,
            run_mode=run_mode,
            runner_cli=runner_cli,
            brain_id=brain_id,
            model=model,
            cli_command=cli_command,
            cli_base_args=cli_base_args,
            ephemeral_asset_ids=ephemeral_asset_ids,
            target_repo_id=resolved_repo_id,
            target_path=str(path_obj) if not resolved_repo_id else None,
            prompt=prompt,
            allow_edits=allow_edits,
            isolation_mode=eff_isolation,
            exec_mode="stream",
            security_profile=security_profile,
            sandbox_backend=sandbox_backend or "auto",
            auto_approve=True,
            keep_session_open=False,
            cli_auth_passthrough=bool(
                cand.get("cli_auth_passthrough", adapter in ("coding-cli", "cli-agent"))
            ),
        )
        run_rec = await orchestrator.start_run(run_req)
        return {
            "label": label,
            "adapter": adapter,
            "runner_cli": runner_cli,
            "brain_id": brain_id,
            "model": model,
            "cli_command": cli_command,
            "cli_base_args": cli_base_args,
            "ephemeral_asset_ids": ephemeral_asset_ids,
            "skill_labels": skill_labels,
            "run_id": run_rec.id,
        }

    entries = await asyncio.gather(*[_start_one(i, c) for i, c in enumerate(candidates)])
    now = utc_now_iso()
    match = {
        "id": match_id,
        "title": title.strip() or f"Arena: {' vs '.join(e['label'] for e in entries[:2])}"[:80],
        "target_repo_id": resolved_repo_id,
        "target_path": str(path_obj),
        "prompt": prompt,
        "security_profile": security_profile,
        "isolation_mode": eff_isolation,
        "sandbox_backend": sandbox_backend or "auto",
        "entries": list(entries),
        "winner_run_id": None,
        "notes": "",
        "created_at": now,
        "updated_at": now,
    }
    await db.upsert_arena_match(match)
    return await build_arena_scorecard(db, orchestrator, match)


async def build_arena_scorecard(
    db: HubDatabase,
    orchestrator: RunOrchestrator,
    match: dict[str, Any],
) -> dict[str, Any]:
    """Enrich an Arena match with live run status, worktree diff stats, cost/tokens, and security posture."""
    enriched_entries: list[dict[str, Any]] = []
    all_finished = True

    for entry in match.get("entries", []):
        run_id = entry.get("run_id")
        run = await db.get_run(run_id) if run_id else None
        if run is None:
            enriched_entries.append({**entry, "status": "missing", "composite_score": 0})
            continue

        if run.status in ("queued", "running"):
            all_finished = False

        duration_s = _duration_seconds(run.started_at, run.finished_at)
        tokens = int(run.total_tokens or 0)
        brain_key = run.brain_id or run.runner_cli or entry.get("model") or run.adapter
        cost_usd, saved_usd = estimate_cost_usd(
            tokens, brain_or_model=brain_key, reported_cost_usd=run.total_cost_usd
        )

        # OS Audit + Security Posture
        audit_summary, audit_events = orchestrator.read_os_audit(run, include_system=False)
        kill_ev = next(
            (
                ev
                for ev in audit_events
                if ev.action == "kill_switch" or "canary" in (ev.alert_reason or "").lower()
            ),
            None,
        )
        canary_killed = kill_ev is not None

        # Data shared / withheld env
        withheld_env = 0
        try:
            ledger = await orchestrator.get_data_shared(run)
            if isinstance(ledger, dict):
                withheld_env = int((ledger.get("inbound") or {}).get("env_vars_withheld_count") or 0)
        except Exception:
            pass

        # Worktree Diff
        diff_text = ""
        files_changed = 0
        insertions = 0
        deletions = 0
        if run.worktree_path and Path(run.worktree_path).exists():
            try:
                wt_diff = await asyncio.to_thread(
                    get_worktree_diff, run.id, Path(run.worktree_path), run.worktree_branch
                )
                diff_text = (wt_diff.diff or "")[:24_000]
                files_changed = len(wt_diff.files)
                _, insertions, deletions = _parse_diff_counts(wt_diff.diff or "")
            except Exception:
                pass

        # Output tail preview + 1-line failure summary if run failed
        output_preview = ""
        failure_summary: str | None = kill_ev.alert_reason if kill_ev else None
        try:
            lp = Path(run.log_path)
            if lp.is_file():
                raw = lp.read_text(encoding="utf-8", errors="replace")
                output_preview = raw[-2000:].strip()
                if not failure_summary and run.status == "failed":
                    for ln in reversed(output_preview.splitlines()):
                        s = ln.strip()
                        if s.startswith("[error] ") or s.lower().startswith("error:"):
                            failure_summary = s[:200]
                            break
        except OSError:
            pass

        score = _compute_composite_score(
            status=run.status,
            alerts_total=audit_summary.alerts_total,
            blocked_total=audit_summary.blocked_total,
            canary_killed=canary_killed,
            duration_s=duration_s,
            cost_usd=cost_usd,
        )

        enriched_entries.append(
            {
                **entry,
                "status": run.status,
                "exit_code": run.exit_code,
                "error_message": failure_summary,
                "sandbox_backend": run.sandbox_backend,
                "worktree_branch": run.worktree_branch,
                "duration_seconds": duration_s,
                "total_tokens": tokens,
                "cost_usd": cost_usd,
                "local_savings_usd": saved_usd,
                "security_posture": {
                    "alerts_total": audit_summary.alerts_total,
                    "blocked_total": audit_summary.blocked_total,
                    "network_allowed": audit_summary.network_allowed,
                    "network_blocked": audit_summary.network_blocked,
                    "files_written": audit_summary.files_written,
                    "canary_killed": canary_killed,
                    "withheld_env_count": withheld_env,
                },
                "diff_stats": {
                    "files_changed": files_changed,
                    "insertions": insertions,
                    "deletions": deletions,
                    "diff_preview": diff_text,
                },
                "output_preview": output_preview,
                "composite_score": score,
            }
        )

    recommended_run_id: str | None = None
    if enriched_entries:
        best = max(enriched_entries, key=lambda e: (e.get("composite_score", 0), -(e.get("duration_seconds") or 99999)))
        if best.get("composite_score", 0) > 0:
            recommended_run_id = best.get("run_id")

    return {
        **match,
        "all_finished": all_finished,
        "recommended_run_id": recommended_run_id,
        "entries": enriched_entries,
    }
