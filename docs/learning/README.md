# Agent Hub — Complete Product & Technical Learning Guide

Welcome to the **`docs/learning/`** handbook for **Agent Hub** (`agent-hub-local`). This folder explains the entire product—from high-level workflows and mental models down to OS kernel sandboxing, database tables, ARTEX Goal orchestration, Closed-Loop Self-Learning (Phases 1–5), Super-Agent automation, React UI journeys, and developer operations.

---

## 1. What Agent Hub Is

**Agent Hub** is a local-first, sandboxed **AI Agent Control Plane & Shared Intelligence Bus**. Instead of scattering `SKILL.md` playbooks, `.claude/agents/*.md` subagents, standalone CLI security/build engines (`agent-hub.yaml`), coding agent CLIs (`agy`, `claude`, `gemini`, `codex`, `opencode`), and external MCP servers across dozens of repositories, Agent Hub unifies them behind:

1. **Filesystem as the Source of Truth:** Local repos, skills, subagents, `.env` profiles (`0600`), and `policy.yaml` live natively on disk. SQLite acts as a rebuildable execution index, telemetry ledger, and Shared Context Graph.
2. **Defense-in-Depth Execution:** Every untrusted or mutating run can execute inside isolated Git worktrees (`agent-hub/<run-id>`) and a **4-tier sandbox** (`bwrap` + cBPF `seccomp` + UDS egress proxy + `strace` + Honeypot Canaries, macOS Seatbelt, Docker/Podman, or rootless Tier-4 MicroVMs) governed by Immutable Execution Mandates and Policy-as-Code.
3. **Human Attention Control:** Background Event Router watchers, Pass-Through PR Thread Subscriptions, and Goal Workers execute quietly while surfacing only human-judgment gates in the **Attention Inbox** (`#/inbox`).
4. **Closed-Loop Self-Learning & Shared Context Graph (`#/learning`):** Completed trajectories, human verdicts (Apply/Discard/Arena Winner), and security incidents feed back into scoped playbook memories, GEPA Pareto asset evolution with Ed25519-signed rollback, UCB1 contextual bandit routing (including `$0` local Ollama parity promotion), auto-synthesized skills, and a 19-tool / 3-resource bidirectional MCP server.

---

## 2. Reading Paths by Role

| Role | Recommended Path |
|---|---|
| **Product / New User** | [01 — Product & Mental Model](01-product-and-mental-model.md) → [07 — Frontend Architecture & UI Journeys](07-frontend-architecture-and-ui-journeys.md) → [../USER_JOURNEY.md](../USER_JOURNEY.md) |
| **Platform / Backend Engineer** | [02 — System Architecture & Data Model](02-system-architecture-and-data-model.md) → [03 — Execution Engine & Goal Orchestrator](03-execution-engine-and-goal-orchestrator.md) → [05 — Self-Learning & ARTEX Shared Graph](05-self-learning-and-artex-shared-graph.md) |
| **Security & Governance Engineer** | [04 — Security, Sandboxing & Governance](04-security-sandboxing-and-governance.md) → [06 — Super-Agent Automation & Event Router](06-super-agent-automation-and-event-router.md) |
| **Operator / Contributor** | [08 — Developer & Operations Handbook](08-developer-and-operations-handbook.md) → [../MANIFEST_SPEC.md](../MANIFEST_SPEC.md) → [../REQUIREMENTS.md](../REQUIREMENTS.md) |

---

## 3. Chapter Index

| Chapter | Focus | Key Topics Covered |
|---|---|---|
| [**01 — Product & Mental Model**](01-product-and-mental-model.md) | Product & UX foundations | Core domain objects, workspace scanning, Symlink/Copy/Ephemeral attach, Agent Bundles, Inbox-first control |
| [**02 — System Architecture & Data Model**](02-system-architecture-and-data-model.md) | Backend core & schemas | FastAPI control plane, 9 mounted routers, SQLite schema (`27` tables + `6` migrations), WebSocket buses, loopback CSRF |
| [**03 — Execution Engine & Goal Orchestrator**](03-execution-engine-and-goal-orchestrator.md) | Running agents & campaigns | Run lifecycle, CLI adapters & session resume, PTY terminal, Git worktrees & PRs, `ModelPool`, Strategist Planner, Verifier, Dual-Graph Memory |
| [**04 — Security, Sandboxing & Governance**](04-security-sandboxing-and-governance.md) | Zero-trust isolation | 4-tier sandboxes, cBPF `seccomp`, Honeypot Canary `SIGKILL`, Zero-Key LLM Gateway, Immutable Mandates, Quarantine Lab, Gauntlet, A/B Arena, SARIF Hub, MCP Rug-Pull Guard, Ed25519 Audit Bundles |
| [**05 — Self-Learning & ARTEX Shared Graph**](05-self-learning-and-artex-shared-graph.md) | Adaptive evolution (Phases 1–5) | Poison Guard, Scoped Memories & Playbooks, Context Pack compiler, GEPA Pareto Evolution & rollback, UCB1 Bandit & `$0` local parity, Negative-Lift Pruning, Auto-Skill Synthesis, Security Hardening, Graph Event Bridge, 19-tool MCP bus |
| [**06 — Super-Agent Automation & Event Router**](06-super-agent-automation-and-event-router.md) | Quiet autonomy & ops | Event Router rules & noise suppression, Mandate Tickets, Pass-Through PR Subscriptions, Cron Scheduler, Agent Bundles, Cost & Local-Savings Analytics, Webhook Alerts |
| [**07 — Frontend Architecture & UI Journeys**](07-frontend-architecture-and-ui-journeys.md) | React SPA & UX flows | Hash routes (`#/*`), live WebSocket sync, component map, all 14 visual UI journeys, Playwright E2E + multi-viewport audit suite |
| [**08 — Developer & Operations Handbook**](08-developer-and-operations-handbook.md) | Running & extending | Source/wheel/Docker/systemd setup, adding CLI engines & skills, connecting external MCP clients, Policy YAML recipes, test & audit commands |

---

## 4. Core Glossary

- **Asset (`AssetRecord`):** A discovered AI building block on disk—`skill` (`SKILL.md`), `subagent` (`agents/*.md`), `cli-engine` (`agent-hub.yaml` or registered local CLI), or `instruction` (`AGENTS.md` / `CLAUDE.md` / `GEMINI.md`).
- **Brain (`ResolvedBrain` / `BrainInfo`):** Any execution model backend available to Agent Hub: an auto-detected coding CLI (`cli:agy`, `cli:claude`, `cli:codex`, `cli:gemini`, `cli:opencode`), local Ollama (`api:ollama`), cloud model APIs (`api:anthropic`, `api:openai`, `api:gemini`, `api:openrouter`), or custom OpenAI-compatible endpoints.
- **Agent Bundle (`TemplateRecord`):** A composable preset pairing an optional Brain + 1..N Skills + Sandbox Profile + Immutable Mandate + optional Repo parameters for 1-click reuse or Cron scheduling.
- **Immutable Execution Mandate (`mandate.py`):** A cryptographically hashed (`sha256`) runtime contract compiled into kernel read-only mounts (`--ro-bind` / `EROFS` when `allow_edits=False`), write glob rules, egress domain limits, and timeout caps.
- **ARTEX Shared Context Graph:** Agent Hub's unified graph of **Inventory Tags & SBOM Components** + **Open SARIF Security Findings** + **Verified Workspace Knowledge & Scoped Memories** + **Anchor Coverage Stamps** + **Exclusive Work Leases**, compiled on demand into bounded Context Packs and served to internal workers and external MCP agents alike.
- **Evolution Proposal (`EvolutionProposalRecord`):** A candidate edit (or synthesized `SKILL.md` file) benchmarked against baseline evals, gated by Poison Guard and Pareto rules, queued in `#/inbox` and `#/learning`, applied atomically with an Ed25519 Signed Audit Bundle, and reversible via 1-click rollback.
