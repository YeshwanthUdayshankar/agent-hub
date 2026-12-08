"""Scoped learning memory persistence, lexical scoring, Markdown mirrors, and human verdict hooks."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_hub.db import HubDatabase
from agent_hub.models import (
    LearningEpisodeRecord,
    LearningMemoryKind,
    LearningMemoryRecord,
    LearningScope,
    LearningTrustStatus,
)

from .poison_guard import check_text_safety

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how",
        "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "use",
        "with", "you", "your",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9_:/.-]+")


def tokenize(text: str) -> set[str]:
    """Extract lowercase informative tokens for deterministic lexical retrieval."""
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall((text or "").lower()):
        for part in re.split(r"[:/.-]", raw):
            if len(part) > 1 and part not in _STOPWORDS:
                tokens.add(part)
        if len(raw) > 1 and raw not in _STOPWORDS:
            tokens.add(raw)
    return tokens


def score_relevance(query: str, text: str, tags: list[str] | None = None) -> float:
    """Compute normalized lexical overlap in [0.0, 1.0]."""
    q_tokens = tokenize(query)
    if not q_tokens:
        return 0.0
    doc_tokens = tokenize(text)
    if tags:
        doc_tokens |= tokenize(" ".join(tags))
    if not doc_tokens:
        return 0.0
    return len(q_tokens & doc_tokens) / max(1, len(q_tokens))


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


def _safe_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", (raw or "global").strip())
    return cleaned.strip("_") or "default"


async def export_scope_playbook_md(
    db: HubDatabase, data_dir: Path, scope_type: str, scope_id: str
) -> Path:
    """Render an inspectable Markdown mirror of trusted memories for `(scope_type, scope_id)`."""
    memories = await db.list_learning_memories(
        scope_type=scope_type,
        scope_id=scope_id,
        trust_status="trusted",
        limit=200,
    )
    lines = [
        f"# Agent Hub Playbook — {scope_type}:{scope_id}",
        "",
        f"_Trusted entries: {len(memories)}_",
        "",
    ]
    if not memories:
        lines.append("_No trusted memories recorded yet for this scope._")
    else:
        for mem in memories:
            net = mem.helpful_count - mem.harmful_count
            tags_str = f" `[{', '.join(mem.tags)}]`" if mem.tags else ""
            lines.append(
                f"- **{mem.id}** [{mem.kind}] (score: {net:+d}, +{mem.helpful_count}/-{mem.harmful_count}){tags_str}: "
                f"**{mem.title}** — {mem.rule_text}"
            )
    out_path = data_dir / "playbooks" / f"{scope_type}_{_safe_slug(scope_id)}.md"
    _atomic_write_text(out_path, "\n".join(lines).rstrip() + "\n")
    return out_path


async def record_memory(
    db: HubDatabase,
    *,
    scope_type: LearningScope = "global",
    scope_id: str = "*",
    kind: LearningMemoryKind = "lesson",
    title: str,
    rule_text: str,
    anchor_id: str | None = None,
    tags: list[str] | None = None,
    source_run_id: str | None = None,
    requested_trust: LearningTrustStatus = "pending",
    source_run_trusted: bool = True,
    canary_killed: bool = False,
    mandate_violated: bool = False,
    data_dir: Path | None = None,
) -> tuple[LearningMemoryRecord, dict[str, Any]]:
    """Validate, deduplicate, and store a learning memory record."""
    allowed, findings, reason = check_text_safety(
        f"{title}\n{rule_text}",
        source_run_trusted=source_run_trusted,
        canary_killed=canary_killed,
        mandate_violated=mandate_violated,
    )
    effective_trust: LearningTrustStatus = requested_trust if allowed else "quarantined"

    dedup_key = "|".join(
        [
            scope_type.strip().lower(),
            (scope_id or "*").strip().lower(),
            kind.strip().lower(),
            rule_text.strip().lower(),
        ]
    )
    mem_id = f"lm_{hashlib.sha256(dedup_key.encode('utf-8')).hexdigest()[:12]}"
    now_iso = datetime.now(UTC).isoformat()

    rec = LearningMemoryRecord(
        id=mem_id,
        scope_type=scope_type,
        scope_id=scope_id or "*",
        kind=kind,
        title=title.strip()[:200],
        rule_text=rule_text.strip()[:4000],
        anchor_id=anchor_id.strip() if anchor_id else None,
        tags=[str(t).strip().lower() for t in (tags or []) if str(t).strip()],
        trust_status=effective_trust,
        source_run_ids=[source_run_id] if source_run_id else [],
        created_at=now_iso,
        updated_at=now_iso,
    )
    stored = await db.upsert_learning_memory(rec)

    if data_dir is not None and stored.trust_status == "trusted":
        await export_scope_playbook_md(db, data_dir, stored.scope_type, stored.scope_id)

    safety = {
        "allowed": allowed,
        "reason": reason,
        "findings": findings,
        "effective_trust": stored.trust_status,
    }
    return stored, safety


async def record_human_verdict(
    db: HubDatabase,
    *,
    run_id: str,
    verdict: str,
    feedback: str | None = None,
    repo_id: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Convert human UI actions (Worktree Apply/Discard, Arena Winner/Loser) into memory votes & lessons."""
    episode = await db.get_learning_episode_by_run(run_id)
    run_rec = await db.get_run(run_id)
    resolved_repo_id = repo_id or (episode.repo_id if episode else None) or (run_rec.repo_id if run_rec else None)

    if episode is None:
        task_sig = ""
        if run_rec is not None:
            task_sig = run_rec.asset_name or run_rec.prompt[:120] or run_rec.cli_command or run_rec.id
        episode = await db.insert_learning_episode(
            LearningEpisodeRecord(
                id=f"ep_{uuid.uuid4().hex[:12]}",
                run_id=run_id,
                repo_id=resolved_repo_id,
                task_signature=task_sig,
                injected_memory_ids=[],
                outcome_status=run_rec.status if run_rec else "succeeded",
                human_verdict=verdict,
                created_at=datetime.now(UTC).isoformat(),
            )
        )
    else:
        await db.update_learning_episode_verdict(
            run_id,
            human_verdict=verdict,
            reflection={"verdict_recorded_at": datetime.now(UTC).isoformat()},
        )

    vote_type: str | None = None
    if verdict in ("applied", "arena_winner"):
        vote_type = "helpful"
    elif verdict in ("discarded", "arena_loser"):
        vote_type = "harmful"

    voted_ids: list[str] = []
    if vote_type and episode.injected_memory_ids:
        for mem_id in episode.injected_memory_ids:
            updated = await db.vote_learning_memory(mem_id, vote_type)
            if updated is not None:
                voted_ids.append(mem_id)

    created_memory_id: str | None = None
    if feedback and feedback.strip():
        run_trusted = True
        canary_killed = False
        if run_rec is not None:
            canary_killed = bool(run_rec.exit_code == -9)
            run_trusted = run_rec.security_alerts_count == 0 and not canary_killed
        mem, _safety = await record_memory(
            db,
            scope_type="repo" if resolved_repo_id else "global",
            scope_id=resolved_repo_id or "*",
            kind="anti_pattern" if verdict in ("discarded", "arena_loser") else "lesson",
            title=f"Human feedback ({verdict})",
            rule_text=feedback.strip(),
            tags=[verdict, "human_feedback"],
            source_run_id=run_id,
            requested_trust="pending",
            source_run_trusted=run_trusted,
            canary_killed=canary_killed,
            data_dir=data_dir,
        )
        created_memory_id = mem.id

    return {
        "run_id": run_id,
        "verdict": verdict,
        "vote_type": vote_type,
        "voted_memory_ids": voted_ids,
        "created_memory_id": created_memory_id,
    }
