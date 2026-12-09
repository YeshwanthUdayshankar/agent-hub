"""Level 3 Super-Agent Runtime: Always-On Zero-Tool Event Router & Pass-Through PR Thread Subscriptions.

Implements the DeepSeek Super-Agent Router-Worker pattern fused with Agent Hub's
Kernel-Enforced Immutable Mandates:
  1. Persistent Zero-Tool Event Router watches local Git commits, SARIF regressions,
     and inbound PR/CI events, silently dropping noise (`filtered_noise`) and issuing
     SHA-256 hashed Mandate Tickets ONLY for actionable triggers.
  2. Pass-Through PR / Issue Thread Subscriptions bind opened PRs or worktree branches
     directly back to their owning Run or Goal Worker so follow-up review comments and
     CI failures stream straight to the Worker without waking the Router.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent_hub.config import HubConfig
from agent_hub.mandate import compile_mandate

_SEV_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class RouterRule(BaseModel):
    id: str = Field(default_factory=lambda: f"rule_{uuid.uuid4().hex[:8]}")
    name: str
    event_kind: Literal["git_commit", "sarif_regression", "pr_comment", "ci_failure", "graph_finding", "failure_spike", "skill_drift", "any"] = "any"
    repo_name: str | None = None
    branch_pattern: str = "*"
    ignore_patterns: list[str] = Field(default_factory=list)
    min_severity: Literal["critical", "high", "medium", "low"] = "high"
    action_mode: Literal["create_ticket", "silent_log"] = "create_ticket"
    prompt_template: str = (
        "Investigate {{event_kind}} in {{repo}} ({{branch}}): {{title}}\n\nDetails:\n{{body}}"
    )
    mandate_allow_edits: bool = False
    mandate_allowed_write_globs: list[str] = Field(default_factory=list)
    mandate_denied_write_globs: list[str] = Field(
        default_factory=lambda: [".github/**", "**/.env*"]
    )
    security_profile: Literal["safe_sandbox", "airgapped", "monitored"] = "safe_sandbox"
    max_duration_seconds: int = Field(default=300, ge=30, le=3600)
    enabled: bool = True
    created_at: str = Field(default_factory=_utc_now)


class RouterRuleCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    event_kind: Literal["git_commit", "sarif_regression", "pr_comment", "ci_failure", "graph_finding", "failure_spike", "skill_drift", "any"] = "any"
    repo_name: str | None = None
    branch_pattern: str = "*"
    ignore_patterns: list[str] = Field(default_factory=list)
    min_severity: Literal["critical", "high", "medium", "low"] = "high"
    action_mode: Literal["create_ticket", "silent_log"] = "create_ticket"
    prompt_template: str | None = None
    mandate_allow_edits: bool = False
    mandate_allowed_write_globs: list[str] = Field(default_factory=list)
    mandate_denied_write_globs: list[str] = Field(
        default_factory=lambda: [".github/**", "**/.env*"]
    )
    security_profile: Literal["safe_sandbox", "airgapped", "monitored"] = "safe_sandbox"
    max_duration_seconds: int = Field(default=300, ge=30, le=3600)
    enabled: bool = True


class RouterEventIngestRequest(BaseModel):
    kind: Literal["git_commit", "sarif_regression", "pr_comment", "ci_failure", "graph_finding", "failure_spike", "skill_drift"]
    repo_name: str = Field(min_length=1, max_length=160)
    branch: str = ""
    thread_ref: str = ""
    author: str = ""
    title: str = Field(min_length=1, max_length=240)
    body: str = ""
    severity: Literal["critical", "high", "medium", "low", "info"] = "medium"
    goal_id: str | None = None
    finding_id: str | None = None


class RouterEventRecord(BaseModel):
    id: str = Field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:10]}")
    kind: Literal["git_commit", "sarif_regression", "pr_comment", "ci_failure", "graph_finding", "failure_spike", "skill_drift"]
    repo_name: str
    branch: str = ""
    thread_ref: str = ""
    author: str = ""
    title: str
    body: str = ""
    severity: str = "medium"
    goal_id: str | None = None
    finding_id: str | None = None
    disposition: Literal["filtered_noise", "ticket_issued", "pass_through_routed", "unmatched"]
    disposition_detail: str = ""
    ticket_id: str | None = None
    coalesced_into_ticket_id: str | None = None
    subscription_id: str | None = None
    created_at: str = Field(default_factory=_utc_now)


class MandateTicketRecord(BaseModel):
    id: str = Field(default_factory=lambda: f"tkt_{uuid.uuid4().hex[:10]}")
    rule_id: str
    rule_name: str
    event_id: str
    event_kind: str
    repo_name: str
    dedupe_key: str = ""
    goal_id: str | None = None
    finding_ids: list[str] = Field(default_factory=list)
    occurrence_count: int = 1
    event_ids: list[str] = Field(default_factory=list)
    recent_occurrences: list[dict[str, Any]] = Field(default_factory=list)
    title: str
    summary: str
    prompt: str
    mandate: dict[str, Any]
    status: Literal["pending_approval", "dispatched", "dismissed"] = "pending_approval"
    dispatched_goal_id: str | None = None
    dispatched_run_id: str | None = None
    created_at: str = Field(default_factory=_utc_now)
    updated_at: str = Field(default_factory=_utc_now)


class ThreadSubscriptionCreateRequest(BaseModel):
    repo_name: str = Field(min_length=1, max_length=160)
    thread_ref: str = Field(min_length=1, max_length=300)
    branch: str = ""
    pr_url: str | None = None
    owner_kind: Literal["run", "goal"]
    owner_id: str = Field(min_length=2, max_length=100)
    mandate_hash: str | None = None


class ThreadSubscriptionRecord(BaseModel):
    id: str = Field(default_factory=lambda: f"sub_{uuid.uuid4().hex[:10]}")
    repo_name: str
    thread_ref: str
    branch: str = ""
    pr_url: str | None = None
    owner_kind: Literal["run", "goal"]
    owner_id: str
    mandate_hash: str | None = None
    active: bool = True
    messages_routed: int = 0
    last_event_at: str | None = None
    last_delivery_status: str = ""
    recent_deliveries: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str = Field(default_factory=_utc_now)


def _router_dir(cfg: HubConfig) -> Path:
    d = cfg.data_dir / "router"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _default_rules() -> list[RouterRule]:
    return [
        RouterRule(
            id="rule_default_sarif",
            name="SARIF High/Critical Regression Guard",
            event_kind="sarif_regression",
            repo_name=None,
            branch_pattern="*",
            ignore_patterns=["[suppressed]", "test-fixture"],
            min_severity="high",
            action_mode="create_ticket",
            prompt_template=(
                "Triage and prepare a minimal fix for new SARIF security regression in {{repo}}: "
                "{{title}}\n\nDetails:\n{{body}}"
            ),
            mandate_allow_edits=True,
            mandate_allowed_write_globs=["src/**", "app/**", "lib/**", "tests/**"],
            mandate_denied_write_globs=[".github/**", "**/.env*"],
            security_profile="safe_sandbox",
            max_duration_seconds=300,
            enabled=True,
        ),
        RouterRule(
            id="rule_default_git_audit",
            name="Main Branch Commit Security Audit",
            event_kind="git_commit",
            repo_name=None,
            branch_pattern="main",
            ignore_patterns=["[skip ci]", "chore:", "docs:", "merge pull request"],
            min_severity="low",
            action_mode="create_ticket",
            prompt_template=(
                "Perform a strictly read-only security and regression audit of commit '{{title}}' "
                "on {{repo}} ({{branch}}).\n\n{{body}}"
            ),
            mandate_allow_edits=False,
            mandate_allowed_write_globs=[],
            mandate_denied_write_globs=[".github/**", "**/.env*"],
            security_profile="safe_sandbox",
            max_duration_seconds=180,
            enabled=True,
        ),
    ]


class EventRouterService:
    """Zero-tool persistent Event Router, Mandate Ticket store, and Pass-Through PR Subscriptions."""

    def __init__(self, cfg: HubConfig) -> None:
        self.cfg = cfg
        self._lock = asyncio.Lock()
        self._ensure_seeded()

    def _rules_file(self) -> Path:
        return _router_dir(self.cfg) / "router_rules.json"

    def _events_file(self) -> Path:
        return _router_dir(self.cfg) / "router_events.json"

    def _tickets_file(self) -> Path:
        return _router_dir(self.cfg) / "router_tickets.json"

    def _subs_file(self) -> Path:
        return _router_dir(self.cfg) / "thread_subscriptions.json"

    def _cursors_file(self) -> Path:
        return _router_dir(self.cfg) / "router_cursors.json"

    def _ensure_seeded(self) -> None:
        rf = self._rules_file()
        if not rf.is_file():
            self._save_rules(_default_rules())

    def list_rules(self) -> list[RouterRule]:
        rf = self._rules_file()
        if not rf.is_file():
            return []
        try:
            raw = json.loads(rf.read_text(encoding="utf-8"))
            return [RouterRule.model_validate(x) for x in raw]
        except Exception:
            return []

    def _save_rules(self, rules: list[RouterRule]) -> None:
        self._rules_file().write_text(
            json.dumps([r.model_dump() for r in rules], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def create_rule(self, req: RouterRuleCreateRequest) -> RouterRule:
        rules = self.list_rules()
        rule = RouterRule(
            name=req.name.strip(),
            event_kind=req.event_kind,
            repo_name=(req.repo_name or "").strip() or None,
            branch_pattern=(req.branch_pattern or "*").strip() or "*",
            ignore_patterns=[p.strip() for p in req.ignore_patterns if p.strip()],
            min_severity=req.min_severity,
            action_mode=req.action_mode,
            prompt_template=(
                req.prompt_template.strip()
                if req.prompt_template and req.prompt_template.strip()
                else RouterRule.model_fields["prompt_template"].default
            ),
            mandate_allow_edits=req.mandate_allow_edits,
            mandate_allowed_write_globs=[g.strip() for g in req.mandate_allowed_write_globs if g.strip()],
            mandate_denied_write_globs=[g.strip() for g in req.mandate_denied_write_globs if g.strip()],
            security_profile=req.security_profile,
            max_duration_seconds=req.max_duration_seconds,
            enabled=req.enabled,
        )
        rules.insert(0, rule)
        self._save_rules(rules)
        return rule

    def toggle_rule(self, rule_id: str, enabled: bool) -> RouterRule | None:
        rules = self.list_rules()
        for r in rules:
            if r.id == rule_id:
                r.enabled = enabled
                self._save_rules(rules)
                return r
        return None

    def delete_rule(self, rule_id: str) -> bool:
        rules = self.list_rules()
        filtered = [r for r in rules if r.id != rule_id]
        if len(filtered) == len(rules):
            return False
        self._save_rules(filtered)
        return True

    def list_events(self, limit: int = 80) -> list[RouterEventRecord]:
        ef = self._events_file()
        if not ef.is_file():
            return []
        try:
            raw = json.loads(ef.read_text(encoding="utf-8"))
            return [RouterEventRecord.model_validate(x) for x in raw[:limit]]
        except Exception:
            return []

    def _record_event(self, ev: RouterEventRecord) -> None:
        events = self.list_events(limit=250)
        events.insert(0, ev)
        self._events_file().write_text(
            json.dumps([e.model_dump() for e in events[:250]], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def list_tickets(self, *, status: str | None = None) -> list[MandateTicketRecord]:
        tf = self._tickets_file()
        if not tf.is_file():
            return []
        try:
            raw = json.loads(tf.read_text(encoding="utf-8"))
            tickets = [MandateTicketRecord.model_validate(x) for x in raw]
        except Exception:
            return []
        if status:
            tickets = [t for t in tickets if t.status == status]
        tickets.sort(key=lambda t: t.created_at, reverse=True)
        return tickets

    def _save_tickets(self, tickets: list[MandateTicketRecord]) -> None:
        self._tickets_file().write_text(
            json.dumps([t.model_dump() for t in tickets[:200]], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def get_ticket(self, ticket_id: str) -> MandateTicketRecord | None:
        return next((t for t in self.list_tickets() if t.id == ticket_id), None)

    def dismiss_ticket(self, ticket_id: str) -> MandateTicketRecord | None:
        tickets = self.list_tickets()
        for t in tickets:
            if t.id == ticket_id:
                t.status = "dismissed"
                t.updated_at = _utc_now()
                self._save_tickets(tickets)
                return t
        return None

    def list_subscriptions(self, *, active_only: bool = False) -> list[ThreadSubscriptionRecord]:
        sf = self._subs_file()
        if not sf.is_file():
            return []
        try:
            raw = json.loads(sf.read_text(encoding="utf-8"))
            subs = [ThreadSubscriptionRecord.model_validate(x) for x in raw]
        except Exception:
            return []
        if active_only:
            subs = [s for s in subs if s.active]
        subs.sort(key=lambda s: s.created_at, reverse=True)
        return subs

    def _save_subscriptions(self, subs: list[ThreadSubscriptionRecord]) -> None:
        self._subs_file().write_text(
            json.dumps([s.model_dump() for s in subs[:200]], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def register_subscription(self, req: ThreadSubscriptionCreateRequest) -> ThreadSubscriptionRecord:
        subs = self.list_subscriptions()
        ref_clean = req.thread_ref.strip()
        # Deduplicate active subscription for same thread_ref + owner_id
        for existing in subs:
            if (
                existing.active
                and existing.thread_ref == ref_clean
                and existing.owner_kind == req.owner_kind
                and existing.owner_id == req.owner_id
            ):
                if req.pr_url:
                    existing.pr_url = req.pr_url
                if req.branch:
                    existing.branch = req.branch
                self._save_subscriptions(subs)
                return existing

        sub = ThreadSubscriptionRecord(
            repo_name=req.repo_name.strip(),
            thread_ref=ref_clean,
            branch=req.branch.strip(),
            pr_url=(req.pr_url or "").strip() or None,
            owner_kind=req.owner_kind,
            owner_id=req.owner_id.strip(),
            mandate_hash=req.mandate_hash,
        )
        subs.insert(0, sub)
        self._save_subscriptions(subs)
        return sub

    def delete_subscription(self, sub_id: str) -> bool:
        subs = self.list_subscriptions()
        filtered = [s for s in subs if s.id != sub_id]
        if len(filtered) == len(subs):
            return False
        self._save_subscriptions(filtered)
        return True

    def _match_subscription(self, req: RouterEventIngestRequest) -> ThreadSubscriptionRecord | None:
        subs = self.list_subscriptions(active_only=True)
        ref = req.thread_ref.strip()
        br = req.branch.strip()
        repo = req.repo_name.strip()
        for s in subs:
            if ref and (s.thread_ref == ref or (s.pr_url and s.pr_url == ref)):
                return s
            if br and s.branch and s.branch == br and s.repo_name == repo:
                return s
        return None

    async def deliver_to_subscription(
        self,
        sub_id: str,
        *,
        event_kind: str,
        author: str,
        title: str,
        body: str,
        orchestrator: Any = None,
        goal_orchestrator: Any = None,
        broadcast_event: Any = None,
    ) -> dict[str, Any]:
        """Pass-through delivery directly to the owning Run or Goal Worker (bypassing the Router)."""
        subs = self.list_subscriptions()
        sub = next((s for s in subs if s.id == sub_id), None)
        if sub is None:
            raise FileNotFoundError(f"Subscription not found: {sub_id}")

        formatted = (
            f"[Pass-Through {event_kind.upper()} on {sub.thread_ref}] "
            f"From {author or 'reviewer'}: {title}\n\n{body}".strip()
        )
        delivery_mode = "logged"
        delivery_detail = "Recorded on thread subscription."

        if sub.owner_kind == "run" and orchestrator is not None:
            try:
                run_rec = await orchestrator.db.get_run(sub.owner_id)
                if run_rec is not None and run_rec.status == "awaiting_input":
                    await orchestrator.send_input(sub.owner_id, formatted)
                    delivery_mode = "run_resumed"
                    delivery_detail = f"Streamed directly into live Run {sub.owner_id} (awaiting_input -> running)."
                elif run_rec is not None:
                    delivery_mode = "run_queued_note"
                    delivery_detail = (
                        f"Owning Run {sub.owner_id} is currently '{run_rec.status}'; "
                        "pass-through message attached to thread history for resume."
                    )
            except Exception as exc:
                delivery_mode = "delivery_error"
                delivery_detail = f"Failed to stream to Run {sub.owner_id}: {str(exc)[:180]}"

        elif sub.owner_kind == "goal" and goal_orchestrator is not None:
            try:
                camp = await goal_orchestrator.db.get_goal(sub.owner_id)
                if camp is not None and camp.status in ("succeeded", "completed", "partial", "failed", "paused"):
                    updated = await goal_orchestrator.continue_campaign(
                        sub.owner_id,
                        follow_up_prompt=formatted,
                        mode="continue",
                    )
                    delivery_mode = "goal_continued"
                    delivery_detail = (
                        f"Directly continued Goal {updated.id} into Phase {updated.phase} "
                        "preserving worktree & verified facts."
                    )
                elif camp is not None:
                    delivery_mode = "goal_queued_note"
                    delivery_detail = (
                        f"Owning Goal {sub.owner_id} is currently '{camp.status}'; "
                        "pass-through message recorded on thread subscription."
                    )
            except Exception as exc:
                delivery_mode = "delivery_error"
                delivery_detail = f"Failed to continue Goal {sub.owner_id}: {str(exc)[:180]}"

        now = _utc_now()
        sub.messages_routed += 1
        sub.last_event_at = now
        sub.last_delivery_status = f"{delivery_mode}: {delivery_detail}"
        sub.recent_deliveries.insert(
            0,
            {
                "timestamp": now,
                "event_kind": event_kind,
                "author": author,
                "title": title,
                "body": body[:400],
                "delivery_mode": delivery_mode,
                "detail": delivery_detail,
            },
        )
        sub.recent_deliveries = sub.recent_deliveries[:25]
        self._save_subscriptions(subs)

        if broadcast_event is not None:
            try:
                await broadcast_event({"type": "run_updated", "run_id": sub.id, "status": "router:pass_through"})
            except Exception:
                pass

        return {
            "subscription": sub.model_dump(),
            "delivery_mode": delivery_mode,
            "detail": delivery_detail,
        }

    async def ingest_event(
        self,
        req: RouterEventIngestRequest,
        *,
        db: Any = None,
        orchestrator: Any = None,
        goal_orchestrator: Any = None,
        broadcast_event: Any = None,
    ) -> dict[str, Any]:
        """Evaluate an inbound event through Pass-Through Subscriptions first, then Zero-Tool Router Rules."""
        async with self._lock:
            # 1. Pass-Through PR/Issue Thread Subscription check (NEVER wakes the Router!)
            if req.kind in ("pr_comment", "ci_failure"):
                matched_sub = self._match_subscription(req)
                if matched_sub is not None:
                    delivery = await self.deliver_to_subscription(
                        matched_sub.id,
                        event_kind=req.kind,
                        author=req.author,
                        title=req.title,
                        body=req.body,
                        orchestrator=orchestrator,
                        goal_orchestrator=goal_orchestrator,
                        broadcast_event=broadcast_event,
                    )
                    ev = RouterEventRecord(
                        kind=req.kind,
                        repo_name=req.repo_name,
                        branch=req.branch,
                        thread_ref=req.thread_ref or matched_sub.thread_ref,
                        author=req.author,
                        title=req.title,
                        body=req.body[:800],
                        severity=req.severity,
                        goal_id=req.goal_id or (matched_sub.owner_id if matched_sub.owner_kind == "goal" else None),
                        finding_id=req.finding_id,
                        disposition="pass_through_routed",
                        disposition_detail=delivery["detail"],
                        subscription_id=matched_sub.id,
                    )
                    self._record_event(ev)
                    return {"event": ev.model_dump(), "ticket": None, "pass_through": delivery}

            # 2. Zero-Tool Rule Evaluation
            rules = [r for r in self.list_rules() if r.enabled]
            haystack = f"{req.title}\n{req.body}\n{req.author}".lower()

            for rule in rules:
                if rule.event_kind != "any" and rule.event_kind != req.kind:
                    continue
                if rule.repo_name and rule.repo_name != "*" and rule.repo_name != req.repo_name:
                    continue
                if rule.branch_pattern and rule.branch_pattern != "*" and req.branch:
                    if not fnmatch.fnmatch(req.branch, rule.branch_pattern):
                        continue
                if req.kind in ("sarif_regression", "graph_finding"):
                    if _SEV_RANK.get(req.severity, 0) < _SEV_RANK.get(rule.min_severity, 3):
                        ev = RouterEventRecord(
                            kind=req.kind,
                            repo_name=req.repo_name,
                            branch=req.branch,
                            thread_ref=req.thread_ref,
                            author=req.author,
                            title=req.title,
                            body=req.body[:800],
                            severity=req.severity,
                            disposition="filtered_noise",
                            disposition_detail=(
                                f"Severity '{req.severity}' below rule '{rule.name}' threshold '{rule.min_severity}'."
                            ),
                        )
                        self._record_event(ev)
                        return {"event": ev.model_dump(), "ticket": None, "pass_through": None}

                matched_ignore = next(
                    (pat for pat in rule.ignore_patterns if pat.lower() in haystack),
                    None,
                )
                if matched_ignore is not None or rule.action_mode == "silent_log":
                    reason = (
                        f"Silently suppressed by ignore pattern '{matched_ignore}' in rule '{rule.name}'."
                        if matched_ignore
                        else f"Rule '{rule.name}' is set to silent_log."
                    )
                    ev = RouterEventRecord(
                        kind=req.kind,
                        repo_name=req.repo_name,
                        branch=req.branch,
                        thread_ref=req.thread_ref,
                        author=req.author,
                        title=req.title,
                        body=req.body[:800],
                        severity=req.severity,
                        disposition="filtered_noise",
                        disposition_detail=reason,
                    )
                    self._record_event(ev)
                    return {"event": ev.model_dump(), "ticket": None, "pass_through": None}

                # Actionable event -> coalesce into open pending Mandate Ticket or mint a new one!
                dedupe_scope = req.goal_id or req.branch or "*"
                dedupe_key = f"{rule.id}:{req.repo_name}:{req.kind}:{dedupe_scope}"
                tickets = self.list_tickets()
                existing_ticket = next(
                    (
                        t
                        for t in tickets
                        if t.status == "pending_approval"
                        and (
                            t.dedupe_key == dedupe_key
                            or (
                                not t.dedupe_key
                                and t.rule_id == rule.id
                                and t.repo_name == req.repo_name
                                and t.event_kind == req.kind
                                and (t.goal_id or "") == (req.goal_id or "")
                            )
                        )
                    ),
                    None,
                )

                if existing_ticket is not None:
                    ev = RouterEventRecord(
                        kind=req.kind,
                        repo_name=req.repo_name,
                        branch=req.branch,
                        thread_ref=req.thread_ref,
                        author=req.author,
                        title=req.title,
                        body=req.body[:800],
                        severity=req.severity,
                        goal_id=req.goal_id,
                        finding_id=req.finding_id,
                        disposition="ticket_issued",
                        ticket_id=existing_ticket.id,
                        coalesced_into_ticket_id=existing_ticket.id,
                    )
                    existing_ticket.dedupe_key = dedupe_key
                    existing_ticket.occurrence_count = max(1, existing_ticket.occurrence_count) + 1
                    if ev.id not in existing_ticket.event_ids:
                        existing_ticket.event_ids = (existing_ticket.event_ids + [ev.id])[-50:]
                    if req.finding_id and req.finding_id not in existing_ticket.finding_ids:
                        existing_ticket.finding_ids.append(req.finding_id)
                    existing_ticket.recent_occurrences.insert(
                        0,
                        {
                            "event_id": ev.id,
                            "title": req.title[:180],
                            "thread_ref": req.thread_ref,
                            "severity": req.severity,
                            "created_at": ev.created_at,
                        },
                    )
                    existing_ticket.recent_occurrences = existing_ticket.recent_occurrences[:20]
                    existing_ticket.summary = (
                        f"{existing_ticket.occurrence_count} coalesced {req.kind} events — latest: {(req.body or req.title)[:160]}"
                    )[:240]
                    append_note = f"\n- [{ev.created_at}] {req.title}: {(req.body or '')[:200]}"
                    if len(existing_ticket.prompt) + len(append_note) <= 6000:
                        existing_ticket.prompt = existing_ticket.prompt + append_note
                    existing_ticket.updated_at = _utc_now()
                    ev.disposition_detail = (
                        f"Coalesced into pending Mandate Ticket {existing_ticket.id} "
                        f"(x{existing_ticket.occurrence_count}) via rule '{rule.name}'."
                    )
                    self._record_event(ev)
                    self._save_tickets(tickets)
                    if broadcast_event is not None:
                        try:
                            await broadcast_event(
                                {"type": "run_updated", "run_id": existing_ticket.id, "status": "router:ticket"}
                            )
                        except Exception:
                            pass
                    return {
                        "event": ev.model_dump(),
                        "ticket": existing_ticket.model_dump(),
                        "pass_through": None,
                        "coalesced": True,
                    }

                prompt = (
                    rule.prompt_template.replace("{{event_kind}}", req.kind)
                    .replace("{{repo}}", req.repo_name)
                    .replace("{{branch}}", req.branch or "default")
                    .replace("{{ref}}", req.thread_ref or req.branch or "-")
                    .replace("{{title}}", req.title)
                    .replace("{{body}}", req.body or "(no additional details)")
                )
                compiled = compile_mandate(
                    {
                        "title": f"{rule.name}: {req.repo_name}",
                        "reason": f"Router ticket triggered by {req.kind}: {req.title[:120]}",
                        "allow_edits": rule.mandate_allow_edits,
                        "allowed_write_globs": rule.mandate_allowed_write_globs,
                        "denied_write_globs": rule.mandate_denied_write_globs,
                        "max_duration_seconds": rule.max_duration_seconds,
                        "security_profile": rule.security_profile,
                    }
                )
                assert compiled is not None
                ev = RouterEventRecord(
                    kind=req.kind,
                    repo_name=req.repo_name,
                    branch=req.branch,
                    thread_ref=req.thread_ref,
                    author=req.author,
                    title=req.title,
                    body=req.body[:800],
                    severity=req.severity,
                    goal_id=req.goal_id,
                    finding_id=req.finding_id,
                    disposition="ticket_issued",
                    disposition_detail=f"Issued Mandate Ticket via rule '{rule.name}' (sha256:{compiled.mandate_hash[:12]}).",
                )
                ticket = MandateTicketRecord(
                    rule_id=rule.id,
                    rule_name=rule.name,
                    event_id=ev.id,
                    event_kind=req.kind,
                    repo_name=req.repo_name,
                    dedupe_key=dedupe_key,
                    goal_id=req.goal_id,
                    finding_ids=[req.finding_id] if req.finding_id else [],
                    occurrence_count=1,
                    event_ids=[ev.id],
                    recent_occurrences=[
                        {
                            "event_id": ev.id,
                            "title": req.title[:180],
                            "thread_ref": req.thread_ref,
                            "severity": req.severity,
                            "created_at": ev.created_at,
                        }
                    ],
                    title=f"[{req.kind}] {req.repo_name}: {req.title}"[:180],
                    summary=(req.body or req.title)[:240],
                    prompt=prompt,
                    mandate=compiled.model_dump(),
                )
                ev.ticket_id = ticket.id
                self._record_event(ev)
                tickets.insert(0, ticket)
                self._save_tickets(tickets)

                if broadcast_event is not None:
                    try:
                        await broadcast_event({"type": "run_updated", "run_id": ticket.id, "status": "router:ticket"})
                    except Exception:
                        pass

                return {
                    "event": ev.model_dump(),
                    "ticket": ticket.model_dump(),
                    "pass_through": None,
                    "coalesced": False,
                }

            ev = RouterEventRecord(
                kind=req.kind,
                repo_name=req.repo_name,
                branch=req.branch,
                thread_ref=req.thread_ref,
                author=req.author,
                title=req.title,
                body=req.body[:800],
                severity=req.severity,
                disposition="unmatched",
                disposition_detail="No enabled Router rule matched; logged silently.",
            )
            self._record_event(ev)
            return {"event": ev.model_dump(), "ticket": None, "pass_through": None}

    async def dispatch_ticket(
        self,
        ticket_id: str,
        *,
        db: Any,
        goal_orchestrator: Any,
        broadcast_event: Any = None,
    ) -> dict[str, Any]:
        """Approve a Router Mandate Ticket and launch a scoped Goal Campaign carrying its Mandate."""
        from agent_hub.models import GoalCreateRequest

        tickets = self.list_tickets()
        ticket = next((t for t in tickets if t.id == ticket_id), None)
        if ticket is None:
            raise FileNotFoundError(f"Mandate Ticket not found: {ticket_id}")
        if ticket.status == "dispatched" and ticket.dispatched_goal_id:
            return {"ticket": ticket.model_dump(), "goal_id": ticket.dispatched_goal_id}

        repos = await db.list_repos()
        target_repo = next((r for r in repos if r.name == ticket.repo_name), None)
        mandate_dict = ticket.mandate or {}

        g_req = GoalCreateRequest(
            title=ticket.title[:100],
            goal_prompt=(
                f"{ticket.prompt}\n\n"
                f"[Immutable Mandate {mandate_dict.get('mandate_id', '')} "
                f"sha256:{str(mandate_dict.get('mandate_hash', ''))[:12]} | "
                f"allow_edits={bool(mandate_dict.get('allow_edits', False))}]"
            ),
            target_repo_ids=[target_repo.id] if target_repo else [],
            allow_edits=bool(mandate_dict.get("allow_edits", False)),
            security_profile=str(mandate_dict.get("security_profile") or "safe_sandbox"),
            auto_approve=False,
        )
        campaign = await goal_orchestrator.create_campaign(g_req)
        ticket.status = "dispatched"
        ticket.dispatched_goal_id = campaign.id
        ticket.updated_at = _utc_now()
        self._save_tickets(tickets)

        if broadcast_event is not None:
            try:
                await broadcast_event(
                    {"type": "run_updated", "run_id": ticket.id, "status": "router:ticket_dispatched"}
                )
            except Exception:
                pass

        return {"ticket": ticket.model_dump(), "goal": campaign.model_dump()}

    def _load_cursors(self) -> dict[str, Any]:
        cf = self._cursors_file()
        if not cf.is_file():
            return {"git_heads": {}, "seen_finding_ids": [], "initialized": False}
        try:
            raw = json.loads(cf.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
        return {"git_heads": {}, "seen_finding_ids": [], "initialized": False}

    def _save_cursors(self, cursors: dict[str, Any]) -> None:
        self._cursors_file().write_text(
            json.dumps(cursors, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    async def scan_local_watchers(
        self,
        *,
        db: Any,
        orchestrator: Any = None,
        goal_orchestrator: Any = None,
        broadcast_event: Any = None,
    ) -> dict[str, Any]:
        """Poll local Git repo HEADs and open High/Critical SARIF findings for deltas."""
        cursors = self._load_cursors()
        initialized = bool(cursors.get("initialized", False))
        git_heads: dict[str, str] = dict(cursors.get("git_heads") or {})
        seen_findings: set[str] = set(cursors.get("seen_finding_ids") or [])

        repos = await db.list_repos()
        findings = await db.list_security_findings(status="open", limit=200)
        run_to_goal = await db.map_runs_to_goals() if hasattr(db, "map_runs_to_goals") else {}

        new_events: list[dict[str, Any]] = []

        # 1. Local Git HEAD watcher
        for r in repos:
            if not r.is_git:
                continue
            rpath = Path(r.path)
            if not rpath.is_dir():
                continue
            try:
                proc = await asyncio.to_thread(
                    subprocess.run,
                    ["git", "-c", "core.fsmonitor=false", "log", "-1", "--format=%H%n%an%n%s"],
                    cwd=str(rpath),
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
            except Exception:
                continue
            if proc.returncode != 0:
                continue
            lines = (proc.stdout or "").splitlines()
            if not lines:
                continue
            sha = lines[0].strip()
            author = lines[1].strip() if len(lines) > 1 else ""
            subject = lines[2].strip() if len(lines) > 2 else "New commit"
            prev_sha = git_heads.get(r.id)
            git_heads[r.id] = sha
            if initialized and prev_sha and prev_sha != sha:
                res = await self.ingest_event(
                    RouterEventIngestRequest(
                        kind="git_commit",
                        repo_name=r.name,
                        branch=r.git_branch or "main",
                        thread_ref=sha[:10],
                        author=author,
                        title=subject,
                        body=f"Commit {sha[:12]} on branch {r.git_branch or 'main'} by {author}.",
                        severity="medium",
                    ),
                    db=db,
                    orchestrator=orchestrator,
                    goal_orchestrator=goal_orchestrator,
                    broadcast_event=broadcast_event,
                )
                new_events.append(res["event"])

        # 2. SARIF High/Critical regression watcher
        for f in findings:
            fid = str(f.get("id") or "")
            if not fid:
                continue
            sev = str(f.get("severity") or "medium").lower()
            is_new = fid not in seen_findings
            seen_findings.add(fid)
            if initialized and is_new and sev in ("critical", "high"):
                src_run_id = str(f.get("source_run_id") or "")
                owner_goal_id = run_to_goal.get(src_run_id) if src_run_id else None
                res = await self.ingest_event(
                    RouterEventIngestRequest(
                        kind="sarif_regression",
                        repo_name=str(f.get("repo_name") or "workspace"),
                        branch="",
                        thread_ref=str(f.get("rule_id") or fid),
                        author=str(f.get("tool_name") or "scanner"),
                        title=f"[{sev.upper()}] {f.get('rule_id', 'SARIF')} in {f.get('file_path', '')}",
                        body=str(f.get("message") or "")[:500],
                        severity="critical" if sev == "critical" else "high",
                        goal_id=owner_goal_id,
                        finding_id=fid,
                    ),
                    db=db,
                    orchestrator=orchestrator,
                    goal_orchestrator=goal_orchestrator,
                    broadcast_event=broadcast_event,
                )
                new_events.append(res["event"])

        self._save_cursors(
            {
                "git_heads": git_heads,
                "seen_finding_ids": sorted(seen_findings)[-1000:],
                "initialized": True,
                "last_scan_at": _utc_now(),
            }
        )
        return {
            "initialized_baseline": not initialized,
            "repos_watched": len(git_heads),
            "new_events_count": len(new_events),
            "new_events": new_events,
        }

    def summary(self) -> dict[str, Any]:
        rules = self.list_rules()
        events = self.list_events(limit=120)
        tickets = self.list_tickets()
        subs = self.list_subscriptions()
        cursors = self._load_cursors()

        grouped_events: dict[str, dict[str, Any]] = {}
        for e in events[:80]:
            scope = f"goal:{e.goal_id}" if e.goal_id else f"repo:{e.repo_name}"
            gkey = f"{scope}:{e.kind}:{e.disposition}"
            edump = e.model_dump()
            bucket = grouped_events.get(gkey)
            if bucket is None:
                grouped_events[gkey] = {
                    "group_key": gkey,
                    "repo_name": e.repo_name,
                    "goal_id": e.goal_id,
                    "kind": e.kind,
                    "disposition": e.disposition,
                    "count": 1,
                    "latest_at": e.created_at,
                    "latest_title": e.title,
                    "latest_detail": e.disposition_detail,
                    "events": [edump],
                }
            else:
                bucket["count"] += 1
                if len(bucket["events"]) < 15:
                    bucket["events"].append(edump)

        return {
            "active": True,
            "repos_watched": len(cursors.get("git_heads") or {}),
            "last_scan_at": cursors.get("last_scan_at"),
            "stats": {
                "rules_enabled": sum(1 for r in rules if r.enabled),
                "events_filtered_silently": sum(
                    1 for e in events if e.disposition in ("filtered_noise", "unmatched")
                ),
                "tickets_pending": sum(1 for t in tickets if t.status == "pending_approval"),
                "tickets_dispatched": sum(1 for t in tickets if t.status == "dispatched"),
                "active_subscriptions": sum(1 for s in subs if s.active),
                "pass_through_messages": sum(s.messages_routed for s in subs),
                "event_groups_count": len(grouped_events),
            },
            "rules": [r.model_dump() for r in rules],
            "tickets": [t.model_dump() for t in tickets[:50]],
            "subscriptions": [s.model_dump() for s in subs[:50]],
            "event_groups": list(grouped_events.values()),
            "events": [e.model_dump() for e in events[:50]],
        }
