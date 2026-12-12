# Agent Hub

**The Local-First Control Plane & 4-Tier Sandbox for Autonomous Coding Agents.**

*Kubernetes + Vault + Datadog for your local AI engineering stack* — govern LLM quotas so automation never drains your headroom, run multi-stage Goals & Playbooks inside kernel-enforced sandboxes, triage only high-signal decisions in one Attention Inbox, and evolve your capabilities through a strict Upgrade Reasoning Gate.

![Agent Hub Overview](docs/screenshots/01-overview.png)

> **Want a full visual walkthrough?** See the **[End-to-End User Journey with Screenshots](docs/USER_JOURNEY.md)** covering every screen from Goal planning & approval to isolated Git worktree diffs, OS sandboxing, and interactive browser PTY terminals.

---

## Why Agent Hub?

Running multiple autonomous coding agents across local repositories quickly breaks down without a control plane:
- **Quota & spend blind spots:** Background agents silently drain 5-hour/weekly CLI limits or cloud API budgets with no reserve floor or local-model spillover.
- **Unconfined host access:** Untrusted skills, MCP servers, and coding CLIs run with access to `~/.ssh`, `~/.aws`, host keyrings, and arbitrary outbound networks.
- **Scattered assets & noisy terminals:** Reusable `SKILL.md` skills, subagents, `AGENTS.md` instructions, and standalone CLI engines drift across repos while terminal tabs flood you with noise.

**Agent Hub** unifies all of them into one local-first Control Plane (`127.0.0.1`) while keeping **your filesystem as the single source of truth** (zero cloud lock-in, zero token markup, zero secrets in SQLite).

---

## Key Capabilities

| Area | What Agent Hub Does |
|---|---|
| **Multi-Format Discovery** | Scans any number of configured workspace roots plus global agent folders (`~/.agents`, `~/.claude`, `~/.gemini`). Auto-indexes Git repos, `SKILL.md` skills, Markdown subagents, `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`, and CLI engine manifests while skipping `.git`, `.venv`, `node_modules`, build artifacts, and configurable ignore globs. |
| **Interactive Relationship Map** | Visual 3-column SVG dependency graph connecting **Schedules & Coding CLIs** → **Skills, Subagents & CLI Engines** → **Repositories**, showing ownership, symlink/copy sharing, scheduled runs, and click-to-trace inspection. |
| **Cross-Repo Sharing & Drift Sync** | Attach any skill or subagent from Repo A to Repo B (or globally) via **Symlink** (live sync), **Copy / Pin** (portable snapshot with SHA-256 drift detection and 1-click **Sync**), or **Ephemeral run-time attach** (zero repo mutation). |
| **New Repo Bootstrapping** | Guided wizard to initialize a new repository (`python-uv`, `node-ts`, `go`, `empty`) with `git init`, `AGENTS.md`, and pre-wired skills/subagents. |
| **Always-On Control Plane, Permission Boundaries & LLM Quota Governor (`#/control-plane`)** | Continuous **Main Orchestrator Conductor** running in hybrid mode (`$0`-token deterministic probes on every heartbeat, escalating to LLM reasoning only on anomalies or new goals). Enforces **Deterministic Control Plane Permission Boundaries** (`L0 Observer` / `L1 Advisor` / `L2 Sandboxed` / `L3 Delegator` with canonical SHA-256 `policy_hash`, an **immutable `L4` Human-Only HITL floor**, monotonic delegation attenuation `child <= parent`, `policy.yaml` ceiling, and kernel `ExecutionMandate` compilation). Delegates to the **LLM Quota & Exhaustion Governor** (tracks live `agy usage` 5h/7d windows, API rate-limit headers, and 5h/24h token & USD spend; soft-reroutes at 25% remaining and enforces a 15% hard reserve floor), **Health & Failure Sentinel**, **App Upgrade Agent** with a strict **4-Criterion Upgrade Reasoning Gate** (`>=75` promoted to Human Attention Inbox, `60–74` deferred, `<60`/vetoed rejected), **Expandable Core Goals**, and **Spawnable Specialist Agents** (5 one-click blueprints, 7 `$0` probes, Library bindings, `Run Now`). |
| **Goal Orchestrator (ARTEX-Style Autonomy)** | Dedicated **Goals** tab for high-level objectives across all discovered Agents, CLI Engines, Skills, and MCP tools: a zero-tool **Strategist Planner** builds a reviewable Intent DAG with acceptance criteria and pauses for your permission (**Plan → Approve → Execute**), runs isolated sandboxed **Workers** + **Verifier** checks backed by SQLite **Dual-Graph Memory**, **Token/Time Budgets**, **Durable Auto-Resume**, **Workspace Knowledge Store**, **Saved Phase Checkpoints & Follow-Up Continuation**, and **`ModelPool` automatic 429/quota failover**. |
| **Goal Playbooks & Pinned Methodologies** | Paste any GitHub workflow/skill repo URL (e.g., `https://github.com/github/spec-kit`) directly in **Goals** (`POST /api/goal-playbooks/from-github`) or click **Pin to All Goals** on any Library skill/subagent/CLI engine to set it as your default methodology for every new Goal. Auto-extracts ordered stages (`constitution → specify → plan → tasks → implement`), enforces them first-class in the Strategist Planner, and automatically skips already-initialized setup stages (e.g., existing `.specify/memory/constitution.md`) with 1-click per-goal override or disable. |
| **MCP Consumer & Producer** | Register external stdio or HTTP **MCP servers** (sandboxed via `bwrap` for stdio) so their tools join the Planner's capability pool, AND expose Agent Hub itself as an **MCP Server** (`POST /api/mcp` and `agent-hub mcp` stdio bridge) so Claude Code, `agy`, and Gemini CLI can delegate long-horizon goals directly to Agent Hub. |
| **Permission-Gated Capability Installer** | When a Goal requires a missing capability (e.g., **Web Search Agent**, **Research Analyst Subagent**, **Security Auditor Skill**, a vetted CLI tool, or an external **`github_repo`** capability discovered via GitHub search), the Planner asks explicit permission to install/clone & register it before executing (with Trust Scorecard, `policy.yaml` domain/unvetted checks, typed supply-chain confirmation for unvetted packages, and isolated per-tool venvs). |
| **Unified Execution Engine** | Runs **Standalone CLI Engines** (auto-detected, configured via `agent-hub.yaml`, or added zero-YAML via **+ Register Local CLI**), **Custom Local CLIs**, and **Auto-detected Coding Agent CLIs** (`agy`, `gemini`, `claude`, `codex`, `opencode`) for any `skill`, `subagent`, `instruction` (`AGENTS.md`), or freeform prompt against any target repo. |
| **Run Any CLI as an Agent (Model-Agnostic)** | Toggle any CLI Engine or ad-hoc local binary (`ruff`, `pytest`, `eslint`, `trivy`, `repo-linter`) from **Direct CLI** to **Run as Agent (Goal-Driven)**: auto-probes `--help`, enforces strict single-CLI discrete `argv` (with optional companion CLI allowlist), and runs with **any available brain**—Anthropic, OpenAI, Gemini, OpenRouter, Ollama/OpenAI-compatible endpoints, or installed Coding CLIs—inside `Safe Sandbox`. |
| **Multi-Turn Context & User Input** | Captures each coding CLI's native conversation/session ID (`agy --conversation`, `claude --resume`, `gemini --resume`, with transcript context-carry fallback), pauses in `awaiting_input` when the agent asks questions or finishes a turn, and lets you reply inline while preserving full LLM context, isolated worktree state, and artifacts across turns. |
| **Git Worktree Isolation** | Mutating runs execute in isolated Git worktrees (`agent-hub/<run-id>`) with ephemeral skill staging excluded cleanly from diffs, a built-in unified diff viewer, and 1-click **Apply to Target Repo** or **Discard Worktree**. |
| **4-Tier OS & MicroVM Sandbox** | Test untrusted or new agents safely across Linux, macOS, containers, and MicroVMs with 4 security profiles (**Safe Sandbox**, **Air-Gapped**, **Monitored**, **Unrestricted**) and selectable backends: Linux `bwrap --unshare-net` + **cBPF `seccomp` syscall filter** + UDS allowlist proxy + **Scoped `xdg-dbus-proxy` (`org.freedesktop.secrets` ONLY) keyring auth exception for all LLM calls in `safe_sandbox`** (host session bus & `systemd1` remain isolated) + **Synchronous FIFO+`inotify` Honeypot Canary `SIGKILL` traps** + **Zero-Key HTTP-to-HTTPS LLM Gateway** (real API keys never enter sandbox memory), **macOS Seatbelt (`sandbox-exec`)**, **Docker/Podman** containers, and **Tier-4 MicroVMs** (zero-sudo **rootless gVisor KVM Sentry**, **gVisor Systrap**, **Firecracker KVM**, **Kata Containers**, or **macOS Lima**, fail-closed if explicitly requested without VM assets). |
| **Security Lab, Quarantine, Playbooks & A/B Arena** | Dedicated **Security Lab** (`#/security`) featuring an **Agent Quarantine Lab** (hardened zero-hook Git clone + static supply-chain/prompt-injection/stealth-Unicode Trust Scorecard + 1-click **Safe Probe**), **Side-by-Side Multi-Agent A/B Arena** (compare 2–4 agents in parallel isolated worktrees with 1-click **Pick & Apply Diff**), **1-Click Security Playbooks & Ephemeral Git URL Audits** (clone → scan → Ed25519 signed report → wipe), **Slack/Discord/Webhook Security Alerts**, **Unified SARIF 2.1.0 Findings Hub** (deduplicated triage + 1-click **Fix & Verify** Goals), and a **22-item vetted Security Arsenal** (Semgrep, Gitleaks, Trivy, OSV-Scanner, Bandit, Checkov, pip-audit, Promptfoo, MCP/Skill Auditor, 6 Security Subagents & 7 Security Skills). |
| **OS Interactions & Data-Shared Provenance** | Every run captures kernel syscall telemetry (`strace`: processes, file reads/writes/deletes, chmod, socket connects) plus allowlist proxy egress into the **OS Interactions** tab, and builds a **Data Shared** provenance ledger showing exact prompts/SHA-256, RO/RW mounts, exposed vs. withheld host env vars, files read, mutations, artifacts, and outbound hosts—exportable as Markdown Audit Reports (`.md`) and JSON ledgers. |
| **Activity & Chat + Live Diagnostics + PTY** | Streams real-time `stream-json` events into a structured **Activity & Chat** timeline (collapsible tool calls, outputs, errors, token usage, cost) alongside a line-numbered, error-highlighted, filterable, downloadable **Raw Log** (`.log`) with Failure Diagnostic Banners—plus an embedded **`xterm.js` PTY** terminal for interactive TUIs. |
| **Cron Scheduler & OS Autostart** | Schedule any CLI engine, skill, or subagent on recurring 5-field cron schedules (`0 9 * * 1-5`, `*/15 * * * *`, `@daily`, `@weekly`) with Pause/Resume and **Run Now**, plus 1-command OS startup service installation (`systemd --user` on Linux / `launchd` on macOS). |
| **Local-First Security & Telemetry** | Loopback-only (`127.0.0.1`), `Host`/`Origin`/CSRF checks, strict path confinement, discrete `argv` execution (zero `sh -c`), mode-`0600` `.env` profiles (keys-only in UI, never persisted in SQLite), automatic log secret redaction, and optional **Langfuse** trace deep-linking. |
| **Unified Capability Library, GitHub Skill Search & Agent Bundles** | One searchable **Library** (`#/library`) unifying `SKILL.md` skills, subagents, CLI engines, and repo instructions (with category & scope filters plus `#/skills`, `#/agents`, `#/engines` deep-links). Includes built-in **Search GitHub Skills** to find skill/agent repositories on GitHub, inspect short summaries, `README.md`, Zero-Trust Trust Scorecards, and discovered `SKILL.md` trees, 1-click import native multi-file skills or synthesize ready-to-use `SKILL.md` / Subagents from any repository's README, or run **hardened GitHub Repo Clone & Build** (`POST /api/github/skills/clone` into `<data_dir>/repos` as linked Skills, Subagents, or stdio MCP servers with frontmatter `local_repo_path` / `mcp_server_id` auto-wiring into sandboxed runs). Compose any **Agent Brain + 1..N Skills + Sandbox Profile + Immutable Mandate** into 1-click reusable **Agent Bundles** (`#/bundles`, with starter presets and cron schedule binding). |
| **5-Phase Self-Learning Engine & Learning Lab (`#/learning`)** | Closed-loop self-improvement (`src/agent_hub/learning/`): **Scoped Playbook Memory** (`global`/`repo`/`skill`/`bundle`) with Markdown mirrors, **Poison Guard** prompt-injection screening, **ARTEX Context Pack** compiler, deterministic 7-check **Eval Suites**, **GEPA Pareto Evolution** with Ed25519-signed 1-click rollback, **UCB1 Contextual Bandit Routing** with `$0` local Ollama parity promotion, negative-lift pruning, **Auto-Skill Synthesis**, security self-hardening Gauntlet probes, and the **19-tool / 3-resource MCP Shared Graph**. |
| **Deterministic Inventory Tagging & CycloneDX SBOM** | Automatic stack/framework/surface tagging (`inventory_tagger.py`, `routers/inventory.py`) across `pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `Dockerfile`, and workflows—generating PURL SBOM components (`GET /api/inventory/sbom`) and supporting custom repo/asset tags. |
| **Human Attention Inbox & Immutable Mandates** | Top-level **Attention Inbox** (`#/inbox`) is the single human decision control plane—consolidating Mandate violations, Canary `SIGKILL`s, MCP Rug-Pull blocks (with inline schema diff & Re-Pin), Critical/High SARIF alerts, coalesced Router Mandate Tickets, Goal/Install approval gates, multi-turn replies, and verified diffs by **Goal Campaign** and **Category** (with batch triage actions) so noisy tasks never flood your queue. Every run and Goal Worker can carry a SHA-256 **Immutable Execution Mandate** compiled into kernel read-only mounts (`--ro-bind` / `EROFS` across all 4 sandbox tiers), inline write-glob guards, egress domain caps, post-turn compliance gates blocking `apply_worktree` on violations, and Ed25519 Signed Audit Bundles. |
| **Event Router, PR Subscriptions & MCP Rug-Pull Guard** | Dedicated automation & routing plumbing (`#/router`): zero-tool **Routing Rules & Consolidated Event Telemetry** watch local Git commits, SARIF regressions, and inbound PR/CI events, silently suppress noise, roll up bursty event streams by Goal/Repo, and coalesce repeated triggers into single SHA-256 Mandate Tickets escalated to Attention Inbox; **Pass-Through PR Thread Subscriptions** route follow-up PR comments/CI failures directly to the owning worktree worker without waking the Router; and the **Runtime MCP Tool-Poisoning Guard** pins SHA-256 tool manifests and hard-blocks mutated schemas (`HTTP 403`) before `tools/call` executes. |
| **Policy-as-Code & Signed Audit Bundles** | Enforce declarative `~/.config/agent-hub/policy.yaml` rules at runtime (block `unrestricted` profile, forbidden egress domains, unvetted installs, adaptive auto-approve, and monthly USD caps) and export tamper-evident Ed25519-signed JSON Audit Bundles (`GET /api/runs/{id}/audit-bundle`, `GET /api/goals/{id}/audit-bundle`, `POST /api/audit-bundle/verify`). |
| **USD Cost, Local-Model Savings & 1-Click Worktree PRs** | Track actual/estimated USD spend and **dollars saved via local Ollama models** across repos, goals, and brains with CSV export (`GET /api/analytics/costs/export.csv`), offline Ed25519 license activation (`AHPRO-...`), and **1-Click Worktree → GitHub/GitLab Pull Requests** embedding an auto-generated Security & Provenance Scorecard. |

---

## Architecture

```mermaid
flowchart LR
    UI["React 18 + Vite + Tailwind + xterm.js SPA"] <-->|"HTTP / WebSocket (127.0.0.1)"| API["FastAPI Daemon (server.py + 10 Routers · 217 Routes)"]
    MCPExt["External MCP Clients (POST /api/mcp & stdio)"] <-->|"19 Tools + 3 Resources"| API
    API --> Scanner["Scanner, Inventory Tagger & CycloneDX SBOM"]
    API --> Linker["Cross-Repo Linker & GitHub Skill Importer"]
    API --> Runner["Goal & Run Orchestrator + Playbooks + 4-Tier Sandbox + Mandates"]
    API --> Security["Security Lab, Event Router & MCP Rug-Pull Guard"]
    API --> Learning["5-Phase Self-Learning Engine & Context Pack"]
    API --> CP["Always-On Control Plane (Conductor + LLM Quota Governor + Upgrade Reasoning Gate)"]
    API --> DB["SQLite (33 Tables, v9 Migrations)"]
    Scanner & Linker --> FS["Local Filesystem (Source of Truth)"]
    Runner --> Redactor["Env Profiles (0600) & Secret Redactor"]
    Runner -.->|"Session Trace URL"| Langfuse["Optional Local Langfuse"]
```

For full design decisions, data schemas, and API contracts, see **[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)**.

---

## Quickstart

### Option A: Zero-Node 1-Command Launch (`uvx` / `pipx` / Wheel)

Published wheels bundle the pre-built React UI inside `agent_hub/_web_dist/` — no Node.js required:

```bash
# Run directly with uvx (Python 3.12+)
uvx agent-hub-local serve --root /path/to/your/projects

# Or install globally with pipx / uv tool
uv tool install agent-hub-local
agent-hub doctor --root /path/to/your/projects
agent-hub serve --root /path/to/your/projects
# Open http://127.0.0.1:8765
```

Or on macOS / Linux with **Homebrew** (`Formula/agent-hub.rb`):

```bash
brew tap-new --no-git local/agenthub && curl -fsSL https://raw.githubusercontent.com/YeshwanthUdayshankar/agent-hub/main/Formula/agent-hub.rb -o "$(brew --repository local/agenthub)/Formula/agent-hub.rb"
brew install local/agenthub/agent-hub
# (Or `brew tap yeshwanthudayshankar/tap && brew install agent-hub` once the standalone tap repo is mirrored)
```

### Option B: Docker (Loopback-Bound)

```bash
docker build -t agent-hub .
docker run --rm -p 127.0.0.1:8765:8765 \
  -v /path/to/your/projects:/workspace \
  -v agent-hub-data:/data \
  agent-hub
# Open http://127.0.0.1:8765
```

### Option C: From Source (Development)

#### Prerequisites
- Python **3.12+** and [`uv`](https://docs.astral.sh/uv/)
- Node.js **20+** and `npm` (only needed when developing or building the frontend UI)
- `git`

```bash
git clone https://github.com/YeshwanthUdayshankar/agent-hub.git
cd agent-hub

# Install Python backend + dev tools
uv sync --extra dev

# Build the React/Vite UI (served directly by FastAPI)
cd web && npm install && npm run build && cd ..

# Verify environment, detected CLIs, and OS sandbox backend
uv run agent-hub doctor --root /path/to/your/projects

# Start the Control Plane UI
uv run agent-hub serve --root /path/to/your/projects
# Open http://127.0.0.1:8765
```

> **Building a self-contained wheel locally:** run `uv run python scripts/build_release.py` to build `web/dist`, bundle it into `dist/agent_hub_local-*.whl`, and verify the wheel archive.
>
> **Development mode (UI hot reload):** run FastAPI on `:8765` (`uv run agent-hub serve --root ...`) and `cd web && npm run dev` on `:5173`.

### Cross-Platform OS Sandbox Support

| Platform | Default `Safe Sandbox` / `Air-Gapped` Backend | Enforced Protections |
|---|---|---|
| **Linux** | **`bwrap` (Bubblewrap)** + `strace` | RO OS mounts, empty `--tmpfs $HOME`, `--unshare-net` + UDS domain-allowlist proxy, kernel syscall audit. |
| **macOS** | **`sandbox-exec` (Apple Seatbelt)** | Global `(deny file-write*)` outside worktree/artifacts/tmp, blocks `~/.ssh`/`~/.aws`/`~/.gnupg`/`Library/Keychains`/browsers, `(deny network*)` for Air-Gapped or loopback proxy lock for Safe Sandbox. |
| **Windows / Container Hosts** | **`docker` / `podman`** *(opt-in via `AGENT_HUB_SANDBOX_IMAGE=<image>`)* | `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--network=none` (Air-Gapped) or allowlist proxy, scoped RO/RW volume binds. |
| **Fallback (Any OS)** | **`host-monitored`** | Isolated Git worktree, scrubbed environment, ephemeral `HOME`, loopback domain-allowlist proxy, and Data-Shared provenance ledger. |

---

## CLI Reference

Both `agent-hub` and `agent-hub-local` console entrypoints expose the same CLI:

| Command | Description |
|---|---|
| `agent-hub serve --root <dir>` | Start the web UI and API server on `127.0.0.1:8765`. Repeatable `--root`, plus `--registry-dir`, `--host`, `--port`, `--no-global`, `--no-watch`, `--config`. |
| `agent-hub scan --root <dir> [--json]` | Run a one-shot discovery scan and print a summary or full JSON inventory. |
| `agent-hub doctor --root <dir> [--json]` | Print config/data paths, auto-detected coding agent CLIs, Langfuse reachability, OS startup service status, and sandbox capabilities (or full JSON output). |
| `agent-hub mcp [--url http://127.0.0.1:8765/api/mcp]` | Run Agent Hub as a stdio MCP server (exposing 19 tools and 3 resources for Claude Code, `agy`, Gemini CLI, Cursor, and Hermes). |
| `agent-hub service install --root <dir>` | Install and enable Agent Hub to start automatically on OS startup (`systemd --user` on Linux, `launchd` on macOS). |
| `agent-hub service status \| uninstall \| print` | Inspect service status, remove the autostart unit, or print the generated unit file without installing. |

### Running Automatically on OS Startup

To keep Agent Hub (and its built-in cron scheduler) running automatically whenever your machine boots:

```bash
# Linux (systemd --user) or macOS (launchd LaunchAgent)
uv run agent-hub service install --root /path/to/your/projects

# Verify it is enabled and running
uv run agent-hub service status

# Linux: optional — start at boot even before desktop/SSH login
sudo loginctl enable-linger "$USER"

# Remove autostart service
uv run agent-hub service uninstall
```

### Configuration File (`~/.config/agent-hub/config.yaml`)

All paths are config- or CLI-driven (zero hardcoded workspace paths):

```yaml
roots:
  - /path/to/your/projects
include_global_dirs: true
ignore_globs:
  - "**/bundles/**"
  - "**/external/**"
host: 127.0.0.1
port: 8765
max_concurrent_runs: 4
langfuse_base_url: http://127.0.0.1:3000
watch_filesystem: true
```

*(Note on Linux `inotify`: Agent Hub watches only targeted repo/agent/skill directories rather than recursing into `.venv` or `node_modules`. If your host's `fs.inotify.max_user_watches` limit is already saturated by other tools, Agent Hub logs a warning and degrades gracefully—use the UI **Rescan** button or run `sudo sysctl -w fs.inotify.max_user_watches=524288`.)*

---

## Registering Standalone CLI Engines

Standalone CLI engines are discovered automatically **and** can be customized with manifests (highest precedence wins):
1. **Zero-config auto-detection (automatic on every scan):** Agent Hub inspects `pyproject.toml` (`[project.scripts]` / `[tool.poetry.scripts]`) and `package.json` (`"bin"`), probes `--help` safely to detect subcommands, auto-wires `--out {{run.artifact_dir}}` when supported, and automatically enables **Interactive PTY** mode for TUI subcommands.
2. **Repo-local override:** add `agent-hub.yaml` to the root of an engine repo for custom typed dropdowns/inputs.
3. **Central registry override (non-invasive):** drop `*.yaml` manifests into `~/.config/agent-hub/engines/` without modifying existing repos.

See **[docs/MANIFEST_SPEC.md](docs/MANIFEST_SPEC.md)** and ready-to-adapt examples in **[examples/engines/](examples/engines/)**:
- [generic-security-scanner.yaml](examples/engines/generic-security-scanner.yaml) — headless streaming security scanner with SARIF/Markdown/patch artifacts.
- [interactive-hitl-engine.yaml](examples/engines/interactive-hitl-engine.yaml) — multi-action triage engine pairing a streaming scan with an interactive `xterm.js` PTY human-in-the-loop review TUI.

---

## Secrets & Environment Profiles

Place mode-`0600` `.env` files inside `~/.config/agent-hub/env-profiles/<profile-name>.env`:
- The UI exposes only profile names and variable **keys** (never secret values).
- Secret values are **never** written to SQLite.
- All loaded secret values and common token formats (`sk-...`, `ghp_...`, `AKIA...`, `Bearer ...`) are scrubbed to `[REDACTED]` in both live WebSocket streams and persisted run logs.

---

## Testing & Verification

### Canonical 6-Layer Verification Gate (`scripts/verify_all.sh`)
```bash
# Fast inner-loop gate (L1 ruff + tsc, L2 full pytest suite)
./scripts/verify_all.sh --quick

# Full 6-layer pre-PR / release gate (L1-L6: static/types, pytest, OS sandbox & security,
# React build + 24-flow Playwright E2E, self-contained wheel boot probe, checkout & licensing)
./scripts/verify_all.sh
```

### Backend Unit & Integration Tests (pytest + ruff)
```bash
uv run ruff check src tests
uv run pytest -v
```

### Frontend Typecheck & Production Build
```bash
cd web && npm run build
```

### Automated End-to-End UI Tests (Headless Chrome via Playwright)
Runs all **24 end-to-end user journeys** against an isolated temporary workspace (dashboard, repos, skills inline edit, cross-repo attach, search, new repo bootstrap, CLI engine stream + secret redaction + artifacts + worktree diff/apply/discard, interactive `xterm.js` PTY keyboard input, Agent Bundles + cron scheduler CRUD + Run Now, interactive relationship map, settings + OS service status, multi-turn cross-repo skill session with native context resume & inline user input, failed run diagnostics, multi-folder setup, Safe Sandbox OS audit + Data Shared, CLI-as-Agent, Goal Orchestrator multi-phase continuation, Permission-Gated Capability Install, Security Lab [Quarantine, Snippet Auditor, Skill A/B Ablation, Playbooks, SARIF, Arsenal], Composable Agent Bundles with Kernel RO Mandates, Event Router + PR Subscriptions + MCP Rug-Pull Guard, consolidated Attention Inbox, Learning Lab + Evolution Proposals + multi-viewport overflow audit, and GitHub Skill & Agent Repo Search/Preview/Import) and asserts **0 uncaught page errors, 0 console errors, and 0 failed HTTP requests**:

```bash
cd web
npm run test:ui

# Optionally regenerate docs/screenshots/:
CAPTURE_SCREENSHOTS_DIR=../docs/screenshots npm run test:ui
```

---

## Documentation Index

- **[Complete Product & Technical Learning Guide (`docs/learning/`)](docs/learning/README.md)** — Structured 8-chapter handbook covering the full product model, backend architecture & 27-table SQLite schema (6 migrations), Execution Engine & ARTEX Goal Orchestrator, 4-Tier Sandboxing & Governance, 5-Phase Self-Learning Engine, Event Router & Automation, all 14 UI Journeys, and Developer/Ops Operations.
- **[docs/ARCHITECTURE_AND_CAPABILITIES.md](docs/ARCHITECTURE_AND_CAPABILITIES.md)** — Complete architecture diagram, module map, security invariants, and full API reference.
- **[docs/SELF_LEARNING_ARCHITECTURE.md](docs/SELF_LEARNING_ARCHITECTURE.md)** — Implementation status & design spec for Phases 1–5 (Scoped Playbook Memory, GEPA Pareto Evolution, Contextual Bandit Routing, Auto-Skill Synthesis & Learning Lab UI).
- **[docs/SUPER_AGENT_ARCHITECTURE.md](docs/SUPER_AGENT_ARCHITECTURE.md)** — Next-level Super-Agent design (DeepSeek Router–Worker synthesis, 5-layer agent vs. skill analysis, and 3-level evolution roadmap).
- **[docs/ROADMAP_AND_PENDING.md](docs/ROADMAP_AND_PENDING.md)** — v0.2.0 launch checklist, optional host/UI refinements, and deferred Team/Enterprise roadmap.
- **[docs/MONETIZATION_AND_SELF_HOSTING.md](docs/MONETIZATION_AND_SELF_HOSTING.md)** — Self-contained wheel/Docker release guide, offline Ed25519 licensing, checkout webhook setup, Policy-as-Code reference, and Signed Audit Bundle verification.
- **[docs/USER_JOURNEY.md](docs/USER_JOURNEY.md)** — Full visual walkthrough with screenshots of every UI flow.
- **[Dedicated Input & Output User Journeys (`docs/journeys/`)](docs/journeys/README.md):**
  - [01 — Cross-Repo Multi-Turn Skill & Context Continuity](docs/journeys/01-cross-repo-multi-turn-skill.md)
  - [02 — CLI Engine Parameters, Secret Redaction, Templates & Cron Schedules](docs/journeys/02-cli-engine-templates-and-schedules.md)
  - [03 — Failed Run Diagnostics, Stderr Highlighting & Error Filtering](docs/journeys/03-failed-run-error-diagnostics.md)
  - [04 — Cross-Repo Skill Sharing, Relationship Map & Interactive PTY](docs/journeys/04-cross-repo-sharing-and-interactive-pty.md)
  - [05 — Zero-Trust Agent Quarantine Lab, Snippet Auditor & Safe Probe](docs/journeys/05-agent-quarantine-lab-and-safe-probe.md)
  - [06 — Side-by-Side Multi-Agent A/B Arena](docs/journeys/06-multi-agent-ab-arena.md)
  - [07 — 1-Click Security Playbooks, Ephemeral Git URL Audit & Webhook Alerts](docs/journeys/07-security-playbooks-ephemeral-audit-and-alerts.md)
  - [08 — Unified SARIF 2.1.0 Findings Hub & 22-Item Security Arsenal](docs/journeys/08-sarif-findings-hub-and-security-arsenal.md)
  - [09 — Goal Orchestrator, Formatted Report & Ed25519 Signed Audit](docs/journeys/09-goal-orchestrator-report-and-signed-audit.md)
  - [10 — Control Plane Overview, Tier-4 MicroVM Run Modal & Policy-as-Code](docs/journeys/10-isolation-tiers-policy-as-code-and-control-plane.md)
  - [11 — Unified Human Attention Inbox & Kernel-Enforced Immutable Mandates](docs/journeys/11-attention-inbox-and-immutable-mandates.md)
  - [12 — Live Sandbox Self-Test, Red-Team Gauntlet & Skill A/B Ablation](docs/journeys/12-sandbox-selftest-gauntlet-and-skill-ablation.md)
  - [13 — Event Router, Pass-Through PR Subscriptions & MCP Rug-Pull Guard](docs/journeys/13-event-router-pr-subscriptions-and-mcp-guard.md)
  - [14 — Learning Lab, Evolution Proposals & Shared Context Pack](docs/journeys/14-learning-lab-evolution-and-context-pack.md)
  - [15 — Continuous Asset Tagging, CycloneDX SBOM & Threat Watchtower](docs/journeys/15-asset-tagging-sbom-and-threat-watchtower.md)
  - [16 — GitHub Skill Search, Pinned Goal Playbooks & Hardened Goal Verifier](docs/journeys/16-github-skills-goal-playbooks-and-hardened-verifier.md)
  - [17 — Always-On Control Plane, LLM Quota Governor & 4-Criterion Upgrade Gate](docs/journeys/17-always-on-control-plane-quota-governor-and-upgrade-gate.md)
- **[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)** — Complete functional, non-functional, security, and API specification.
- **[docs/MANIFEST_SPEC.md](docs/MANIFEST_SPEC.md)** — `agent-hub.yaml` schema and template variable reference.

## License

[MIT](LICENSE)
