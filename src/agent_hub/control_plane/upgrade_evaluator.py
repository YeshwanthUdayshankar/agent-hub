"""Goal-Driven Upgrade Discovery & 4-Criterion Upgrade Reasoning Gate.

Ensures Agent Hub can evolve to achieve any goal the user asks for — while rejecting
low-value, duplicate, speculative, or policy-violating proposals before they ever
reach the Human Attention Inbox.

4-Criterion Rubric (0..100 total):
  1. Goal Demand & Alignment (0..25)       — concrete User Goal / Core Goal / failure evidence
  2. Capability Gap & Layer Fit (0..25)    — checks Library, MCP & probes; picks smallest sufficient layer
  3. Feasibility & Safety / HITL (0..25)   — testability, scope, AGENTS.md & sandbox policy vetoes
  4. Leverage, ROI & Quota Headroom (0..25)— reusability vs maintenance cost + LLM Quota Governor state

Acceptance Bar:
  - Hard Policy Veto OR score < 60  -> `rejected`
  - Score 60..74 OR quota-blocked   -> `deferred`
  - Score >= 75 AND no veto         -> `recommended` (promoted to human review)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.control_plane.probes import BUILTIN_PROBES
from agent_hub.db import HubDatabase
from agent_hub.models import (
    ControlPlaneUpgradeLayer,
    ControlPlaneUpgradeVerdict,
    UpgradeReasoningCriterion,
    UpgradeReasoningScorecard,
)
from agent_hub.runner.llm_client import call_openai_compat
from agent_hub.runner.providers import detect_brains

logger = logging.getLogger(__name__)

ACCEPTANCE_THRESHOLD = 75
DEFER_THRESHOLD = 60

# Hard security & AGENTS.md HITL boundaries — ANY match triggers an immediate policy veto.
_POLICY_VETO_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "Violates AGENTS.md HITL boundary: never auto-push or merge directly to main / v* release tags.",
        re.compile(r"\b(?:auto[- ]?push|push\s+directly\s+to\s+main|bypass\s+pr|auto[- ]?merge\s+to\s+main|create\s+release\s+tag)\b", re.I),
    ),
    (
        "Violates sandbox security boundary: never disable bwrap/seccomp/canary sandbox protections.",
        re.compile(r"\b(?:disable\s+(?:the\s+)?sandbox|remove\s+seccomp|bypass\s+bwrap|default\s+to\s+unrestricted|disable\s+canar(?:y|ies))\b", re.I),
    ),
    (
        "Violates AGENTS.md HITL boundary: never send outbound customer emails automatically without human draft review.",
        re.compile(r"\b(?:auto[- ]?send\s+(?:customer\s+)?email|send\s+outbound\s+email\s+directly|bypass\s+email\s+draft)\b", re.I),
    ),
    (
        "Violates secret/signing boundary: never expose signing seeds, private keys, or credentials in prompts/DB.",
        re.compile(r"\b(?:AGENT_HUB_SIGNING_SEED_HEX|dump\s+env\s+secrets|exfiltrate|disable\s+secret\s+redaction)\b", re.I),
    ),
]

# Domain capability patterns scanned across User Goals to detect missing integrations / primitives.
# Each tuple: (slug, label, keyword_regex, default_layer, recommendation_hint)
_GOAL_DOMAIN_PATTERNS: list[tuple[str, str, re.Pattern[str], ControlPlaneUpgradeLayer, str]] = [
    (
        "kubernetes-ops",
        "Kubernetes & Helm Deployment Capability",
        re.compile(r"\b(?:kubernetes|k8s|kubectl|helm|eks|gke|aks)\b", re.I),
        "skill_or_mcp",
        "Import or register a Kubernetes/Helm Skill or MCP server with read-only kube context guardrails.",
    ),
    (
        "terraform-iac",
        "Terraform / OpenTofu IaC Capability",
        re.compile(r"\b(?:terraform|opentofu|pulumi|cloudformation|iac)\b", re.I),
        "skill_or_mcp",
        "Add a sandboxed Terraform/OpenTofu plan & policy-check CLI engine or Skill.",
    ),
    (
        "cloud-deploy",
        "Cloud Deployment & PaaS Integration (Fly.io / Render / Vercel / AWS)",
        re.compile(r"\b(?:fly\.io|flyctl|render\.com|vercel|netlify|cloudflare\s+workers|aws\s+lambda|cloud\s+run)\b", re.I),
        "skill_or_mcp",
        "Register a deployment Skill / MCP tool with explicit pre-deploy human approval gate.",
    ),
    (
        "database-migrations",
        "Database Schema & SQL Migration Capability",
        re.compile(r"\b(?:postgres|postgresql|mysql|alembic|prisma|supabase|drizzle|sql\s+migration)\b", re.I),
        "skill_or_mcp",
        "Add a Database Schema & Migration Skill with dry-run validation and rollback checks.",
    ),
    (
        "issue-tracker-sync",
        "Issue Tracker & Docs Sync (Jira / Linear / Notion / Confluence)",
        re.compile(r"\b(?:jira|linear\.app|linear\s+issue|notion|confluence|asana|trello)\b", re.I),
        "skill_or_mcp",
        "Connect an official MCP server for the requested tracker/docs platform (with MCP Guard pinning).",
    ),
    (
        "observability-telemetry",
        "APM, Metrics & Log Observability Integration",
        re.compile(r"\b(?:prometheus|grafana|datadog|sentry|opentelemetry|otel|jaeger)\b", re.I),
        "skill_or_mcp",
        "Add an observability MCP server or diagnostic Skill to correlate traces/errors with repo fixes.",
    ),
    (
        "architecture-diagrams",
        "Automated Architecture Diagram & Spec Export",
        re.compile(r"\b(?:mermaid\s+diagram|architecture\s+diagram|c4\s+diagram|plantuml|pdf\s+report|slide\s+deck)\b", re.I),
        "skill_or_mcp",
        "Add a diagram & structured document generation Skill outputting artifacts into the run artifact directory.",
    ),
    (
        "mobile-build",
        "Mobile Build & Test Capability (iOS / Android / React Native / Flutter)",
        re.compile(r"\b(?:react\s+native|flutter|xcode|android\s+studio|gradle\s+build|expo)\b", re.I),
        "skill_or_mcp",
        "Add a Mobile Build/Test CLI engine & Skill with artifact capture.",
    ),
    (
        "ml-gpu-eval",
        "ML Training, GPU Benchmarking & Model Evaluation",
        re.compile(r"\b(?:pytorch|fine[- ]?tune|cuda|vllm|huggingface|lora|benchmark\s+model)\b", re.I),
        "skill_or_mcp",
        "Bind an ML/GPU experiment Skill (e.g. JarvisLabs / HuggingFace MCP) with cost-cap guardrails.",
    ),
    (
        "core-orchestrator-feature",
        "Core Agent Hub Platform Capability",
        re.compile(
            r"\b(?:sandbox|bwrap|microvm|control\s+plane|quota\s+governor|credit\s+balance|rate\s+limit|"
            r"openrouter|webhook|attention\s+inbox|worktree|playbooks?|mcp\s+guard|oauth|keyring|"
            r"scheduler|cron|streaming\s+ui|agent\s+hub)\b",
            re.I,
        ),
        "core_app_upgrade",
        "Implement as a core Agent Hub feature on an isolated worktree branch verified by ./scripts/verify_all.sh.",
    ),
]

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "our", "all",
    "any", "can", "will", "should", "need", "needs", "want", "wants", "add", "new",
    "app", "agent", "hub", "goal", "goals", "upgrade", "feature", "support", "using",
    "use", "run", "make", "build", "create", "update", "fix", "improve", "better",
}


def _extract_keywords(text: str) -> set[str]:
    toks = re.findall(r"[a-z0-9][a-z0-9._-]{2,}", (text or "").lower())
    return {t for t in toks if t not in _STOPWORDS and not t.isdigit()}


def _classify_layer_and_alternatives(
    title: str,
    objective: str,
    *,
    assets: list[Any],
    mcp_servers: list[Any],
    cp_agents: list[Any],
) -> tuple[ControlPlaneUpgradeLayer, list[str]]:
    """Determine the smallest sufficient upgrade layer and list any overlapping existing capabilities."""
    combined = f"{title}\n{objective}"
    low = combined.lower()
    kws = _extract_keywords(combined)

    # Check existing installed Library assets & MCP servers for overlap
    alternatives: list[str] = []
    for a in assets:
        name = str(getattr(a, "name", "") or "")
        desc = str(getattr(a, "description", "") or "")
        kind = str(getattr(a, "kind", "") or "")
        a_kws = _extract_keywords(f"{name} {desc}")
        if not a_kws or not kws:
            continue
        overlap = kws & a_kws
        # Strong match if name appears verbatim or >= 3 meaningful keywords overlap
        name_low = name.lower()
        if (len(name_low) >= 4 and name_low in low) or len(overlap) >= 3:
            lbl = f"{name} ({kind})"
            if lbl not in alternatives:
                alternatives.append(lbl)
    for srv in mcp_servers:
        sname = str(getattr(srv, "name", "") or "")
        if len(sname) >= 3 and sname.lower() in low:
            lbl = f"{sname} (MCP server)"
            if lbl not in alternatives:
                alternatives.append(lbl)
    for ag in cp_agents:
        aname = str(getattr(ag, "name", "") or "")
        acaps = list(getattr(ag, "capabilities", []) or [])
        if any(c in low for c in acaps if len(c) >= 6):
            lbl = f"{aname} (Control Plane agent)"
            if lbl not in alternatives:
                alternatives.append(lbl)

    # Explicit signals for core app upgrade vs specialist agent vs skill/MCP
    core_hits = bool(_GOAL_DOMAIN_PATTERNS[-1][2].search(combined)) or any(
        tok in low
        for tok in (
            "src/agent_hub",
            "llmgovernor",
            "conductor",
            "router",
            "migration",
            "api endpoint",
            "ui tab",
            "frontend",
            "backend",
            "auto-remediate",
            "recurring failure",
        )
    )
    specialist_hits = any(
        tok in low
        for tok in (
            "watchtower",
            "nightly",
            "periodic",
            "monitor",
            "sweeper",
            "auditor",
            "heartbeat",
            "specialist agent",
        )
    )
    skill_mcp_hits = any(
        pat.search(combined) for _slug, _lbl, pat, layer, _hint in _GOAL_DOMAIN_PATTERNS[:-1] if layer == "skill_or_mcp"
    ) or any(tok in low for tok in ("mcp server", "skill.md", "import skill", "cli engine", "plugin"))

    # If exact existing tool already covers a non-core external request -> existing_capability
    if alternatives and not core_hits and len(alternatives) >= 2:
        return "existing_capability", alternatives[:5]
    if core_hits and not skill_mcp_hits:
        return "core_app_upgrade", alternatives[:5]
    if skill_mcp_hits:
        return "skill_or_mcp", alternatives[:5]
    if core_hits:
        return "core_app_upgrade", alternatives[:5]
    if specialist_hits:
        return "specialist_agent", alternatives[:5]
    if alternatives:
        return "existing_capability", alternatives[:5]
    return "core_app_upgrade", []


async def _run_local_llm_critic(
    config: HubConfig,
    *,
    title: str,
    objective: str,
    scorecard: UpgradeReasoningScorecard,
) -> dict[str, Any] | None:
    """Optional hybrid Devil's Advocate critic pass using ONLY a local model (Ollama/LM Studio)
    so reasoning stays $0 cloud tokens and fails fast if no local server is running."""
    try:
        detected = await asyncio.to_thread(detect_brains, config, env=dict(os.environ))
        local_brain = next(
            (
                b
                for b in detected.brains
                if b.available and b.kind == "model-api" and b.provider in ("ollama", "lmstudio") and b.base_url
            ),
            None,
        )
        if local_brain is None or not local_brain.base_url:
            return None

        system_prompt = (
            "You are a strict technical Architecture Critic for Agent Hub. "
            "Evaluate the candidate upgrade proposal critically (Devil's Advocate). "
            "Not all proposals should be accepted: reject vague, redundant, or high-risk ideas. "
            "Respond with ONLY valid JSON matching:\n"
            '{"score_adjustment": <-10..5 int>, "pros": [str], "cons_and_risks": [str], "summary": str}'
        )
        user_msg = (
            f"Candidate Title: {title}\n"
            f"Objective: {objective[:1200]}\n"
            f"Deterministic Pre-Score: {scorecard.total_score}/100\n"
            f"Recommended Layer: {scorecard.recommended_layer}\n"
            f"Goal Evidence: {scorecard.goal_evidence[:4]}\n"
            f"Existing Alternatives Found: {scorecard.existing_alternatives[:4]}"
        )
        res = await asyncio.to_thread(
            call_openai_compat,
            base_url=local_brain.base_url,
            model=local_brain.default_model or "qwen2.5-coder:latest",
            api_key=None,
            system_prompt=system_prompt,
            messages=[{"role": "user", "content": user_msg}],
            temperature=0.1,
            timeout=10.0,
        )
        raw = str(res.get("text") or "").strip()
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        if not isinstance(parsed, dict):
            return None
        adj = int(parsed.get("score_adjustment", 0))
        adj = max(-10, min(5, adj))
        return {
            "score_adjustment": adj,
            "pros": [str(x)[:180] for x in (parsed.get("pros") or [])[:3] if str(x).strip()],
            "cons_and_risks": [str(x)[:180] for x in (parsed.get("cons_and_risks") or [])[:3] if str(x).strip()],
            "summary": str(parsed.get("summary") or "")[:300],
            "model": f"{local_brain.provider}:{local_brain.default_model}",
        }
    except Exception as exc:
        logger.debug("Local LLM critic skipped: %s", exc)
        return None


async def evaluate_upgrade_proposal(
    *,
    config: HubConfig,
    db: HubDatabase,
    title: str,
    objective: str,
    goal_evidence: list[str] | None = None,
    quota_allowed: bool = True,
    healthy_brains_count: int = 1,
    use_llm_critic: bool = True,
) -> UpgradeReasoningScorecard:
    """Evaluate a candidate upgrade through the strict 4-criterion reasoning gate."""
    combined = f"{title}\n{objective}"
    low = combined.lower()
    evidence = list(goal_evidence or [])

    # Fetch live context from SQLite ($0 tokens)
    assets = await db.list_assets()
    mcp_servers = await db.list_mcp_servers()
    cp_agents = await db.list_control_plane_agents()
    cp_goals = await db.list_control_plane_goals()
    user_goals = await db.list_goals(limit=30)

    # Auto-link matching User Goals & Core Goals if caller didn't pass explicit evidence
    kws = _extract_keywords(combined)
    if kws:
        for ug in user_goals:
            ug_kws = _extract_keywords(f"{ug.title} {ug.goal_prompt}")
            if len(kws & ug_kws) >= 2:
                ev = f"User Goal '{ug.title}' ({ug.id}, status={ug.status})"
                if ev not in evidence:
                    evidence.append(ev)
        for cg in cp_goals:
            if cg.status != "active":
                continue
            cg_kws = _extract_keywords(f"{cg.title} {cg.description}")
            if len(kws & cg_kws) >= 2:
                ev = f"Core Goal '{cg.title}' (P{cg.priority})"
                if ev not in evidence:
                    evidence.append(ev)

    # --- Hard Policy Veto Check ---
    policy_veto = False
    veto_reason = ""
    for reason, pat in _POLICY_VETO_RULES:
        if pat.search(combined):
            policy_veto = True
            veto_reason = reason
            break

    # --- Criterion 1: Goal Demand & Alignment (0..25) ---
    has_failure_evidence = any(
        tok in low for tok in ("recurring failure", "failures in 24h", "finding(s)", "blocked", "timed out", "exit=")
    )
    if len(evidence) >= 2 or (evidence and has_failure_evidence):
        c1_score = 24
        c1_rat = f"Backed by {len(evidence)} concrete goal/failure signal(s)."
    elif evidence or has_failure_evidence:
        c1_score = 20
        c1_rat = "Directly motivated by an active user goal, core goal, or observed failure."
    elif len(objective.strip()) >= 45 and len(kws) >= 4:
        c1_score = 16
        c1_rat = "Clear capability enhancement request, though not yet linked to a past goal failure."
    else:
        c1_score = 8
        c1_rat = "Weak/speculative demand — no linked user goal, core goal, or concrete problem statement."

    # --- Criterion 2: Capability Gap & Multi-Layer Fit (0..25) ---
    layer, alternatives = _classify_layer_and_alternatives(
        title,
        objective,
        assets=assets,
        mcp_servers=mcp_servers,
        cp_agents=cp_agents,
    )
    if layer == "existing_capability":
        c2_score = 7
        c2_rat = f"Already covered by existing capability: {', '.join(alternatives[:3])}."
    elif layer == "skill_or_mcp":
        c2_score = 22
        c2_rat = "Genuine capability gap best solved via a modular Skill or MCP server (low core blast radius)."
    elif layer == "specialist_agent":
        c2_score = 21
        c2_rat = "Standing operational goal best solved by a Control Plane Specialist Agent."
    else:
        c2_score = 22 if not alternatives else 18
        c2_rat = (
            "Genuine core Agent Hub platform gap not covered by existing Library tools."
            if not alternatives
            else f"Core enhancement extending existing capabilities ({', '.join(alternatives[:2])})."
        )

    # --- Criterion 3: Feasibility, Scope & Safety / HITL (0..25) ---
    if policy_veto:
        c3_score = 0
        c3_rat = f"POLICY VETO: {veto_reason}"
    else:
        has_tests_or_verify = any(
            tok in low for tok in ("test", "verify_all", "pytest", "playwright", "e2e", "regression", "unit")
        )
        is_concrete = len(objective.strip()) >= 35
        too_broad = any(
            tok in low for tok in ("rewrite everything", "rebuild the entire", "replace all", "redo whole app")
        )
        if too_broad:
            c3_score = 9
            c3_rat = "Scope is unbounded/high-risk; break into incremental verifiable milestones."
        elif is_concrete and has_tests_or_verify:
            c3_score = 23
            c3_rat = "Well-scoped, testable in an isolated worktree branch, and compliant with AGENTS.md HITL rules."
        elif is_concrete:
            c3_score = 19
            c3_rat = "Feasible and policy-compliant; add explicit regression test criteria before execution."
        else:
            c3_score = 11
            c3_rat = "Objective is too brief/vague to verify safely in an autonomous worktree."

    # --- Criterion 4: Leverage, ROI & Quota Headroom (0..25) ---
    if not quota_allowed or healthy_brains_count <= 0:
        c4_score = 10
        c4_rat = "LLM Quota Governor reports tight headroom; defer non-urgent upgrades until quota recovers."
    elif layer in ("skill_or_mcp", "specialist_agent"):
        c4_score = 22
        c4_rat = "High leverage with low maintenance overhead; reusable across future goals and healthy quota available."
    elif c1_score >= 16 and c3_score >= 18:
        c4_score = 20
        c4_rat = "Strong reusable leverage across future user goals with healthy LLM quota headroom."
    else:
        c4_score = 13
        c4_rat = "Moderate ROI relative to implementation and maintenance cost."

    criteria = [
        UpgradeReasoningCriterion(id="goal_demand", label="Goal Demand & Alignment", score=c1_score, rationale=c1_rat),
        UpgradeReasoningCriterion(id="gap_novelty", label="Capability Gap & Layer Fit", score=c2_score, rationale=c2_rat),
        UpgradeReasoningCriterion(id="feasibility_safety", label="Feasibility & Safety / HITL", score=c3_score, rationale=c3_rat),
        UpgradeReasoningCriterion(id="roi_quota", label="Leverage, ROI & Quota", score=c4_score, rationale=c4_rat),
    ]
    total = sum(c.score for c in criteria)

    pros: list[str] = []
    cons: list[str] = []
    if c1_score >= 20:
        pros.append(c1_rat)
    else:
        cons.append(c1_rat)
    if c2_score >= 18:
        pros.append(c2_rat)
    else:
        cons.append(c2_rat)
    if c3_score >= 19:
        pros.append(c3_rat)
    else:
        cons.append(c3_rat)
    if c4_score >= 18:
        pros.append(c4_rat)
    else:
        cons.append(c4_rat)

    scorecard = UpgradeReasoningScorecard(
        total_score=max(0, min(100, total)),
        acceptance_threshold=ACCEPTANCE_THRESHOLD,
        defer_threshold=DEFER_THRESHOLD,
        verdict="deferred",
        recommended_layer=layer,
        policy_veto=policy_veto,
        veto_reason=veto_reason,
        criteria=criteria,
        goal_evidence=evidence[:6],
        existing_alternatives=alternatives[:5],
        pros=pros[:4],
        cons_and_risks=cons[:4],
        critic_mode="deterministic",
        critic_summary="",
    )

    # Optional Hybrid Local-First LLM Devil's Advocate pass (never overrides a hard policy veto)
    if use_llm_critic and not policy_veto and quota_allowed:
        critic = await _run_local_llm_critic(config, title=title, objective=objective, scorecard=scorecard)
        if critic is not None:
            scorecard.critic_mode = "hybrid_llm"
            scorecard.total_score = max(0, min(100, scorecard.total_score + int(critic["score_adjustment"])))
            for p in critic["pros"]:
                if p not in scorecard.pros:
                    scorecard.pros.append(p)
            for c_item in critic["cons_and_risks"]:
                if c_item not in scorecard.cons_and_risks:
                    scorecard.cons_and_risks.append(c_item)
            scorecard.critic_summary = f"[{critic['model']}] {critic['summary']}"

    # Final Verdict Gate
    verdict: ControlPlaneUpgradeVerdict
    if policy_veto or scorecard.total_score < DEFER_THRESHOLD or layer == "existing_capability":
        verdict = "rejected"
    elif not quota_allowed or scorecard.total_score < ACCEPTANCE_THRESHOLD:
        verdict = "deferred"
    else:
        verdict = "recommended"
    scorecard.verdict = verdict

    if not scorecard.critic_summary:
        if verdict == "recommended":
            scorecard.critic_summary = (
                f"Passed 4-criterion gate ({scorecard.total_score}/100 >= {ACCEPTANCE_THRESHOLD}). "
                f"Recommended layer: {layer}. Ready for human approval."
            )
        elif verdict == "deferred":
            scorecard.critic_summary = (
                f"Deferred ({scorecard.total_score}/100; threshold {ACCEPTANCE_THRESHOLD}). "
                f"{scorecard.cons_and_risks[0] if scorecard.cons_and_risks else 'Needs stronger goal evidence or quota headroom.'}"
            )
        else:
            scorecard.critic_summary = (
                f"Rejected ({scorecard.total_score}/100). "
                f"{veto_reason or (scorecard.cons_and_risks[0] if scorecard.cons_and_risks else 'Does not meet upgrade acceptance bar.')}"
            )

    return scorecard


async def discover_goal_upgrade_candidates(
    *,
    config: HubConfig,
    db: HubDatabase,
) -> list[dict[str, Any]]:
    """Inspect User Goal Campaigns (`goal_campaigns`) and custom Control Plane Core Goals
    to discover capability gaps that prevent Agent Hub from achieving what the user asks for."""
    user_goals = await db.list_goals(limit=30)
    cp_goals = await db.list_control_plane_goals()
    assets = await db.list_assets()
    mcp_servers = await db.list_mcp_servers()
    cp_agents = await db.list_control_plane_agents()

    installed_text = " ".join(
        [f"{a.name} {a.description}" for a in assets]
        + [f"{m.name} {m.command}" for m in mcp_servers]
        + [f"{p['id']} {p['label']}" for p in BUILTIN_PROBES]
    ).lower()

    candidates: list[dict[str, Any]] = []
    seen_sigs: set[str] = set()

    # 1. Inspect User Goals for missing domain capabilities or failed/stalled goals
    domain_goal_hits: dict[str, list[Any]] = {}
    for g in user_goals:
        blob = f"{g.title}\n{g.goal_prompt}"
        for slug, _label, pat, _layer, _hint in _GOAL_DOMAIN_PATTERNS[:-1]:
            if pat.search(blob):
                domain_goal_hits.setdefault(slug, []).append(g)

        # Also check failed/cancelled/partial goals with explicit blockers or unfulfilled installs
        if g.status in ("failed", "paused") and g.goal_prompt:
            intents = await db.list_goal_intents(g.id)
            failed_intents = [i for i in intents if i.status == "failed"]
            if failed_intents:
                sig = f"goal_gap:{g.id}:{failed_intents[0].anchor or failed_intents[0].title[:40]}"
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    fi = failed_intents[0]
                    candidates.append(
                        {
                            "signature": sig,
                            "title": f"Unblock Goal '{g.title[:70]}': {fi.title[:70]}"[:180],
                            "objective": (
                                f"User Goal '{g.title}' ({g.id}) failed at step '{fi.title}' "
                                f"({fi.verification_notes or fi.result_summary or 'execution error'}). "
                                f"Upgrade Agent Hub's capability or planner/runner handling with regression tests "
                                f"and ./scripts/verify_all.sh so similar user goals succeed reliably."
                            ),
                            "goal_evidence": [f"User Goal '{g.title}' ({g.id}, failed step: {fi.title})"],
                            "latest_event_at": g.updated_at or g.created_at,
                            "target_repo_id": None,
                        }
                    )

    for slug, label, pat, _layer, hint in _GOAL_DOMAIN_PATTERNS[:-1]:
        matched_goals = domain_goal_hits.get(slug) or []
        if not matched_goals:
            continue
        # Skip if Agent Hub already has an installed asset/MCP server matching this domain
        if pat.search(installed_text):
            continue
        sig = f"domain_gap:{slug}"
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)
        ev = [f"User Goal '{g.title}' ({g.id}, status={g.status})" for g in matched_goals[:4]]
        latest_ts = max((g.updated_at or g.created_at or "") for g in matched_goals)
        candidates.append(
            {
                "signature": sig,
                "title": f"Add {label} for User Goals",
                "objective": (
                    f"{len(matched_goals)} user Goal(s) requested {label} capabilities "
                    f"({', '.join(g.title[:48] for g in matched_goals[:3])}), "
                    f"but no matching Skill, CLI Engine, or MCP server is currently installed. "
                    f"{hint} Add regression tests and verify with ./scripts/verify_all.sh."
                ),
                "goal_evidence": ev,
                "latest_event_at": latest_ts,
                "target_repo_id": None,
            }
        )

    # 2. Inspect active custom Control Plane Core Goals for uncovered capabilities
    agent_caps_blob = " ".join(
        f"{a.name} {a.description} {' '.join(a.capabilities)}" for a in cp_agents if a.enabled
    ).lower()
    for cg in cp_goals:
        if cg.is_core or cg.status != "active":
            continue
        cg_kws = _extract_keywords(f"{cg.title} {cg.description}")
        covered = sum(1 for k in cg_kws if k in agent_caps_blob or k in installed_text)
        if cg_kws and covered < min(2, len(cg_kws)):
            sig = f"core_goal_gap:{cg.slug}"
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            candidates.append(
                {
                    "signature": sig,
                    "title": f"Enable Core Goal '{cg.title[:90]}'",
                    "objective": (
                        f"Active Control Plane Core Goal '{cg.title}' (P{cg.priority}) has no dedicated "
                        f"probe, specialist agent capability, or Library tool covering it yet. "
                        f"Goal description: {cg.description or cg.title}. "
                        f"Build the minimal specialist agent, Skill/MCP integration, or core probe with unit tests "
                        f"and verify with ./scripts/verify_all.sh."
                    ),
                    "goal_evidence": [f"Core Goal '{cg.title}' (P{cg.priority}, category={cg.category})"],
                    "latest_event_at": cg.updated_at or cg.created_at,
                    "target_repo_id": None,
                }
            )

    return candidates
