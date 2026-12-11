# 07 — Frontend Architecture & All 14 UI Journeys

The Agent Hub web interface (`web/src/`) is a zero-cloud, React 18 + TypeScript + Vite + Tailwind CSS v4 + `xterm.js` single-page application served directly by FastAPI (bundled into `src/agent_hub/_web_dist/` for `uvx` wheel distributions).

---

## 1. Frontend Architecture Overview

```mermaid
flowchart TB
    App["App.tsx (Hash Router #/* + Sidebar Badges + Global State Refresh)"]
    WS["WebSocket Listeners (/api/events, /runs/{id}/stream, /runs/{id}/pty)"]
    API["api.ts (CSRF X-Agent-Hub-Token + Typed Fetch Wrapper)"]
    Views["Top-Level Section Views"]

    WS -->|Live invalidate| App
    App --> API
    App --> Views
    Views --> Dash["Overview & Attention Inbox (#/inbox)"]
    Views --> Goals["Goals (#/goals) + GoalDetailView"]
    Views --> Router["Event Router, Subscriptions & MCP Guard (#/router)"]
    Views --> SecLab["Security Lab: Quarantine, Arena, Playbooks, SARIF, Arsenal (#/security)"]
    Views --> LearnLab["Learning Lab: Memories, Evolution, Routing, Security & Context Pack (#/learning)"]
    Views --> Assets["Relationship Map (#/graph, lazy) | Repos | Library | Bundles | Schedules | Runs | Settings"]
```

### Key Architectural Patterns (`web/src/`)
1. **Hash Deep-Linking (`App.tsx`):** Every top-level view (`dashboard`, `inbox`, `goals`, `router`, `security`, `learning`, `graph`, `repos`, `library`, `bundles`, `schedules`, `runs`, `settings`) plus convenience aliases (`attention`, `skills`, `subagents`, `engines`, `instructions`, `mcp-guard`, `subscriptions`, `learning-lab`, `playbooks`) resolves cleanly on load and updates `window.location.hash` on sidebar navigation.
2. **Code Splitting & Modals:** Heavy visualization components (`RelationshipMap` SVG graph) and terminal components (`PtyTerminal` wrapping `@xterm/xterm`) are separated cleanly to keep initial bundle loads fast. `GitHubSkillSearchModal.tsx` is accessible from the Library and Goal detail views for searching, previewing, importing, or cloning GitHub skill/agent repositories.
3. **CSRF-Protected Typed API Client (`web/src/api.ts`):** Lazily initializes `/api/session` once and automatically injects `X-Agent-Hub-Token` headers on every mutating request (`POST`, `PUT`, `PATCH`, `DELETE`).
4. **Live Badge Synchronization:** `refreshAll()` derives live sidebar badge counts from `/api/attention/inbox` (`total_decisions` on **Attention Inbox**, pending Mandate Tickets + MCP alerts on **Event Router**, pending `learning_proposal` count on **Learning Lab**, active/awaiting-input counts on **Runs**).

---

## 2. All 14 End-to-End UI Journeys

Every journey below has an illustrated walkthrough in [`docs/journeys/`](../journeys/README.md) and automated coverage in [`web/e2e/ui.e2e.mjs`](../../web/e2e/ui.e2e.mjs):

| # | UI Route(s) | Journey Summary | Doc Link |
|---|---|---|---|
| **01** | `#/library`, `#/runs/{id}` | **Cross-Repo Multi-Turn Skill:** Run repo A's skill on repo B in an isolated worktree, pause in `awaiting_input`, reply preserving session context, inspect diffs & artifacts | [Journey 01](../journeys/01-cross-repo-multi-turn-skill.md) |
| **02** | `#/bundles`, `#/schedules`, `#/runs/{id}` | **CLI Engine, Secret Redaction & Cron:** Parameterized `agent-hub.yaml` form, automatic `[REDACTED]` log scrubbing, Run Templates, 5-field cron preview & Run Now | [Journey 02](../journeys/02-cli-engine-templates-and-schedules.md) |
| **03** | `#/runs/{id}` | **Failed Run Diagnostics:** Error summary banners, red stderr line highlighting, `Errors only` log filter, and Command & Inputs replay view | [Journey 03](../journeys/03-failed-run-error-diagnostics.md) |
| **04** | `#/repos`, `#/graph`, `#/runs/{id}` | **Cross-Repo Sharing & Interactive PTY:** Symlink/Copy/Drift Sync modals, 3-column SVG Relationship Map, live `xterm.js` interactive HITL terminal | [Journey 04](../journeys/04-cross-repo-sharing-and-interactive-pty.md) |
| **05** | `#/security`, `#/runs/{id}` | **Quarantine Lab & Safe Probe:** 4-tier isolation badge bar, static `SKILL.md`/MCP scanner, zero-hook quarantine intake, 1-click Air-Gapped Probe, OS Audit, Data Shared & Audit Bundle | [Journey 05](../journeys/05-agent-quarantine-lab-and-safe-probe.md) |
| **06** | `#/security` | **Multi-Agent A/B Arena:** Parallel isolated worktree comparison of candidate brains (`api:ollama` vs. coding CLIs), Key Difference Matrix & 1-click Pick & Apply Diff | [Journey 06](../journeys/06-multi-agent-ab-arena.md) |
| **07** | `#/security` | **Security Playbooks & Ephemeral URL Audit:** 5 built-in 1-click playbooks, remote Git URL audit (clone -> scan -> Ed25519 sign -> wipe) & webhook SSRF guard | [Journey 07](../journeys/07-security-playbooks-ephemeral-audit-and-alerts.md) |
| **08** | `#/security` | **SARIF 2.1.0 Hub & Security Arsenal:** Multi-run deduplicated SARIF triage (`Fix & Verify`, `Suppress`, `Reopen`) & 22-item vetted Security Arsenal | [Journey 08](../journeys/08-sarif-findings-hub-and-security-arsenal.md) |
| **09** | `#/goals` | **Goal Orchestrator:** Strategist planning -> human permission gate -> sandboxed waves -> Dual-Graph facts -> Formatted `.md` report -> Phase 2 checkpoint continuation -> Ed25519 Audit Bundle | [Journey 09](../journeys/09-goal-orchestrator-report-and-signed-audit.md) |
| **10** | `#/dashboard`, `#/bundles`, `#/settings` | **Control Plane & Tier-4 MicroVMs:** Local-model USD savings, Tier-4 gVisor KVM selector in Run Modal, Agent Bundles with Kernel RO Mandate, `policy.yaml` & Offline License UI | [Journey 10](../journeys/10-isolation-tiers-policy-as-code-and-control-plane.md) |
| **11** | `#/inbox`, `#/bundles` | **Attention Inbox & Immutable Mandates:** High-signal decision queue (approvals, verified diffs, critical alerts, incident acknowledgment) & kernel `--ro-bind` enforcement | [Journey 11](../journeys/11-attention-inbox-and-immutable-mandates.md) |
| **12** | `#/security` | **Live Sandbox Self-Test, Red-Team Gauntlet & Skill Ablation:** Active ~0.2s sandbox probe, Honey-Repo Nutrition Labels, and empirical `±SKILL.md` Arena ablation | [Journey 12](../journeys/12-sandbox-selftest-gauntlet-and-skill-ablation.md) |
| **13** | `#/router` | **Event Router, PR Subscriptions & MCP Rug-Pull Guard:** Noise suppression, Mandate Ticket escalation, inline PR delivery timeline, and live Rug-Pull HTTP 403 block self-test | [Journey 13](../journeys/13-event-router-pr-subscriptions-and-mcp-guard.md) |
| **14** | `#/learning`, `#/inbox` | **Learning Lab & Shared Context Graph:** Scoped memory CRUD/voting/pruning, Eval Suites, Skill drafting & diff evolution, Inbox proposals, Ed25519 Audit Bundle, 1-click Rollback, Contextual Bandit tester, Gauntlet probes, Leases/Coverage & Context Pack preview | [Journey 14](../journeys/14-learning-lab-evolution-and-context-pack.md) |

---

## 3. Automated UI E2E & Multi-Viewport Quality Gate

Running `cd web && npm run test:ui` executes [`web/e2e/ui.e2e.mjs`](../../web/e2e/ui.e2e.mjs) against a real FastAPI server + isolated temporary repos + mock CLI session scripts in headless Chrome:
- Exercises all **24 sequential UI flows** end to end (including Flow 24: GitHub Skill & Agent Repository Search, Summary/README Preview & 1-Click Add to Library).
- Sweeps all **13 top-level sidebar sections** at both **`1440×900`** and **`1280×800`** viewports to verify zero horizontal layout overflow (`scrollWidth <= innerWidth + 2`).
- Fails the build on any uncaught `pageerror`, `console.error`, or unexpected `HTTP >= 400` response.
