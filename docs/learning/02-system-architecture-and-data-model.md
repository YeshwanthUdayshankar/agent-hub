# 02 — System Architecture & Data Model

## 1. Layered System Diagram

```mermaid
flowchart TB
    subgraph Client["Browser / External Clients"]
        SPA["React 18 + Vite + Tailwind + xterm.js SPA (127.0.0.1:8765)"]
        MCPExt["External MCP Clients (agy, Claude Code, Hermes, Cursor)"]
    end

    subgraph ControlPlane["FastAPI Control Plane (server.py + 9 Routers)"]
        direction LR
        CoreAPI["Core API & WebSockets (/api/events, /runs/{id}/stream, /runs/{id}/pty)"]
        Routers["goals | security_lab | automation | super_agent | learning | inventory | mcp | github_skills | pro"]
        Guard["Security Middleware: Loopback Check + Origin/Host Check + Strict CSRF"]
    end

    subgraph Services["Domain Services"]
        Scanner["Scanner & Watchdog Watcher"]
        Linker["Linker & Repo Bootstrap"]
        Goals["Goal Orchestrator + Strategist Planner + Verifier"]
        RunOrch["Run Orchestrator + A/B Arena + ModelPool"]
        SecLab["Quarantine + Gauntlet + SARIF Hub + MCP Guard + Event Router"]
        Learn["Self-Learning Engine (Poison Guard, Memory, Context Pack, Evolver, Bandit, Synthesizer)"]
    end

    subgraph Runtime["Isolation & Audit Layer"]
        Sandbox["4-Tier Sandbox: bwrap+seccomp | macOS Seatbelt | Docker/Podman | Tier-4 MicroVM"]
        Proxy["UDS/TCP Egress Allowlist Proxy + Canary SIGKILL + Zero-Key Gateway"]
        Worktree["Git Worktrees + PR Creator + Env Secret Redactor + OS Audit (strace)"]
        Signer["Ed25519 Audit Bundle Signer + Offline License Verifier"]
    end

    subgraph Storage["Persistence Layer"]
        Disk["Local Filesystem: Repos, Skills, Playbooks/*.md, gauntlet_probes/*.json, policy.yaml, .env (0600)"]
        SQLite["SQLite (~/.local/share/agent-hub/hub.db — 27 tables, WAL/FKs)"]
    end

    SPA <-->|"HTTP + CSRF + WS"| ControlPlane
    MCPExt <-->|"POST /api/mcp or stdio"| ControlPlane
    ControlPlane --> Guard --> Services
    Services --> Runtime
    Services --> Storage
    Runtime --> Storage
```

---

## 2. Backend Module & Router Map

### 2.1 Core Application & Mounted Routers
Bootstrapped by `create_app()` in `src/agent_hub/server.py`, Agent Hub mounts 9 specialized FastAPI `APIRouter` modules:

| Router / Module | Path | Primary Responsibilities |
|---|---|---|
| **Core Server** | `src/agent_hub/server.py` | Workspace scan, repos/assets/links/runs CRUD, worktree diff/apply/discard, `/api/health`, `/api/brains`, `/api/cli-tools`, WebSockets (`/api/events`, `/api/runs/{id}/stream`, `/api/runs/{id}/pty`), static SPA serving (`web/dist` or bundled `_web_dist`). |
| **Goals Router** | `src/agent_hub/routers/goals.py` | Goal campaigns CRUD, approve/replan/pause/resume/cancel/continue/checkpoint, install request approval/rejection (`github_repo` + packages/skills), worktree actions, `/api/knowledge`, `/api/capabilities/installable`, live goal WebSocket. |
| **Security Lab Router** | `src/agent_hub/routers/security_lab.py` | Attention Inbox (`GET /api/attention/inbox`, `POST /api/attention/acknowledge`), Agent Quarantine intake/probe/verdict, snippet `audit-text`, 1-click Live Sandbox Self-Test, Red-Team Gauntlet, A/B Arena matches, Security Playbooks, Ephemeral Git URL audits, SARIF ingestion/sync/triage, Webhook notifications, Isolation options & gVisor enablement. |
| **Super-Agent Router** | `src/agent_hub/routers/super_agent.py` | Zero-tool Event Router rules/events/scan/tickets (`dispatch\|dismiss`) and Pass-Through PR Thread Subscriptions (`bind\|deliver\|delete`). |
| **Learning Router** | `src/agent_hub/routers/learning.py` | Phase 1–4 Learning API: scoped memories CRUD + voting + status promotion, episodes, Context Pack compiler, anchor coverage & exclusive leases, Eval Suites/runs, Evolution Proposals (`approve\|reject\|rollback\|audit-bundle`), contextual bandit stats/recommend, negative-lift pruning, auto-skill synthesis, security hardening probes, LearningPolicy, and Graph Event Triggers. |
| **Inventory Router** | `src/agent_hub/routers/inventory.py` | Deterministic stack tagging summary, tag queries, CycloneDX-style SBOM component search, custom repo/asset tags, and forced inventory rescan. |
| **MCP Router** | `src/agent_hub/routers/mcp.py` | External MCP server registration (`stdio`/`http`), tool syncing with SHA-256 pinning, guarded test tool calls, Runtime MCP Rug-Pull Guard (`mcp-guard`, `selftest`, `repin`, `disable`, alerts), AND the inbound JSON-RPC 2.0 MCP producer endpoint (`POST /api/mcp`). |
| **GitHub Skills Router** | `src/agent_hub/routers/github_skills.py` | Search GitHub skill/agent repositories, preview summaries/READMEs/Trust Scorecards, fetch raw files, import native `SKILL.md` packs or README-synthesized Skills/Subagents, and run hardened repo clones into `<data_dir>/repos` as Skills or MCP servers. |
| **Automation Router** | `src/agent_hub/routers/automation.py` | Agent Bundles (`templates`) CRUD + launch, 5-field Cron Schedules CRUD + pause/resume/run-now, and `/api/env-profiles`. |
| **Pro Router** | `src/agent_hub/routers/pro.py` | Offline Ed25519 license activation (`AHPRO-...`), cost & local-model USD savings analytics + CSV export, Policy-as-Code (`GET/PUT /api/policy`), 1-click Worktree → PR, and signed Audit Bundle export/verification (`GET /api/runs/{id}/audit-bundle`, `GET /api/goals/{id}/audit-bundle`, `POST /api/audit-bundle/verify`). |

---

## 3. SQLite Persistence Architecture (`src/agent_hub/db.py`)

Agent Hub uses `aiosqlite` with `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and 6 forward schema migrations tracked inside `schema_migrations`.

### All 27 Runtime Tables (Grouped by Domain)

| Domain | Tables | Purpose |
|---|---|---|
| **Catalog & Linking** | `repos`, `assets`, `asset_links` | Indexed local Git repositories, `SKILL.md`/subagent/engine/instruction metadata + SHA-256 hashes, cross-repo symlink/copy provenance + drift status. |
| **Execution & Automation** | `runs`, `schedules`, `templates` | Individual stream/PTY run records (brain, status, isolation, worktree branch, tokens, cost, alerts, OS audit), recurring cron jobs, composable Agent Bundles. |
| **Goal Orchestrator** | `goal_campaigns`, `goal_intents`, `goal_facts`, `goal_events`, `goal_install_requests` | Durable campaign state, Intent DAG steps (`depends_on`, anchors, leases, acceptance criteria), Dual-Graph trusted/untrusted facts, structured campaign event logs, permission-gated capability installs. |
| **Knowledge & MCP** | `mcp_servers`, `workspace_knowledge` | Registered external MCP servers & pinned tool manifests; promoted high-confidence workspace facts shared across campaigns. |
| **Security Lab & Arena** | `agent_trials`, `security_findings`, `arena_matches` | Quarantined agent/skill trust scorecards, deduplicated SARIF 2.1.0 findings (`fingerprint` + status), parallel multi-agent A/B comparisons & winner feedback. |
| **Asset Inventory Graph** | `inventory_tags`, `inventory_components` | Deterministic stack/posture/surface/AI tags and normalized PURL SBOM components per repo, asset, and MCP server. |
| **Self-Learning & ARTEX Shared Graph** | `learning_memories`, `learning_episodes`, `coverage_records`, `work_leases`, `eval_suites`, `eval_runs`, `evolution_proposals`, `routing_stats` | Scoped playbook rules (`global|repo|skill|bundle`) with helpful/harmful votes & quarantine state; trajectory episodes; TTL-bounded anchor coverage stamps; exclusive renewable multi-agent work leases; deterministic eval suites & runs; GEPA evolution diffs & rollback snapshots; UCB1 bandit metrics per `(task_cluster, repo_id, asset_id, brain_id)`. |
| **Schema Tracking** | `schema_migrations` | Forward migration version registry preventing destructive upgrades on existing user DBs. |

---

## 4. Configuration & Filesystem Layout

Agent Hub separates **configuration**, **runtime state/evidence**, and **user code**:

- **Config directory (`~/.config/agent-hub/`):**
  - `config.yaml`: `roots`, `include_global_dirs`, `watch_filesystem`, `sandbox_image`, `strict_csrf`, ignore globs, CLI overrides.
  - `policy.yaml`: Declarative `OrgPolicy` + nested `LearningPolicy` (`src/agent_hub/policy.py`).
  - `runners.yaml`, `providers.yaml`, `mcp-servers.yaml`: Custom coding CLIs, OpenAI-compatible/cloud providers, MCP registrations.
  - `env-profiles/*.env`: Mode-`0600` secret files referenced by profile name only.
  - `engines/*.yaml`, `custom_tools.json`, `license.key`, `audit_signing.key`: User-defined CLI manifests, Ed25519 keys, offline license token.
- **Data directory (`~/.local/share/agent-hub/`):**
  - `hub.db`: SQLite database.
  - `repos/<owner>__<repo>/`: Hardened clones created via GitHub Skill/Capability cloning (`cloned_repos_dir`).
  - `runs/<run_id>/`: Redacted `run.log`, `artifacts/`, `os_audit.json`, `data_shared.json`, worktree snapshots.
  - `campaigns/<campaign_id>/`: Checkpoints (`state.json`, `execution_plan.md`) & snapshots.
  - `worktrees/<run_id>/`: Ephemeral Git worktrees (detached from user's dirty working directory).
  - `playbooks/*.md`: Human-readable Markdown mirrors regenerated atomically whenever trusted `learning_memories` change.
  - `gauntlet_probes/probe_*.json`: Auto-synthesized security regression probes generated from real incidents.
  - `proposals/<proposal_id>/` + `synthesized_skills/<slug>/SKILL.md` + `audit_bundles/`: Rollback snapshots, drafted skills, and Ed25519 Signed Audit Bundles.
  - `router_state.json`, `attention_ack.json`, `mcp_guard_state.json`, `security_notifications.json`: Lightweight JSON state for Event Router, Inbox acknowledgments, MCP tool SHA-256 pins, and webhook alerts.

---

## 5. Control-Plane Network & Browser Security Boundaries

1. **Loopback Binding:** Binds `127.0.0.1` by default so control-plane APIs are unreachable from the LAN unless explicitly overridden.
2. **Host & Origin Validation:** Middleware inspects `Host` and `Origin` headers to prevent cross-site DNS rebinding attacks.
3. **Session CSRF Token (`X-Agent-Hub-Token`):** The React SPA fetches `/api/session` and attaches `X-Agent-Hub-Token` on all mutating (`POST`, `PUT`, `PATCH`, `DELETE`) requests. Strict enforcement can be toggled via `AGENT_HUB_STRICT_CSRF=1` or `strict_csrf`.
4. **Discrete `argv` Execution & Path Confinement:** All subprocess calls avoid `sh -c`; file readers/writers (worktree diffs, artifact downloads, evolution proposal targets, repo bootstrapper) canonicalize paths with `Path.resolve()` and reject escapes outside allowed workspace/config/data roots.
