# Agent Hub — Architecture & Capabilities Reference

This document is the complete, up-to-date technical reference for everything implemented in **Agent Hub**—from its local-first core and ARTEX-style Goal Orchestrator to its cross-platform OS sandboxes, bidirectional MCP bridge, offline Ed25519 licensing, Policy-as-Code guardrails, and tamper-evident signed audit bundles.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    subgraph UI["React + Vite + Tailwind + xterm.js SPA (Code-Split, Hash Deep-Links)"]
        Dash["Overview & Attention Inbox (#/inbox)"]
        GoalsUI["Goals (#/goals: Plan -> Gate -> Execute -> Report -> PR)"]
        RouterUI["Event Router, PR Subs & MCP Guard (#/router)"]
        SecUI["Security Lab (#/security: Quarantine / A/B Arena / SARIF Hub / Arsenal)"]
        LearnUI["Learning Lab (#/learning: Memories / Evals / Evolution / Routing / Context Pack)"]
        RunsUI["Runs (Activity / Raw / PTY / OS Audit / Data Shared / Diff)"]
        AssetsUI["Repos / Unified Library / Agent Bundles / Map"]
        SettingsUI["Runners & Config (Env / Budget / License / Policy)"]
    end

    subgraph API["FastAPI Local Control Plane (127.0.0.1:8765 — server.py + 9 Routers)"]
        Core["server.py (Catalog, Runs, WS /api/events)"]
        GoalsR["routers/goals.py (Campaigns, Installs, Knowledge, WS)"]
        SecR["routers/security_lab.py (Attention Inbox, Quarantine, A/B Arena, SARIF, Arsenal)"]
        AutoR["routers/automation.py (Templates, Schedules)"]
        McpR["routers/mcp.py (MCP Consumer + Rug-Pull Guard + POST /api/mcp Producer)"]
        RouterR["routers/super_agent.py (Event Router, Mandate Tickets & PR Thread Subscriptions)"]
        LearnR["routers/learning.py (Memories, Evals, Evolution, Bandit, Hardening)"]
        InvR["routers/inventory.py (Tags & CycloneDX SBOM)"]
        GhR["routers/github_skills.py (GitHub Search, Import & Clone-to-Skill/MCP)"]
        ProR["routers/pro.py (License, Cost Analytics, Worktree PR, Policy, Audit Bundles)"]
    end

    subgraph Engine["Execution, Security & Persistence Layer"]
        Policy["Policy-as-Code Gate (policy.py)"]
        GO["Goal Orchestrator (Dual-Graph Planner + Workers + Verifier + Checkpoints)"]
        RO["Run Orchestrator & A/B Arena (CLI Engines / Coding CLIs / CLI-as-Agent / ModelPool)"]
        LearnEng["5-Phase Self-Learning Engine & ARTEX Context Pack"]
        SB["4-Tier Cross-OS Sandbox (bwrap+strace | macOS Seatbelt | Docker/Podman | Tier-4 MicroVM)"]
        Proxy["Egress Domain-Allowlist Proxy (UDS / TCP + Loopback SSRF Lock + Honeypot Canaries)"]
        WT["Git Worktree Manager & 1-Click PR Creator"]
        Audit["Ed25519 Signed Audit Bundles & Data-Shared Ledger"]
        DB["SQLite (27 Tables, schema_migrations v6)"]
    end

    UI <-->|"Loopback HTTP + CSRF + WebSocket"| API
    API --> Policy
    Policy --> GO & RO & LearnEng
    GO --> RO
    RO --> SB & Proxy & WT
    RO & GO & LearnEng --> Audit & DB
```

---

## 2. Core Modules & Responsibilities

| Module | File | Responsibility |
|---|---|---|
| **Config, Persistence & Agent Bundles** | `src/agent_hub/config.py`, `src/agent_hub/db.py`, `src/agent_hub/routers/automation.py` | Multi-root YAML config, `monthly_usd_budget`, `cloned_repos_dir` (`<data_dir>/repos`), SQLite (`hub.db`) with versioned `schema_migrations` (v6, 27 tables), rebuildable asset index, durable run/goal/knowledge/learning tables, and composable **Agent Bundles** (`POST/PUT /api/templates`, `POST /api/templates/{id}/run`) persisting Agent Brain (`brain_id`/`runner_cli`) + 1..N Skills (`ephemeral_asset_ids`) + Sandbox Profile + Immutable Execution Mandate. |
| **Multi-Format Scanner, Linker & GitHub Skill Search** | `src/agent_hub/scanner.py`, `src/agent_hub/linker.py`, `src/agent_hub/github_skills.py`, `src/agent_hub/routers/github_skills.py` | Auto-discovers Git repos (including `<data_dir>/repos`), `SKILL.md`, Markdown subagents, `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`, and CLI engines; symlink/copy/ephemeral cross-repo attach with SHA-256 drift detection and repo bootstrapping; plus GitHub Skill & Agent Repository Search (`GET /api/github/skills/search`, `preview`, `file`, `POST /api/github/skills/import`, `POST /api/github/skills/clone`) with README preview, Zero-Trust prompt-injection vetting, native multi-file `SKILL.md` pack import, README-to-Skill/Subagent synthesis, hardened repo cloning (`wrapper_kind`: `auto\|skill\|subagent\|mcp`), and frontmatter `local_repo_path` / `mcp_server_id` auto-mounting in `adapters.py` and `cli_agent_runner.py`. |
| **Unified LLM Client & ModelPool** | `src/agent_hub/runner/llm_client.py`, `src/agent_hub/runner/providers.py` | Zero-dependency stdlib OpenAI-compatible/Anthropic/Gemini client; detects local Ollama, cloud APIs, and coding CLIs (`agy`, `gemini`, `claude`, `codex`, `opencode`); automatic 429/quota cooldown & failover. |
| **Goal Orchestrator (ARTEX)** | `src/agent_hub/runner/goal_orchestrator.py`, `src/agent_hub/runner/goal_planner.py` | Zero-tool Strategist Planner generating minimal reviewable Intent DAGs, human permission gates, selective wake-ups, read-only worktree skipping, `verify_intent_outcome` Verifier, `trust="untrusted"` fact tagging, immutable checkpoints (`state.json`, `execution_plan.md`), Phase `N → N+1` continuation/forking, durable auto-resume, and Workspace Knowledge Store. |
| **Permission-Gated Capability Installer** | `src/agent_hub/runner/capability_installer.py`, `src/agent_hub/builtin_tools/web_search_agent.py` | Proposes missing built-in agents (e.g., SSRF-hardened zero-dependency Web Search Agent), skills, subagents, CLI packages, or external `github_repo` capabilities (GitHub candidate search, Trust Scorecard, hardened local clone & wrapper build on approval); requires explicit approval + typed confirmation for unvetted packages, enforced by `policy.yaml`; installs packages in isolated per-tool venvs. |
| **4-Tier Cross-Platform OS & MicroVM Sandbox** | `src/agent_hub/runner/sandbox.py`, `src/agent_hub/runner/seccomp.py`, `src/agent_hub/runner/microvm.py`, `src/agent_hub/runner/canary_trap.py`, `src/agent_hub/runner/proxy.py`, `src/agent_hub/runner/os_audit.py`, `src/agent_hub/runner/data_ledger.py` | **Tier 1–2 (OS Native):** Linux `bwrap --unshare-net` + pure-Python **cBPF `seccomp` filter** (blocking 22 kernel-escape syscalls including `io_uring`, `bpf`, `mount`, `kexec`, module load with `EPERM`) + UDS allowlist proxy + `strace` syscall audit (noise-filtered so clean agents score 0 alerts) + tmpfs size caps + `RLIMIT_CORE=0`/`RLIMIT_FSIZE=512MB`; macOS Apple Seatbelt (`sandbox-exec` SBPL) blocking writes outside approved dirs, blocking `~/.ssh`/`~/.aws`/`~/.gnupg`/`Library/Keychains`/browsers, and locking network to `none` or loopback proxy. **Tier 3 (Container):** `docker`/`podman` (`--read-only`, `--cap-drop=ALL`, `--network=none`). **Tier 4 (MicroVM):** Hardware-virtualized **rootless gVisor KVM Sentry** (`runsc --rootless --platform=kvm`, zero-sudo, ~225ms cold boot with read-only OCI rootfs & `--network=none --host-uds=open`), **gVisor Systrap**, **Firecracker KVM**, **Kata Containers** (`--runtime=kata`), and **macOS Lima** (`limactl`), failing closed when `sandbox_backend="microvm"` is requested without ready VM assets. |
| **Bidirectional MCP & Runtime Rug-Pull Guard** | `src/agent_hub/runner/mcp_client.py`, `src/agent_hub/mcp_guard.py`, `src/agent_hub/mcp_server.py`, `src/agent_hub/routers/mcp.py` | Consumes external stdio (sandboxed via `bwrap`) and HTTP MCP servers into the Goal Planner catalog; exposes Agent Hub itself via `POST /api/mcp` and `agent-hub mcp` stdio bridge with **19 MCP tools + 3 live MCP resources** (`hub://context/workspace`, `hub://findings/open`, `hub://memories/trusted`); **pins canonical SHA-256 digests of every tool schema/description** and re-verifies live `tools/list` BEFORE any `tools/call` executes, hard-blocking dynamic tool-poisoning ("rug-pull") mutations with HTTP `403`, Attention Inbox critical alerts, and a 1-click Live Rug-Pull Self-Test. |
| **Always-On Zero-Tool Event Router & Pass-Through PR Subscriptions** | `src/agent_hub/event_router.py`, `src/agent_hub/routers/super_agent.py`, `web/src/components/SuperAgentRouterView.tsx` | Persistent background watcher & event router (`#/router`) monitoring local Git commits, SARIF regressions, and inbound PR/CI events—silently filtering noise, issuing SHA-256 **Mandate Tickets** for actionable triggers, and routing follow-up PR comments/CI failures via **Pass-Through Thread Subscriptions** directly to the owning Run or Goal worktree worker without waking the Router. |
| **Policy-as-Code & Immutable Mandates** | `src/agent_hub/policy.py`, `src/agent_hub/mandate.py` | Declarative `policy.yaml` enforced at runtime before runs, goals, and capability installs, PLUS per-run & Goal Worker **Immutable Execution Mandates** (canonical SHA-256 hash, kernel `--ro-bind`/`EROFS` when `allow_edits=False` across all 4 sandbox tiers, inline glob write guards, egress domain/duration caps, post-turn compliance gate blocking `apply_worktree`, and inclusion inside Ed25519 Signed Audit Bundles). |
| **Unified Human Attention Inbox** | `src/agent_hub/attention.py`, `web/src/components/AttentionInboxView.tsx` | Attention-minimizing decision queue (`#/inbox`, `GET /api/attention/inbox`, `POST /api/attention/acknowledge`) consolidating actionable items by Goal Campaign & Category—Mandate violations, Canary `SIGKILL`s, High/Critical open SARIF findings, coalesced Router Mandate Tickets, `learning_proposal` Evolution Proposal diff cards, Goal/Replan approvals, pending install gates, multi-turn `awaiting_input` runs, and verified Mandate-compliant worktree diffs—while keeping routine background workers silent. |
| **5-Phase Self-Learning Engine & ARTEX Shared Graph** | `src/agent_hub/learning/{poison_guard,memory_engine,context_pack,evaluator,evolver,bandit_router,skill_synthesizer,security_hardener,event_bridge}.py`, `src/agent_hub/routers/learning.py`, `web/src/components/LearningLabView.tsx` | Closed-loop evolution (`#/learning`): Poison-Guard-checked scoped playbook memories (`global`/`repo`/`skill`/`bundle`) with Markdown mirrors, ARTEX Context Pack compiler, deterministic 7-check Eval Suites, GEPA Pareto evolution with Ed25519-signed 1-click rollback, UCB1 contextual bandit routing (`$0` local Ollama parity promotion), negative-lift pruning, Auto-Skill Synthesis, Gauntlet regression probe synthesis, and `LearningPolicy` enforcement. |
| **Deterministic Inventory Tagger & CycloneDX SBOM** | `src/agent_hub/inventory_tagger.py`, `src/agent_hub/routers/inventory.py`, `web/src/components/InventoryDrawerModal.tsx` | Deterministic stack, framework, surface, and AI tagging across `pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `Dockerfile`, and workflows; generates normalized PURL SBOM components (`GET /api/inventory/sbom`) and supports custom repo/asset tags. |
| **Tamper-Evident Signed Audit Bundles** | `src/agent_hub/audit_bundle.py` | Exports self-contained `agent-hub.audit-bundle.v1` JSON evidence packs for any Run or Goal, SHA-256 hashing every section and signing the canonical manifest with a local mode-`0600` Ed25519 key; verifiable via `POST /api/audit-bundle/verify`. |
| **Agent Quarantine Lab, Red-Team Gauntlet, Live Self-Test & Synchronous Canaries** | `src/agent_hub/quarantine.py`, `src/agent_hub/gauntlet.py`, `src/agent_hub/runner/canary_trap.py`, `src/agent_hub/runner/sandbox.py`, `src/agent_hub/runner/proxy.py`, `src/agent_hub/runner/sandbox_bridge.py` | Zero-execution static intake scanner (npm/pip hooks, credential harvesting, stealth Unicode, prompt injection, context-calibrated `AH-SC-001` scoring), Trust Scorecard (`0–100`), 1-click **Safe Probe**, **1-Click Live Sandbox Self-Test** (Canary `SIGKILL`, egress lock, RO rootfs), **Active Honey-Repo Red-Team Gauntlet** issuing Ed25519 **Security Nutrition Labels** (`PASS` / `SANDBOX_ONLY` / `REJECT`), **Synchronous Linux FIFO + `inotify(IN_OPEN)` Honeypot Canary Traps**, loopback control-plane SSRF guards, and **HTTP-to-HTTPS Zero-Key LLM Reverse Gateway**. |
| **Side-by-Side Multi-Agent A/B Arena & Skill A/B Ablation** | `src/agent_hub/arena.py`, `src/agent_hub/runner/cli_agent_runner.py`, `src/agent_hub/routers/security_lab.py`, `web/src/components/SecurityLabView.tsx` | Runs 2–4 candidate agents (or the same agent **± `SKILL.md`** in **Skill A/B Ablation** mode) against the exact same target repository & prompt in parallel isolated Git worktrees + sandboxes; direct model APIs (`api:ollama` / cloud APIs) get a full sandboxed tool harness (`list_files`, `search_code`, `read_file`, `patch_file`, `write_file`, skill injection, text tool-call fallback); computes live Key Difference matrices, side-by-side diffs/outputs, and 1-click **Pick & Apply Diff**. |
| **Unified SARIF 2.1.0 Hub, Playbooks, Ephemeral Audits & Security Arsenal** | `src/agent_hub/sarif_hub.py`, `src/agent_hub/notifications.py`, `src/agent_hub/builtin_tools/mcp_skill_auditor.py`, `src/agent_hub/routers/security_lab.py` | Deduplicated SARIF 2.1.0 & `lint-report.json` Findings Triage UI, suppressions, 1-click **Fix & Verify** Goal creation, **5 built-in 1-click Security Playbooks** (with TTL-cached CLI discovery for instant launch), **Ephemeral Git URL Audit** (hardened clone → scan → Ed25519 signed report → wipe), **SSRF-hardened Slack/Discord/Webhook security alerts** (validated on save & dispatch for Canary SIGKILL, Critical SARIF, Goal Approval), built-in zero-dependency **MCP & `SKILL.md` Security Auditor**, and a **22-item vetted Security Arsenal** (Semgrep, Gitleaks, Trivy, OSV-Scanner, Bandit, Checkov, pip-audit, Promptfoo, 6 Security Subagents & 7 Security Skills). |
| **Offline Ed25519 Licensing** | `src/agent_hub/licensing.py`, `scripts/issue_license.py` | Pure-Python RFC 8032 Ed25519 offline license verifier & issuer (`AHPRO-<payload>.<sig>`, zero external crypto deps, zero phone-home). |
| **Cost & Local-Model Savings Analytics** | `src/agent_hub/analytics.py` | Blended USD rate cards across Anthropic/OpenAI/Gemini/OpenRouter/Ollama, actual vs. estimated spend, quantified savings from local models, monthly budget progress bar, and CSV export. |
| **1-Click Worktree → PR** | `src/agent_hub/runner/pr_creator.py`, `web/src/components/CreatePrModal.tsx` | Dry-run preview and 1-click commit/push/PR (`gh`/`glab` + compare URL fallback) embedding an auto-generated **Security & Provenance Scorecard** in the PR description. |
| **Self-Contained Distribution** | `pyproject.toml`, `scripts/build_release.py`, `Dockerfile`, `.github/workflows/release.yml` | Bundles pre-built `web/dist` into `agent_hub/_web_dist/` inside the PyPI wheel (`uvx agent-hub-local serve` with zero Node.js), multi-stage Docker image, and automated CI/PyPI/GHCR releases. |

---

## 3. Security & Privacy Invariants

1. **Loopback-Only Control Plane & Optional Strict CSRF:** Binds `127.0.0.1` by default with `Host`/`Origin` allowlist checks, browser CSRF token enforcement, and optional `strict_csrf` (`AGENT_HUB_STRICT_CSRF=1`) requiring `X-Agent-Hub-Token` on all mutating `/api/*` requests.
2. **Zero `sh -c` Execution:** All CLI engines, coding CLIs, MCP servers, `git`, `gh`, `glab`, and sandboxes run via discrete `argv` arrays.
3. **Zero Secrets in SQLite:** `.env` profiles live mode-`0600` on disk (`~/.config/agent-hub/env-profiles/`); secret values are redacted to `[REDACTED]` across live WebSockets and logs.
4. **Prompt-Injection Isolation:** Facts originating from web/network tools or MCP HTTP servers are tagged `trust="untrusted"` and automatically block `auto_approve_adaptive` execution.
5. **Supply-Chain & Policy Gates:** Unvetted third-party package installs require typed package confirmation (and can be hard-blocked globally via `policy.yaml`).
6. **Air-Gapped & Offline First:** Works completely offline with local Ollama models, offline Ed25519 license verification, and local Ed25519 audit bundle signing.

---

## 4. API Surface Summary

- **Catalog, Workspace & GitHub Skill Search:** `GET /api/health`, `GET /api/repos`, `GET /api/assets`, `POST /api/scan`, `POST /api/repos/bootstrap`, `POST /api/links`, `GET /api/security/capabilities`, `GET /api/brains`, `GET /api/github/skills/search`, `GET /api/github/skills/preview`, `GET /api/github/skills/file`, `POST /api/github/skills/import`, `POST /api/github/skills/clone`
- **Runs & Provenance:** `POST /api/runs`, `GET /api/runs/{id}`, `POST /api/runs/{id}/input`, `GET /api/runs/{id}/os-audit`, `GET /api/runs/{id}/data-shared`, `GET /api/runs/{id}/diff`, `POST /api/runs/{id}/worktree/apply|discard`, `POST /api/runs/{id}/pr`, `GET /api/runs/{id}/audit-bundle`
- **Goal Orchestrator:** `POST /api/goals`, `GET /api/goals/{id}`, `POST /api/goals/{id}/approve|replan|pause|resume|cancel|continue|checkpoint`, `POST /api/goals/{id}/installs/{iid}/approve|reject`, `GET /api/goals/{id}/state|plan.md|audit-bundle`, `POST /api/goals/{id}/worktree/apply|discard|pr`, `GET /api/knowledge`
- **Automation (`routers/automation.py`):** `GET /api/env-profiles`, `GET/POST/PUT/DELETE /api/templates`, `POST /api/templates/{id}/run`, `GET/POST/PUT/DELETE /api/schedules`, `POST /api/schedules/preview`, `POST /api/schedules/{id}/toggle|run-now`
- **MCP & Runtime Rug-Pull Guard:** `GET/POST/DELETE /api/mcp-servers`, `POST /api/mcp-servers/{id}/sync|call|repin|disable`, `GET /api/security/mcp-guard`, `POST /api/security/mcp-guard/selftest`, `POST /api/security/mcp-guard/alerts/{id}/resolve`, `POST /api/mcp`
- **Super-Agent Event Router & Pass-Through PR Subscriptions:** `GET /api/router`, `POST /api/router/rules`, `PATCH/DELETE /api/router/rules/{id}`, `POST /api/router/events`, `POST /api/router/scan`, `POST /api/router/tickets/{id}/dispatch|dismiss`, `POST /api/router/subscriptions`, `POST /api/router/subscriptions/{id}/deliver`, `DELETE /api/router/subscriptions/{id}`
- **Security Lab, Attention Inbox, Quarantine, Gauntlet, Playbooks, Alerts & A/B Arena:** `GET /api/attention/inbox`, `POST /api/attention/acknowledge`, `GET /api/quarantine/trials`, `POST /api/quarantine/intake`, `POST /api/quarantine/trials/{id}/probe`, `POST /api/quarantine/trials/{id}/verdict`, `DELETE /api/quarantine/trials/{id}`, `POST /api/quarantine/audit-text`, `POST /api/security/sandbox-selftest`, `POST /api/security/gauntlet`, `GET/POST /api/arena/matches`, `GET/DELETE /api/arena/matches/{id}`, `POST /api/arena/matches/{id}/winner`, `GET /api/security/playbooks`, `POST /api/security/playbooks/{id}/launch`, `POST /api/security/ephemeral-audit`, `GET/PUT /api/security/notifications`, `POST /api/security/notifications/test`, `GET /api/security/isolation/options`, `PUT /api/security/sandbox-image`, `POST /api/security/microvm/enable-gvisor`, `GET /api/security/findings`, `POST /api/security/sarif/ingest`, `POST /api/security/sarif/sync-runs`, `PATCH /api/security/findings/{id}`, `POST /api/security/findings/{id}/remediate`, `GET /api/security/arsenal`, `POST /api/security/arsenal/{id}/install`
- **Self-Learning & ARTEX Shared Graph (`routers/learning.py`):** `GET/POST /api/learning/memories`, `POST /api/learning/memories/{id}/vote|status`, `GET /api/learning/episodes`, `POST /api/learning/context-pack`, `GET/POST /api/learning/coverage`, `GET /api/learning/leases`, `POST /api/learning/leases/claim`, `DELETE /api/learning/leases/{id}`, `GET/POST /api/learning/evals`, `GET /api/learning/evals/{id}/runs`, `GET /api/learning/proposals`, `POST /api/learning/proposals/{id}/approve|reject|rollback`, `GET /api/learning/proposals/{id}/audit-bundle`, `GET /api/learning/routing/stats`, `POST /api/learning/routing/outcome|recommend`, `GET /api/learning/pruning/candidates`, `POST /api/learning/pruning/retire`, `GET /api/learning/policy`, `GET /api/learning/skills/patterns`, `POST /api/learning/skills/synthesize`, `POST /api/learning/security/harden`, `GET /api/learning/security/probes`, `POST /api/learning/events/evaluate`
- **Inventory & SBOM (`routers/inventory.py`):** `GET /api/inventory/summary|tags|components|sbom`, `PUT /api/repos/{id}/tags`, `PUT /api/assets/{id}/tags`, `POST /api/inventory/rescan`
- **Pro, Policy & Governance:** `GET/DELETE /api/license`, `POST /api/license/activate`, `GET /api/analytics/costs`, `PUT /api/analytics/budget`, `GET /api/analytics/costs/export.csv`, `GET/PUT /api/policy`, `POST /api/audit-bundle/verify`

---

## 5. Configuring Tier-4 MicroVM Isolation

Agent Hub automatically inspects host virtualization capabilities via `GET /api/security/capabilities` and fails closed (returning HTTP `400`) if `sandbox_backend="microvm"` is explicitly requested without a ready hypervisor/image:

- **Linux (1-Click UI Rootless gVisor KVM / Systrap — Zero Terminal):** Click the **Tier 4 MicroVM** badge in **Security Lab** (`#/security`) and press **Enable Tier-4 gVisor KVM (OS Prompt)** — Agent Hub downloads official Ubuntu `runsc` into `~/.local/bin/runsc` if missing and invokes the native OS Polkit (`pkexec`) dialog to authorize `/etc/apparmor.d/runsc`, activating `microvm:gvisor-kvm` live (~225ms cold boot, read-only OCI rootfs, `--network=none --host-uds=open`). On headless SSH hosts, click **Copy Headless Command**. You can also pick a Tier-3 Docker/Podman sandbox image directly from the same UI panel (persisted in `config.yaml`).
- **Linux (Firecracker KVM):** Ensure `/dev/kvm` is accessible, install `firecracker`, and export `AGENT_HUB_FIRECRACKER_KERNEL=/path/to/vmlinux` and `AGENT_HUB_FIRECRACKER_ROOTFS=/path/to/rootfs.ext4`.
- **Linux (Docker Kata Containers or gVisor):** Register `kata` or `runsc` as a Docker runtime and export `AGENT_HUB_SANDBOX_IMAGE=<your-sandbox-image>`.
- **macOS (Lima MicroVM):** Run `brew install lima && limactl start --name=agent-hub-vm template://ubuntu-lts` (or set `AGENT_HUB_LIMA_INSTANCE=<name>`).
