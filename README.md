# Agent Hub

**A local-first, sandboxed goal runner that drives the AI agents, CLI tools, `SKILL.md` skills, and MCP servers you already have—with reviewable plans, human permission gates, durable checkpoints, and full audit trails.**

![Agent Hub Overview](docs/screenshots/01-overview.png)

> **Want a full visual walkthrough?** See the **[End-to-End User Journey with Screenshots](docs/USER_JOURNEY.md)** covering every screen from Goal planning & approval to isolated Git worktree diffs, OS sandboxing, and interactive browser PTY terminals.

---

## Why Agent Hub?

When you build across multiple repositories, AI assets scatter quickly:
- Reusable skills (`SKILL.md`) live inside `.agents/skills/`, `.claude/skills/`, `skills/`, or standalone skill-pack repos.
- Subagents (`.claude/agents/*.md`, `.agents/agents/*.md`) and instructions (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`) get copy-pasted and drift out of sync.
- Standalone multi-agent CLI engines (security scanners, triage engines, code-repair harnesses) have to be invoked manually from different virtual environments and terminals.

**Agent Hub** unifies all of them in a single local web UI while keeping **your filesystem as the single source of truth** (zero cloud lock-in, zero secrets in SQLite).

---

## Key Capabilities

| Area | What Agent Hub Does |
|---|---|
| **Multi-Format Discovery** | Scans any number of configured workspace roots plus global agent folders (`~/.agents`, `~/.claude`, `~/.gemini`). Auto-indexes Git repos, `SKILL.md` skills, Markdown subagents, `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`, and CLI engine manifests while skipping `.git`, `.venv`, `node_modules`, build artifacts, and configurable ignore globs. |
| **Interactive Relationship Map** | Visual 3-column SVG dependency graph connecting **Schedules & Coding CLIs** → **Skills, Subagents & CLI Engines** → **Repositories**, showing ownership, symlink/copy sharing, scheduled runs, and click-to-trace inspection. |
| **Cross-Repo Sharing & Drift Sync** | Attach any skill or subagent from Repo A to Repo B (or globally) via **Symlink** (live sync), **Copy / Pin** (portable snapshot with SHA-256 drift detection and 1-click **Sync**), or **Ephemeral run-time attach** (zero repo mutation). |
| **New Repo Bootstrapping** | Guided wizard to initialize a new repository (`python-uv`, `node-ts`, `go`, `empty`) with `git init`, `AGENTS.md`, and pre-wired skills/subagents. |
| **Goal Orchestrator (ARTEX-Style Autonomy)** | Dedicated **Goals** tab for high-level objectives across all discovered Agents, CLI Engines, Skills, and MCP tools: a zero-tool **Strategist Planner** builds a reviewable Intent DAG with acceptance criteria and pauses for your permission (**Plan → Approve → Execute**), runs isolated sandboxed **Workers** + **Verifier** checks backed by SQLite **Dual-Graph Memory**, **Token/Time Budgets**, **Durable Auto-Resume**, **Workspace Knowledge Store**, **Saved Phase Checkpoints & Follow-Up Continuation**, and **`ModelPool` automatic 429/quota failover**. |
| **MCP Consumer & Producer** | Register external stdio or HTTP **MCP servers** (sandboxed via `bwrap` for stdio) so their tools join the Planner's capability pool, AND expose Agent Hub itself as an **MCP Server** (`POST /api/mcp` and `agent-hub mcp` stdio bridge) so Claude Code, `agy`, and Gemini CLI can delegate long-horizon goals directly to Agent Hub. |
| **Permission-Gated Capability Installer** | When a Goal requires a missing capability (e.g., **Web Search Agent**, **Research Analyst Subagent**, **Security Auditor Skill**, or a vetted CLI tool), the Planner asks explicit permission to install & register it before executing (with supply-chain typed confirmation for unvetted packages and isolated per-tool venvs). |
| **Unified Execution Engine** | Runs **Standalone CLI Engines** (auto-detected, configured via `agent-hub.yaml`, or added zero-YAML via **+ Register Local CLI**), **Custom Local CLIs**, and **Auto-detected Coding Agent CLIs** (`agy`, `gemini`, `claude`, `codex`, `opencode`) for any `skill`, `subagent`, `instruction` (`AGENTS.md`), or freeform prompt against any target repo. |
| **Run Any CLI as an Agent (Model-Agnostic)** | Toggle any CLI Engine or ad-hoc local binary (`ruff`, `pytest`, `eslint`, `trivy`, `repo-linter`) from **Direct CLI** to **Run as Agent (Goal-Driven)**: auto-probes `--help`, enforces strict single-CLI discrete `argv` (with optional companion CLI allowlist), and runs with **any available brain**—Anthropic, OpenAI, Gemini, OpenRouter, Ollama/OpenAI-compatible endpoints, or installed Coding CLIs—inside `Safe Sandbox`. |
| **Multi-Turn Context & User Input** | Captures each coding CLI's native conversation/session ID (`agy --conversation`, `claude --resume`, `gemini --resume`, with transcript context-carry fallback), pauses in `awaiting_input` when the agent asks questions or finishes a turn, and lets you reply inline while preserving full LLM context, isolated worktree state, and artifacts across turns. |
| **Git Worktree Isolation** | Mutating runs execute in isolated Git worktrees (`agent-hub/<run-id>`) with ephemeral skill staging excluded cleanly from diffs, a built-in unified diff viewer, and 1-click **Apply to Target Repo** or **Discard Worktree**. |
| **OS Sandbox & Zero-Trust Testing** | Test untrusted or new agents safely with 4 selectable security profiles: **Safe Sandbox** (Linux `bwrap --unshare-net` + UDS domain-allowlist proxy + empty `--tmpfs $HOME` hiding `~/.ssh`/`~/.aws`/`~/.gnupg` + scrubbed env + isolated worktree), **Air-Gapped** (zero network), **Monitored** (host runtime + worktree + proxy + syscall audit), and **Unrestricted**. |
| **OS Interactions & Data-Shared Provenance** | Every run captures kernel syscall telemetry (`strace`: processes, file reads/writes/deletes, chmod, socket connects) plus allowlist proxy egress into the **OS Interactions** tab, and builds a **Data Shared** provenance ledger showing exact prompts/SHA-256, RO/RW mounts, exposed vs. withheld host env vars, files read, mutations, artifacts, and outbound hosts—exportable as Markdown Audit Reports (`.md`) and JSON ledgers. |
| **Activity & Chat + Live Diagnostics + PTY** | Streams real-time `stream-json` events into a structured **Activity & Chat** timeline (collapsible tool calls, outputs, errors, token usage, cost) alongside a line-numbered, error-highlighted, filterable, downloadable **Raw Log** (`.log`) with Failure Diagnostic Banners—plus an embedded **`xterm.js` PTY** terminal for interactive TUIs. |
| **Cron Scheduler & OS Autostart** | Schedule any CLI engine, skill, or subagent on recurring 5-field cron schedules (`0 9 * * 1-5`, `*/15 * * * *`, `@daily`, `@weekly`) with Pause/Resume and **Run Now**, plus 1-command OS startup service installation (`systemd --user` on Linux / `launchd` on macOS). |
| **Local-First Security & Telemetry** | Loopback-only (`127.0.0.1`), `Host`/`Origin`/CSRF checks, strict path confinement, discrete `argv` execution (zero `sh -c`), mode-`0600` `.env` profiles (keys-only in UI, never persisted in SQLite), automatic log secret redaction, and optional **Langfuse** trace deep-linking. |

---

## Architecture

```mermaid
flowchart LR
    UI["React + Vite + Tailwind + xterm.js SPA"] <-->|"HTTP / WebSocket (127.0.0.1)"| API["FastAPI Daemon (Python 3.12+)"]
    API --> Scanner["Multi-Format Scanner & Targeted Watcher"]
    API --> Linker["Cross-Repo Linker (Symlink / Copy / Drift / Bootstrap)"]
    API --> Runner["Run Orchestrator (CLI Engines / Coding CLIs / Worktrees / PTY)"]
    API --> DB["SQLite Rebuildable Index & Run Ledger"]
    Scanner & Linker --> FS["Local Filesystem (Source of Truth)"]
    Runner --> Redactor["Env Profiles & Secret Redactor"]
    Runner -.->|"Session Trace URL"| Langfuse["Optional Local Langfuse"]
```

For full design decisions, data schemas, and API contracts, see **[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)**.

---

## Quickstart

### Prerequisites
- Python **3.12+** and [`uv`](https://docs.astral.sh/uv/)
- Node.js **20+** and `npm` (only needed to build the frontend UI)
- `git`

### 1. Install backend & build the frontend

```bash
git clone https://github.com/YeshwanthUdayshankar/agent-hub.git
cd agent-hub

# Install Python backend + dev tools
uv sync --extra dev

# Build the React/Vite UI (served directly by FastAPI)
cd web && npm install && npm run build && cd ..
```

### 2. Verify environment & scan your workspace

```bash
uv run agent-hub doctor --root /path/to/your/projects
uv run agent-hub scan --root /path/to/your/projects
```

### 3. Start the Control Plane UI

```bash
uv run agent-hub serve --root /path/to/your/projects
# Open http://127.0.0.1:8765
```

> **Development mode (UI hot reload):** run FastAPI on `:8765` (`uv run agent-hub serve --root ...`) and `cd web && npm run dev` on `:5173`.

---

## CLI Reference

| Command | Description |
|---|---|
| `agent-hub serve --root <dir>` | Start the web UI and API server on `127.0.0.1:8765`. Repeatable `--root`, plus `--registry-dir`, `--host`, `--port`, `--no-global`, `--no-watch`, `--config`. |
| `agent-hub scan --root <dir> [--json]` | Run a one-shot discovery scan and print a summary or full JSON inventory. |
| `agent-hub doctor --root <dir>` | Print config/data paths, auto-detected coding agent CLIs, Langfuse reachability, and OS startup service status. |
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
Runs all 13 end-to-end user journeys against an isolated temporary workspace (dashboard, repos, skills inline edit, cross-repo attach, search, new repo bootstrap, CLI engine stream + secret redaction + artifacts + worktree diff/apply/discard, interactive `xterm.js` PTY keyboard input, templates + cron scheduler CRUD + Run Now, interactive relationship map, settings + OS service status, multi-turn cross-repo skill session with native context resume & inline user input, and failed run error diagnostics/filtering) and asserts **0 uncaught page errors, 0 console errors, and 0 failed HTTP requests**:

```bash
cd web
npm run test:ui

# Optionally regenerate docs/screenshots/:
CAPTURE_SCREENSHOTS_DIR=../docs/screenshots npm run test:ui
```

---

## Documentation Index

- **[docs/USER_JOURNEY.md](docs/USER_JOURNEY.md)** — Full visual walkthrough with screenshots of every UI flow.
- **Dedicated Input & Output User Journeys (`docs/journeys/`):**
  - [01 — Cross-Repo Multi-Turn Skill & Context Continuity](docs/journeys/01-cross-repo-multi-turn-skill.md)
  - [02 — CLI Engine Parameters, Secret Redaction, Templates & Cron Schedules](docs/journeys/02-cli-engine-templates-and-schedules.md)
  - [03 — Failed Run Diagnostics, Stderr Highlighting & Error Filtering](docs/journeys/03-failed-run-error-diagnostics.md)
  - [04 — Cross-Repo Skill Sharing, Relationship Map & Interactive PTY](docs/journeys/04-cross-repo-sharing-and-interactive-pty.md)
- **[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)** — Complete functional, non-functional, security, and API specification.
- **[docs/MANIFEST_SPEC.md](docs/MANIFEST_SPEC.md)** — `agent-hub.yaml` schema and template variable reference.

## License

[MIT](LICENSE)
