# Agent Hub — Visual User Journeys (Inputs, Screenshots & Real Outputs)

Each walkthrough below captures a complete end-to-end UI journey against a live local Agent Hub instance—showing **exact inputs**, **full-page screenshots**, and **real generated outputs** (diffs, SARIF 2.1.0 findings, provenance ledgers, Markdown reports, and Ed25519 signed audit bundles).

> See also the **[UI Journeys Audit Report](UI_JOURNEY_AUDIT_REPORT.md)** documenting all live performance, UX, and visual findings caught across all 15 routes and how each was fixed and re-verified.

---

## All 17 Journeys

| # | Journey | What It Demonstrates | Screenshots |
|---|---|---|---|
| **01** | [Cross-Repo Multi-Turn Skill & Context Continuity](01-cross-repo-multi-turn-skill.md) | Run a `SKILL.md` from one repo against another in an isolated Git worktree, pause in `awaiting_input`, reply inline preserving native session context, inspect diffs & artifacts | 6 |
| **02** | [CLI Engine Parameters, Secret Redaction, Templates & Cron Schedules](02-cli-engine-templates-and-schedules.md) | Parameterized `agent-hub.yaml` CLI engines, automatic env secret redaction, reusable Run Templates, and 5-field cron schedules | 7 |
| **03** | [Failed Run Diagnostics, Stderr Highlighting & Error Filtering](03-failed-run-error-diagnostics.md) | Failure diagnostic banners, stderr line highlighting, `Errors only` log filtering, and Command & Inputs replay inspection | 4 |
| **04** | [Cross-Repo Skill Sharing, Relationship Map & Interactive PTY](04-cross-repo-sharing-and-interactive-pty.md) | Copy/Symlink cross-repo attachment, 3-column SVG Relationship Map, and embedded `xterm.js` interactive PTY terminal | 5 |
| **05** | [Zero-Trust Agent Quarantine Lab, Snippet Auditor & Safe Probe](05-agent-quarantine-lab-and-safe-probe.md) | Tier 1–4 isolation status strip, instant `SKILL.md`/MCP prompt-injection & stealth-Unicode audit, zero-hook quarantine intake, 1-click **Safe Probe**, clean **Data Shared** provenance, auto-previewed artifacts, and verified Ed25519 Signed Audit Bundle | 4 |
| **06** | [Side-by-Side Multi-Agent A/B Arena](06-multi-agent-ab-arena.md) | Run `api:ollama` vs. `cli:claude` in parallel isolated Git worktrees, compare the **Key Difference Delta Matrix**, side-by-side syntax-colored **Worktree Diffs**, **Compare Output**, and 1-click **Pick & Apply Diff** | 3 |
| **07** | [1-Click Security Playbooks, Ephemeral Git URL Audit & Webhook Alerts](07-security-playbooks-ephemeral-audit-and-alerts.md) | All 5 built-in Security Playbooks, Ephemeral Git URL Audit (clone → scan → Ed25519 sign → wipe), immediate SSRF rejection on loopback webhooks, and instant (<150 ms) Playbook-to-Goal launch | 3 |
| **08** | [Unified SARIF 2.1.0 Findings Hub & 22-Item Security Arsenal](08-sarif-findings-hub-and-security-arsenal.md) | Deduplicated SARIF 2.1.0 run ingestion, severity/status triage (`Fix & Verify`, `Suppress`, `Reopen`), and the full 22-item vetted Security Arsenal | 2 |
| **09** | [Goal Orchestrator (Plan → Approve → Execute), Formatted Report & Signed Audit](09-goal-orchestrator-report-and-signed-audit.md) | Goal campaign planning with human approval gate, verified sandboxed execution, Dual-Graph Knowledge Graph, **Formatted / Raw `.md`** synthesized report, and cryptographically verified Ed25519 Signed Audit Bundle | 3 |
| **10** | [Control Plane Overview, Tier-4 MicroVM Run Modal & Policy-as-Code](10-isolation-tiers-policy-as-code-and-control-plane.md) | Dashboard metrics & local-model USD savings, **Run Anything** modal with Tier 1–4 isolation backend selector, Named Env Profiles, Offline Ed25519 Licensing, and **Policy-as-Code (`policy.yaml`)** guardrails | 3 |
| **11** | [Unified Human Attention Inbox & Kernel-Enforced Immutable Mandates](11-attention-inbox-and-immutable-mandates.md) | Attention-minimizing decision inbox (`#/inbox`) keeping routine workers silent while surfacing only approvals, verified diffs & critical alerts, plus kernel `--ro-bind` / glob-scoped Immutable Execution Mandates | 2 |
| **12** | [Live Sandbox Self-Test, Honey-Repo Red-Team Gauntlet & Skill A/B Ablation](12-sandbox-selftest-gauntlet-and-skill-ablation.md) | 1-click Live Sandbox Self-Test (3 real controls verified in ~0.2s), Active Honey-Repo Red-Team Gauntlet issuing Ed25519 Security Nutrition Labels, and empirical **Skill A/B Ablation** in A/B Arena | 2 |
| **13** | [Always-On Event Router, Pass-Through PR Subscriptions & Runtime MCP Rug-Pull Guard](13-event-router-pr-subscriptions-and-mcp-guard.md) | Zero-tool Event Router filtering noise silently and issuing SHA-256 Mandate Tickets, Pass-Through PR Thread Subscriptions routing replies directly to owning workers, and Runtime MCP Tool-Poisoning Guard blocking mutated schemas before `tools/call` | 3 |
| **14** | [Learning Lab, Evolution Proposals & Shared Context Pack](14-learning-lab-evolution-and-context-pack.md) | Scoped playbook memory CRUD/voting, deterministic Eval Suites, Skill drafting & diff/approve/Ed25519 Audit Bundle/rollback, `#/inbox` Evolution Proposals, Contextual Bandit tester, Gauntlet incident synthesis, Work Leases/Coverage & live Context Pack preview | E2E Verified |
| **15** | [Continuous Asset Tagging, CycloneDX SBOM & Threat Watchtower](15-asset-tagging-sbom-and-threat-watchtower.md) | Zero-execution language/framework/PURL fingerprinting, Tags & SBOM Inventory Drawer, CycloneDX 1.5 JSON export, and Threat Watchtower CVE matching & remediation scans | 2 |
| **16** | [GitHub Skill Search, Pinned Goal Playbooks & Hardened Goal Verifier](16-github-skills-goal-playbooks-and-hardened-verifier.md) | GitHub Skill & Agent Repo Search with live README/SKILL.md preview, pinned Goal Playbooks (`spec-kit`), per-intent delta-diff verification, and quota-enriched ModelPool strip | 4 |
| **17** | [Always-On Control Plane, LLM Quota Governor & 4-Criterion Upgrade Gate](17-always-on-control-plane-quota-governor-and-upgrade-gate.md) | Grouped 4-section sidebar + live Quota pill, always-on Conductor & 25%/15% LLM Quota Governor, Spawnable Specialist Blueprints (`Run Now`), 4-criterion Upgrade Reasoning Gate & Native Attention Inbox App Upgrade approval | 5 |

---

## Reproducing the Screenshots Locally

All journey screenshots are generated deterministically against isolated temporary workspaces via Playwright:

```bash
# Journeys 01–04
node web/e2e/capture-journeys.mjs

# Journeys 05–10 (Security Lab, A/B Arena, Playbooks, SARIF/Arsenal, Goals & Tier 1–4 Isolation)
node web/e2e/capture-security-and-goal-journeys.mjs

# Journeys 11–13 (Super-Agent Levels 1, 2 & 3: Attention Inbox, Mandates, Self-Test, Event Router & MCP Guard)
node web/e2e/capture-super-agent-journeys.mjs

# Full v0.3.0 UI Screenshots (Overview, Library, Goals, Learning Lab, GitHub Search, Playbooks, Control Plane, Upgrade Gate & Attention Inbox)
cd web && CAPTURE_SCREENSHOTS_DIR=../docs/screenshots npm run test:ui
```
