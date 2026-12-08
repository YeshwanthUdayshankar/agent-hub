"""GEPA-style Pareto Evolution Engine, Inbox Governance & Signed Rollback for Agent Hub."""

from __future__ import annotations

import difflib
import hashlib
import inspect
import json
import os
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_hub.audit_bundle import build_signed_audit_bundle, verify_signed_audit_bundle
from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.models import (
    EvalRunRecord,
    EvalSuiteRecord,
    EvolutionProposalRecord,
    EvolutionTargetKind,
)

from .evaluator import run_eval_suite
from .memory_engine import record_memory
from .poison_guard import check_text_safety


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _validate_target_path(cfg: HubConfig, target_path: str | Path) -> Path:
    resolved = Path(target_path).expanduser().resolve()
    allowed_roots: list[Path] = [cfg.data_dir.resolve(), cfg.config_dir.resolve()]
    for root in cfg.roots:
        allowed_roots.append(Path(root).expanduser().resolve())
    for base in allowed_roots:
        if resolved == base or base in resolved.parents:
            return resolved
    raise ValueError(
        f"Evolution target path {resolved} escapes configured workspace/data roots."
    )


def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when candidate *a* strictly Pareto-dominates *b* across Accuracy, Security, Cost & Latency."""
    va = (
        float(a.get("accuracy_score", 0.0)),
        1.0 if a.get("security_passed", True) else 0.0,
        -float(a.get("avg_cost_usd", 0.0)),
        -float(a.get("avg_duration_s", 0.0)),
    )
    vb = (
        float(b.get("accuracy_score", 0.0)),
        1.0 if b.get("security_passed", True) else 0.0,
        -float(b.get("avg_cost_usd", 0.0)),
        -float(b.get("avg_duration_s", 0.0)),
    )
    return all(x >= y for x, y in zip(va, vb, strict=True)) and any(
        x > y for x, y in zip(va, vb, strict=True)
    )


def compute_pareto_frontier(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Annotate each candidate dict with `pareto_optimal: bool` and `dominated_by: list[str]`."""
    out = [dict(c) for c in candidates]
    for i, cand in enumerate(out):
        dom_by: list[str] = []
        for j, other in enumerate(out):
            if i == j:
                continue
            if _dominates(other, cand):
                dom_by.append(str(other.get("id") or f"cand_{j}"))
        cand["dominated_by"] = dom_by
        cand["pareto_optimal"] = len(dom_by) == 0
    return out


async def evolve_asset(
    cfg: HubConfig,
    db: HubDatabase,
    *,
    suite: EvalSuiteRecord,
    target_kind: EvolutionTargetKind,
    target_path: str | Path,
    runner_factory: Callable[[str], Callable[[str], Any]],
    mutator: Callable[[str, EvalRunRecord], Any],
    rounds: int = 2,
    min_delta: float = 0.01,
) -> dict[str, Any]:
    """Iteratively propose candidate mutations, verify via Eval + Poison Guard, and queue passing proposals."""
    resolved_target = _validate_target_path(cfg, target_path)
    if not resolved_target.is_file():
        raise FileNotFoundError(f"Evolution target file not found: {resolved_target}")

    baseline_text = resolved_target.read_text(encoding="utf-8")
    base_sha = _sha256_text(baseline_text)

    baseline_eval = await run_eval_suite(
        db, suite, runner_factory(baseline_text), asset_sha256=base_sha
    )
    current_text = baseline_text
    best_eval = baseline_eval

    proposals: list[EvolutionProposalRecord] = []
    attempts: list[dict[str, Any]] = []
    pareto_pool: list[dict[str, Any]] = [
        {
            "id": "baseline",
            "eval_id": baseline_eval.id,
            "accuracy_score": baseline_eval.accuracy_score,
            "security_passed": baseline_eval.security_passed,
            "avg_cost_usd": baseline_eval.avg_cost_usd,
            "avg_duration_s": baseline_eval.avg_duration_s,
        }
    ]

    for round_num in range(1, max(0, rounds) + 1):
        if best_eval.accuracy_score >= 1.0 and best_eval.security_passed:
            break

        proposed = mutator(current_text, best_eval)
        if inspect.isawaitable(proposed):
            proposed = await proposed

        if isinstance(proposed, dict):
            cand_text = str(proposed.get("candidate_text") or "")
            summary = str(proposed.get("summary") or f"Evolution round {round_num}")
        elif isinstance(proposed, tuple) and len(proposed) >= 2:
            cand_text = str(proposed[0])
            summary = str(proposed[1])
        else:
            cand_text = str(proposed or "")
            summary = f"Evolution round {round_num}"

        if not cand_text.strip() or cand_text.strip() == current_text.strip():
            attempts.append(
                {
                    "round": round_num,
                    "accepted": False,
                    "reason": "no_op_mutation",
                    "summary": summary,
                }
            )
            continue

        allowed, findings, reason = check_text_safety(cand_text)
        if not allowed:
            attempts.append(
                {
                    "round": round_num,
                    "accepted": False,
                    "reason": f"poison_guard_blocked: {reason}",
                    "findings": findings,
                    "summary": summary,
                }
            )
            continue

        cand_sha = _sha256_text(cand_text)
        cand_eval = await run_eval_suite(
            db, suite, runner_factory(cand_text), asset_sha256=cand_sha
        )
        gain_vs_best = cand_eval.accuracy_score - best_eval.accuracy_score
        accepted = (
            cand_eval.security_passed
            and cand_eval.accuracy_score >= (baseline_eval.accuracy_score + min_delta)
            and gain_vs_best >= min_delta
        )

        if not accepted:
            reject_reason = (
                "security_check_failed"
                if not cand_eval.security_passed
                else f"no_gain_ge_{min_delta:.3f} ({best_eval.accuracy_score:.3f} -> {cand_eval.accuracy_score:.3f})"
            )
            attempts.append(
                {
                    "round": round_num,
                    "accepted": False,
                    "reason": reject_reason,
                    "candidate_eval_id": cand_eval.id,
                    "accuracy_score": cand_eval.accuracy_score,
                    "security_passed": cand_eval.security_passed,
                    "summary": summary,
                }
            )
            continue

        proposal_id = f"prop_{uuid.uuid4().hex[:12]}"
        snap_dir = cfg.data_dir / "evolution_snapshots"
        snap_path = snap_dir / f"{proposal_id}_base.txt"
        _atomic_write_text(snap_path, baseline_text)

        diff_text = "".join(
            difflib.unified_diff(
                baseline_text.splitlines(keepends=True),
                cand_text.splitlines(keepends=True),
                fromfile=f"a/{resolved_target.name}",
                tofile=f"b/{resolved_target.name}",
            )
        )

        metrics = {
            "baseline_accuracy": baseline_eval.accuracy_score,
            "candidate_accuracy": cand_eval.accuracy_score,
            "delta_accuracy": round(cand_eval.accuracy_score - baseline_eval.accuracy_score, 6),
            "security_passed": cand_eval.security_passed,
            "avg_cost_usd": cand_eval.avg_cost_usd,
            "avg_duration_s": cand_eval.avg_duration_s,
            "pareto_optimal": True,
        }
        proposal = EvolutionProposalRecord(
            id=proposal_id,
            suite_id=suite.id,
            target_kind=target_kind,
            target_path=str(resolved_target),
            base_sha256=base_sha,
            candidate_text=cand_text,
            diff_text=diff_text,
            summary=summary,
            baseline_eval_id=baseline_eval.id,
            candidate_eval_id=cand_eval.id,
            pareto_metrics=metrics,
            status="pending_review",
            snapshot_path=str(snap_path),
            created_at=datetime.now(UTC).isoformat(),
        )
        stored = await db.upsert_evolution_proposal(proposal)
        proposals.append(stored)
        pareto_pool.append(
            {
                "id": stored.id,
                "eval_id": cand_eval.id,
                "accuracy_score": cand_eval.accuracy_score,
                "security_passed": cand_eval.security_passed,
                "avg_cost_usd": cand_eval.avg_cost_usd,
                "avg_duration_s": cand_eval.avg_duration_s,
            }
        )
        attempts.append(
            {
                "round": round_num,
                "accepted": True,
                "proposal_id": stored.id,
                "candidate_eval_id": cand_eval.id,
                "accuracy_score": cand_eval.accuracy_score,
                "summary": summary,
            }
        )
        current_text = cand_text
        best_eval = cand_eval

    frontier = compute_pareto_frontier(pareto_pool)
    by_id = {c["id"]: c for c in frontier}
    refreshed_proposals: list[EvolutionProposalRecord] = []
    for prop in proposals:
        f_info = by_id.get(prop.id)
        if f_info is not None:
            prop.pareto_metrics["pareto_optimal"] = bool(f_info["pareto_optimal"])
            prop.pareto_metrics["dominated_by"] = list(f_info["dominated_by"])
            prop = await db.upsert_evolution_proposal(prop)
        refreshed_proposals.append(prop)

    return {
        "baseline_eval": baseline_eval.model_dump(),
        "proposals": [p.model_dump() for p in refreshed_proposals],
        "attempts": attempts,
        "pareto_frontier": frontier,
    }


async def approve_proposal(
    cfg: HubConfig,
    db: HubDatabase,
    proposal_id: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Apply an approved EvolutionProposal atomically and mint an Ed25519 Signed Audit Bundle."""
    proposal = await db.get_evolution_proposal(proposal_id)
    if proposal is None:
        raise FileNotFoundError(f"Evolution proposal not found: {proposal_id}")
    if proposal.status != "pending_review":
        raise ValueError(f"Proposal {proposal_id} is in status {proposal.status!r}, expected 'pending_review'.")

    resolved_target = _validate_target_path(cfg, proposal.target_path)
    is_new_file = proposal.base_sha256 == "NEW_FILE" and not resolved_target.is_file()
    if not is_new_file and not resolved_target.is_file():
        raise FileNotFoundError(f"Target file no longer exists: {resolved_target}")

    allowed, _findings, reason = check_text_safety(proposal.candidate_text)
    if not allowed:
        raise ValueError(f"Proposal failed Poison Guard verification: {reason}")

    if is_new_file:
        current_disk = "__NEW_FILE_CREATED__"
    else:
        current_disk = resolved_target.read_text(encoding="utf-8")
        current_sha = _sha256_text(current_disk)
        if current_sha != proposal.base_sha256 and not force:
            raise ValueError(
                f"Target file modified since proposal creation (expected {proposal.base_sha256[:12]}, got {current_sha[:12]})."
            )

    if not proposal.snapshot_path or not Path(proposal.snapshot_path).is_file():
        snap_path = cfg.data_dir / "evolution_snapshots" / f"{proposal.id}_pre_apply.txt"
        _atomic_write_text(snap_path, current_disk)
        proposal.snapshot_path = str(snap_path)
        await db.upsert_evolution_proposal(proposal)

    _atomic_write_text(resolved_target, proposal.candidate_text)
    applied_sha = _sha256_text(proposal.candidate_text)

    baseline_eval = await db.get_eval_run(proposal.baseline_eval_id)
    candidate_eval = await db.get_eval_run(proposal.candidate_eval_id)
    bundle = build_signed_audit_bundle(
        cfg,
        subject_kind="evolution_proposal",
        subject_id=proposal.id,
        sections={
            "proposal": {
                "id": proposal.id,
                "suite_id": proposal.suite_id,
                "target_kind": proposal.target_kind,
                "target_path": proposal.target_path,
                "base_sha256": proposal.base_sha256,
                "applied_sha256": applied_sha,
                "summary": proposal.summary,
                "pareto_metrics": proposal.pareto_metrics,
            },
            "diff": proposal.diff_text,
            "baseline_eval": baseline_eval.model_dump() if baseline_eval else {},
            "candidate_eval": candidate_eval.model_dump() if candidate_eval else {},
        },
    )
    verification = verify_signed_audit_bundle(bundle)
    audit_path = cfg.data_dir / "evolution_audits" / f"{proposal.id}.audit.json"
    _atomic_write_text(audit_path, json.dumps(bundle, indent=2) + "\n")

    updated = await db.update_evolution_proposal_status(
        proposal.id,
        status="approved",
        audit_bundle_path=str(audit_path),
        resolved_at=datetime.now(UTC).isoformat(),
    )
    assert updated is not None
    return {
        "proposal": updated.model_dump(),
        "audit_bundle_path": str(audit_path),
        "audit_verified": bool(verification.get("valid")),
        "applied_sha256": applied_sha,
    }


async def reject_proposal(
    cfg: HubConfig,
    db: HubDatabase,
    proposal_id: str,
    *,
    feedback: str = "",
) -> EvolutionProposalRecord:
    """Reject a pending evolution proposal and optionally record anti-pattern feedback."""
    proposal = await db.get_evolution_proposal(proposal_id)
    if proposal is None:
        raise FileNotFoundError(f"Evolution proposal not found: {proposal_id}")
    updated = await db.update_evolution_proposal_status(
        proposal.id,
        status="rejected",
        resolved_at=datetime.now(UTC).isoformat(),
    )
    assert updated is not None
    if feedback.strip():
        await record_memory(
            db,
            scope_type="skill" if proposal.target_kind == "skill" else "repo",
            scope_id=Path(proposal.target_path).parent.name or "*",
            kind="anti_pattern",
            title=f"Rejected evolution ({proposal.summary[:80]})",
            rule_text=feedback.strip(),
            anchor_id=f"file:{Path(proposal.target_path).name}",
            tags=["rejected_evolution", proposal.target_kind],
            requested_trust="pending",
            source_run_trusted=True,
            data_dir=cfg.data_dir,
        )
    return updated


async def rollback_proposal(
    cfg: HubConfig,
    db: HubDatabase,
    proposal_id: str,
) -> dict[str, Any]:
    """Restore an approved evolution proposal's snapshot atomically."""
    proposal = await db.get_evolution_proposal(proposal_id)
    if proposal is None:
        raise FileNotFoundError(f"Evolution proposal not found: {proposal_id}")
    if proposal.status != "approved":
        raise ValueError(
            f"Proposal {proposal_id} is in status {proposal.status!r}, can only roll back 'approved' proposals."
        )
    resolved_target = _validate_target_path(cfg, proposal.target_path)
    snap_path = Path(proposal.snapshot_path)
    if not snap_path.is_file():
        raise FileNotFoundError(f"Snapshot file missing: {snap_path}")

    original_text = snap_path.read_text(encoding="utf-8")
    if original_text == "__NEW_FILE_CREATED__":
        if resolved_target.is_file():
            resolved_target.unlink()
        restored_sha = "DELETED"
    else:
        _atomic_write_text(resolved_target, original_text)
        restored_sha = _sha256_text(original_text)

    updated = await db.update_evolution_proposal_status(
        proposal.id,
        status="rolled_back",
        resolved_at=datetime.now(UTC).isoformat(),
    )
    assert updated is not None
    return {
        "proposal": updated.model_dump(),
        "restored_sha256": restored_sha,
    }
