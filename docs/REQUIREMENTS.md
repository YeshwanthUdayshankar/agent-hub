# Agent & Skill Control Plane — Requirements & Architecture Specification

> [!NOTE]
> **Package / CLI:** `agent-hub` (`agent-hub-local` v0.2.0 on PyPI).
> **Architecture Scope:** Foundational local-first web application specification (zero hardcoded personal paths; fully configurable via CLI flags and config files). For the complete v0.2.0+ implemented subsystem reference (Always-On Control Plane & LLM Quota Governor, Goal Orchestrator & Playbooks, 4-Tier OS/MicroVM Sandboxing, 5-Phase Self-Learning Engine, Security Lab, Event Router, and all 217 API routes across 33 SQLite tables), see **[docs/ARCHITECTURE_AND_CAPABILITIES.md](ARCHITECTURE_AND_CAPABILITIES.md)** and **[docs/learning/README.md](learning/README.md)**.

---

## 1. Executive Summary & Locked Design Decisions

Developers working across multiple local repositories accumulate heterogeneous AI assets: portable `SKILL.md` folders, Markdown subagents (`.claude/agents/*.md`), repo instruction files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`), and standalone CLI/multi-agent engines (e.g., security scanners, triage engines, code-repair harnesses). Today, discovering, reusing, and executing those assets across other or newly created repositories requires manual file copying, symlinking, and juggling terminals.

This project builds a **local-first Control Plane UI** where the **filesystem remains the single source of truth** and a lightweight SQLite database indexes assets, link relationships, and run history.

| Decision Area | Locked Choice |
|---|---|
| **Build Strategy** | Purpose-built new open-source repo from scratch (no fork baggage) |
| **v1 Discovery Scope** | Configured workspace roots + global dirs (`~/.agents`, `~/.claude`, `~/.gemini`): `SKILL.md`, Markdown subagents, standalone CLI engines, instruction files (`AGENTS.md` / `CLAUDE.md` / `GEMINI.md`), with smart ignore rules |
| **Cross-Repo Reuse** | Flexible per-action: **Symlink** (default live sync), **Copy/Pin** (with source drift detection), **Ephemeral run-time attach** (zero repo mutation), plus **New Repo Bootstrap** wizard |
| **Execution Adapters** | Pluggable adapter interface supporting **(1) Standalone CLI Engines** (manifest-driven `argv` or zero-YAML auto-detected/registered CLIs), **(2) Auto-detected Coding Agent CLIs** (`agy`, `gemini`, `claude`, `codex`, `opencode`) + **CLI-as-Agent** + direct model APIs, and **(3) Bidirectional MCP** (sandboxed stdio/HTTP consumer + `POST /api/mcp` & `agent-hub mcp` producer + Runtime Rug-Pull Guard) |
| **Isolation Model** | Smart defaults per run: **Git worktree** for mutating coding-agent runs (with diff review + apply/discard); **direct target path** for read-only or self-sandboxed CLI engines; user-overridable per run |
| **Live Execution UX** | **Hybrid viewer**: structured live log stream + artifact/diff inspector by default, plus embedded interactive **PTY terminal (`xterm.js`)** for interactive CLIs and HITL TUIs |
| **Engine Manifests** | **Dual discovery**: optional repo-local `agent-hub.yaml` AND central registry/overrides inside the hub config directory (non-invasive for existing repos) |
| **Tech Stack** | Python 3.12+ (`uv`, FastAPI, `aiosqlite`, stdlib `pty`, `watchdog`) + React / Vite / TypeScript / Tailwind CSS / `xterm.js` (single-command launch serving built static UI) |
| **Secrets & Telemetry** | Inherit shell env + opt-in `.env` loading (source/target repo or named local env profiles; **never stored in SQLite**), log secret redaction, optional Langfuse trace deep-linking |

---

## 2. System Architecture

```mermaid
flowchart TB
    subgraph Browser["Local Browser UI (React + Vite + TS + Tailwind)"]
        Catalog["Catalog & Search View"]
        RepoView["Repo Detail & Cross-Repo Linker"]
        RunnerModal["Universal Run Modal & Typed Forms"]
        LiveView["Hybrid Run Viewer (Log Stream + xterm.js PTY + Diff/Artifacts)"]
        Wizard["New Repo Bootstrap Wizard"]
    end

    subgraph Backend["Local Control Plane Daemon (127.0.0.1 — FastAPI + Python 3.12)"]
        API["REST API + WebSocket Server"]
        Scanner["Filesystem Scanner & Watchdog"]
        Linker["Cross-Repo Linker (Symlink / Copy / Drift / Ephemeral)"]
        Orchestrator["Run Orchestrator & Worktree Manager"]
        Adapters["Pluggable Runner Adapters (CLI Engine / Coding CLI)"]
        Redactor["Env Loader & Secret Redactor"]
        DB["SQLite Index & Run Ledger (Rebuildable Cache)"]
    end

    subgraph LocalFS["Local Filesystem (Source of Truth)"]
        Roots["Configured Workspace Roots"]
        GlobalDirs["Global Agent Dirs (~/.agents, ~/.claude, ~/.gemini)"]
        Registry["Central Engine Registry (~/.config/agent-hub/engines/)"]
        Worktrees["Ephemeral Git Worktrees (.agent-hub/worktrees/)"]
        Artifacts["Run Logs & Artifact Store (~/.local/share/agent-hub/runs/)"]
    end

    Langfuse["Optional Local Langfuse (e.g. localhost:3000)"]

    Browser <-->|"HTTP / WebSocket (127.0.0.1 only)"| API
    API --> Scanner & Linker & Orchestrator & DB
    Scanner --> Roots & GlobalDirs & Registry
    Linker --> Roots & GlobalDirs
    Orchestrator --> Adapters & Redactor & Worktrees & Artifacts
    Orchestrator -.->|"Trace URL metadata"| Langfuse
```

### Core Architectural Invariants
1. **Filesystem is Source of Truth:** Deleting the SQLite database loses only historical run metadata; re-running discovery reconstructs the entire catalog of repos, skills, subagents, instructions, and links losslessly.
2. **Loopback-Only Control Plane:** The HTTP/WebSocket server binds strictly to `127.0.0.1` (default port `8765`) and validates `Origin`/`Host` headers to prevent cross-site localhost command execution (CSRF/DNS-rebinding).
3. **Zero Shell Injection:** All subprocesses launch via `argv` lists (`shell=False`) with strict schema validation on user-supplied inputs.

---

## 3. Functional Requirements

### 3.1 Workspace & Asset Auto-Discovery (`FR-1`)

#### Configuration & Roots
- Configurable via CLI flags (`agent-hub serve --root /path/to/projects`) and config file (`~/.config/agent-hub/config.yaml` or `$AGENT_HUB_CONFIG`).
- Supports multiple workspace roots plus opt-in global directories (`~/.agents`, `~/.claude`, `~/.gemini`), enabled by default when present.
- **Default Ignore Rules:** Automatically skips `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `.next`, `dist`, `build`, `.pytest_cache`, `.claude/worktrees`, plus user-configurable ignore globs (e.g., `**/bundles/**`).
- **Live Sync:** File watcher (`watchdog`) debounces filesystem changes and updates the SQLite index + pushes lightweight invalidation events to connected UIs; manual "Rescan" button also available.

#### Pluggable Asset Detectors (v1)

| Asset Kind | Detection Patterns | Parsed Metadata |
|---|---|---|
| **`repo`** | Direct child directories of configured roots containing `.git` (or marked project dirs) | Name, absolute path, git branch, dirty/clean flag, remote URL, detected stack (Python/Node/Go/Rust/Docker), README excerpt |
| **`skill`** | `SKILL.md` in `.agents/skills/*/`, `.claude/skills/*/`, `skills/*/`, or depth-1 skill packs (`<repo>/<skill-dir>/SKILL.md`) | YAML frontmatter (`name`, `description`, optional tags), body markdown, bundled subdirs (`scripts/`, `references/`, `examples/`), SHA-256 content hash, symlink target (if linked) |
| **`subagent`** | `.claude/agents/*.md`, `.agents/agents/*.md` | YAML frontmatter (`name`, `description`, `tools`, `model`), prompt body, SHA-256 hash, symlink status |
| **`instruction`** | `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` (at repo root or global dirs) | Filename, scope (global vs. repo), line count, preview |
| **`cli-engine`** | Repo-local `agent-hub.yaml` OR central registry entries in `~/.config/agent-hub/engines/*.yaml` (and `<hub-repo>/registry/engines/*.yaml`) | Engine ID, name, description, `cwd`, command template (`argv`), typed input schema, artifact globs, default isolation & PTY mode, HITL flag |

---

### 3.2 Cross-Repo Reuse, Syncing & Drift Management (`FR-2`)

Users can select **any discovered `skill` or `subagent`** and attach it to **one or more target repositories** (or global `~/.agents` / `~/.claude`) using three explicit modes:

1. **Symlink Mode (Default):**
   - Creates a relative or absolute symlink in the target convention directory (user chooses target runtime layout: `.agents/skills/<name>`, `.claude/skills/<name>`, `.claude/agents/<name>.md`, or both).
   - UI clearly badges symlinked assets (`Linked from <source-repo>`) and warns if a symlink target breaks.
2. **Copy / Pin Mode (Portable):**
   - Copies the skill folder or agent file cleanly into the target repo (suitable for public repos that must be self-contained).
   - Records provenance in a lightweight sidecar or hub index (`source_path`, `source_sha256`, `copied_at`).
   - **Drift Detection:** Continuously compares source vs. target SHA-256 hashes and shows `In Sync`, `Source Updated`, or `Locally Modified` badges, with 1-click diff viewer and "Pull update from source" action.
3. **Ephemeral Run-Time Attach (Zero Mutation):**
   - Attaches a skill/subagent from Repo A only for the duration of a single run against Repo B (e.g., via temporary overlay directory inside the run's Git worktree or CLI prompt/context injection flags), leaving Repo B untouched after completion.
4. **Inline Viewer & Editor:**
   - Render Markdown with frontmatter table, inspect bundled scripts/files, edit files in-place with YAML frontmatter validation and pre-save diff confirmation.
   - Safe removal of links/copies (refuses to delete canonical source without explicit confirmation).

---

### 3.3 New Repository Bootstrap Wizard (`FR-3`)

A guided UI modal to initialize a new repository under any configured root:
- **Inputs:** Repo name, parent root folder, optional `git init` + initial commit, starter template (Empty, Python/`uv`, Node/TypeScript, Go).
- **Pre-Wired Assets:** Multi-select existing skills, subagents, and an `AGENTS.md` template to attach immediately (choosing Symlink or Copy per item).
- **Output:** Creates directory safely (rejecting path traversal or existing collisions), initializes git & selected assets, triggers instant catalog refresh, and navigates to the new repo's page.

---

### 3.4 Unified Execution Engine (`FR-4`)

#### Pluggable Runner Adapter Interface
Every execution target resolves through a common `RunnerAdapter` protocol so future adapters (such as v2 **stdio MCP Tool Runner** or **Direct LLM API Runner**) plug in cleanly:

```python
class RunnerAdapter(Protocol):
    id: str
    def detect_availability(self) -> AdapterStatus: ...
    def build_plan(self, request: RunRequest, ctx: RunContext) -> ExecutionPlan: ...
```

#### Built-in Adapter 1: Standalone CLI Engine Adapter
- Driven by `agent-hub.yaml` (repo-local) or central registry YAML (with central overrides taking precedence if configured, or merged by `id`).
- **Manifest Schema:**

```yaml
schema_version: 1
engines:
  - id: vulnbox-remediate
    name: VulnBox Sandboxed Remediate
    description: Sandboxed SAST, CVE reachability, active curl verification, and dual-verified patches
    kind: cli-engine
    cwd: "{{engine_repo}}"           # resolved from manifest location or explicit path
    command:
      - uv
      - run
      - vulnbox
      - remediate
      - "{{inputs.target_repo}}"
      - --backend
      - "{{inputs.backend}}"
      - --out
      - "{{run.artifact_dir}}"
    execution:
      mode: stream                   # stream | pty
      default_isolation: direct      # direct | worktree
      mutates_target: false
      timeout_seconds: 1800
    env:
      load_engine_dotenv: true
      load_target_dotenv: false
    inputs:
      target_repo:
        type: repo                   # repo | path | string | enum | boolean | integer
        label: Target Repository
        required: true
      backend:
        type: enum
        values: [docker, local]
        default: docker
    artifacts:
      - "**/*.md"
      - "**/*.sarif"
      - "**/*.patch"
      - "**/*.json"
```

- Supports multi-action engines (e.g., `psirt-engine scan` in `stream` mode + `psirt-engine review` in `pty` mode for interactive HITL approval).
- UI dynamically renders a typed form from `inputs` (repo picker dropdown, enum selects, booleans, text fields) and shows the exact resolved `argv` preview before launch.

#### Built-in Adapter 2: Auto-Detected Coding Agent CLI Adapter
- Automatically probes `PATH` at startup (and on demand) for installed coding agent CLIs: `agy`, `gemini`, `claude`, `codex`, `opencode`.
- Supports running:
  - A **Markdown Subagent** (`.claude/agents/<name>.md`) against any target repo.
  - A **Skill** (`SKILL.md`) against any target repo with a user prompt.
  - A **Freeform Task** against a target repo with optionally attached ephemeral skills.
- Each CLI driver defines:
  - Headless (`stream`) invocation flags and Interactive (`pty`) invocation flags.
  - How the prompt, system instructions, and ephemeral skills are passed (via CLI flags, staged worktree `.agents/skills/` / `.claude/` overlay, or prompt preamble).
  - Ability for users to customize CLI templates in `~/.config/agent-hub/runners.yaml` so new CLI flags never require a code release.

---

### 3.5 Isolation & Git Worktree Lifecycle (`FR-5`)

| Run Profile | Default Isolation | Behavior |
|---|---|---|
| Mutating Coding Agent CLI run | **`worktree`** | Creates detached/branch worktree at `<data-dir>/worktrees/<run-id>` from target repo's `HEAD`; optional ephemeral skills staged inside worktree without polluting target repo. |
| Read-only or self-sandboxed CLI Engine (`mutates_target: false`) | **`direct`** | Runs directly against target repo path (zero worktree overhead). |
| Non-Git target directory | **`direct`** | Warns user in Run Modal that worktree isolation is unavailable for non-Git folders. |

**Post-Run Worktree Actions (UI):**
- View `git status` and syntax-highlighted unified diff of all changes made in the worktree.
- **Apply Patch to Target Repo:** Applies changes cleanly to the target repo (either as unstaged patch or creates/merges a branch `agent-hub/<run-id>`).
- **Discard Worktree:** Cleans up worktree (`git worktree remove --force`) and temporary branch safely.
- **Keep Worktree:** Preserves worktree for manual inspection or follow-up runs.

---

### 3.6 Hybrid Live Execution Viewer (`FR-6`)

1. **Structured Log Stream Mode (Default for headless runs):**
   - Streams timestamped stdout/stderr chunks over WebSocket (`WS /api/runs/{id}/stream`) with ANSI color rendering, search/filter, pause auto-scroll, and live status badge (`queued`, `running`, `awaiting_input`, `succeeded`, `failed`, `cancelled`).
   - Allows clean cancellation (`SIGTERM` to process group `os.killpg`, escalating to `SIGKILL` after grace period).
   - Displays live **Artifacts Tab** (renders Markdown reports, pretty-prints JSON/SARIF, displays `.patch` diffs, download links) and **Git Diff Tab** (for worktree runs).
2. **Interactive PTY Mode (`xterm.js`):**
   - Uses Python stdlib `pty.openpty()` + `termios`/`TIOCSWINSZ` resize messages over WebSocket (`WS /api/runs/{id}/pty`).
   - Full interactive terminal inside the browser for HITL TUIs (e.g., `psirt-engine review`) and interactive coding agent sessions, while still teeing redacted transcript logs to disk so the run remains auditable afterward.
3. **Concurrency:** Supports multiple concurrent runs across different repos (with a configurable concurrency limit and visual indicator of active runs in the global header).

---

### 3.7 Secrets, Environment Profiles & Langfuse Telemetry (`FR-7`)

- **Environment Resolution Precedence (Lowest → Highest):**
  1. Hub process shell environment (filtered by optional denylist).
  2. Engine/source repo `.env` (if enabled in manifest or Run Modal).
  3. Target repo `.env` (if opted-in in Run Modal).
  4. Selected **Named Local Env Profile** (stored as mode-`0600` files in `~/.config/agent-hub/env-profiles/<name>.env` — **never** stored inside SQLite or returned in plaintext API responses; UI displays only variable *names* and masked values).
- **Log & Stream Secret Redaction:**
  - Every resolved secret value (from loaded `.env` / profiles + common token regexes like `sk-`, `ghp_`, `AKIA`, `Bearer ...`) is scrubbed to `[REDACTED]` before persisting to run logs and before streaming to the browser.
- **Langfuse Deep-Linking (Optional):**
  - Detects `LANGFUSE_BASE_URL` (or probes configured local URL such as `http://127.0.0.1:3000/api/public/health`).
  - Injects a deterministic `AGENT_HUB_RUN_ID` / session identifier into run env vars and parses emitted trace/session IDs (or links filtered by session ID) to display an **"Open Trace in Langfuse"** button directly on the Run Detail page.

---

## 4. Data Model (SQLite — Rebuildable Index + Run Ledger)

> [!NOTE]
> The four core tables below illustrate the foundational catalog and run ledger. The live database (`~/.local/share/agent-hub/hub.db`) now spans **27 tables across 6 forward migrations** in `src/agent_hub/db.py` (adding Goal Orchestrator, MCP, Workspace Knowledge, Security Lab, Inventory/SBOM, and 5-Phase Self-Learning tables). See [docs/learning/02-system-architecture-and-data-model.md](learning/02-system-architecture-and-data-model.md) for the complete table map.

```sql
-- Discovered repos (rebuilt on scan)
CREATE TABLE repos (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  path TEXT UNIQUE NOT NULL,
  is_git INTEGER NOT NULL,
  git_branch TEXT,
  git_dirty INTEGER,
  stack_json TEXT,
  readme_excerpt TEXT,
  last_scanned_at TEXT NOT NULL
);

-- Discovered skills, subagents, instructions, cli-engines
CREATE TABLE assets (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,           -- skill | subagent | instruction | cli-engine
  name TEXT NOT NULL,
  description TEXT,
  repo_id TEXT REFERENCES repos(id) ON DELETE CASCADE,
  scope TEXT NOT NULL,          -- repo | workspace | global | registry
  path TEXT NOT NULL,
  content_sha256 TEXT,
  symlink_target TEXT,
  metadata_json TEXT NOT NULL,  -- parsed frontmatter / engine manifest
  last_scanned_at TEXT NOT NULL
);

-- Provenance for Copy/Pin links (for drift tracking)
CREATE TABLE asset_links (
  id TEXT PRIMARY KEY,
  source_asset_id TEXT NOT NULL,
  source_path TEXT NOT NULL,
  target_repo_id TEXT NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
  target_path TEXT UNIQUE NOT NULL,
  mode TEXT NOT NULL,           -- symlink | copy
  copied_sha256 TEXT,
  created_at TEXT NOT NULL
);

-- Execution history (never stores raw secret values)
CREATE TABLE runs (
  id TEXT PRIMARY KEY,
  asset_id TEXT,
  asset_name TEXT NOT NULL,
  adapter TEXT NOT NULL,        -- cli-engine | coding-cli
  runner_cli TEXT,              -- e.g. agy, claude, gemini, or null
  target_repo_id TEXT,
  target_path TEXT NOT NULL,
  isolation_mode TEXT NOT NULL, -- direct | worktree
  worktree_path TEXT,
  worktree_branch TEXT,
  exec_mode TEXT NOT NULL,      -- stream | pty
  status TEXT NOT NULL,         -- queued | running | succeeded | failed | cancelled
  command_argv_json TEXT NOT NULL,
  inputs_json TEXT NOT NULL,
  env_profile TEXT,
  exit_code INTEGER,
  log_path TEXT NOT NULL,
  artifact_dir TEXT NOT NULL,
  langfuse_url TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
```

---

## 5. API Contract (REST + WebSockets)

> Below is the core catalog/run API contract. The full FastAPI control plane exposes **188 routes across `server.py` and 9 mounted routers** (`automation`, `github_skills`, `goals`, `inventory`, `learning`, `mcp`, `pro`, `security_lab`, `super_agent`)—see [docs/ARCHITECTURE_AND_CAPABILITIES.md](ARCHITECTURE_AND_CAPABILITIES.md#4-api-surface-summary) for the full endpoint summary.

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Daemon health, version, detected coding CLIs (`agy`, `gemini`, `claude`, `codex`, `opencode`), Langfuse reachability |
| `POST /api/scan` | Trigger immediate rescan of all configured roots |
| `GET /api/repos` / `GET /api/repos/{id}` | List repos with asset counts; repo detail with attached skills, subagents, instructions, git status |
| `POST /api/repos/bootstrap` | Create & initialize a new repo with chosen starter + pre-wired skills/agents |
| `GET /api/assets` / `GET /api/assets/{id}` | Search/filter assets (`?kind=&repo_id=&q=`); full content, files list, drift status |
| `PUT /api/assets/{id}/content` | Save edited Markdown/YAML with frontmatter validation |
| `POST /api/assets/{id}/attach` | Symlink or Copy/Pin an asset into target repo(s) or global dirs |
| `GET /api/github/skills/search` / `preview` / `file` / `POST .../import` / `clone` | Search GitHub for skill/agent repos, inspect short summaries + `README.md` + raw files + static Trust Scorecards, import native `SKILL.md` packs or synthesize Skills/Subagents, or run hardened repo clones into `<data_dir>/repos` as Skills or stdio MCP servers |
| `POST /api/links/{id}/sync` / `DELETE /api/links/{id}` | Pull source updates into drifted copy; unlink/remove asset from target repo |
| `GET /api/runs` / `GET /api/runs/{id}` | List runs; inspect metadata, diff summary, and discovered artifacts |
| `POST /api/runs` | Validate inputs & launch a run (returns `run_id` and stream/PTY WS URL) |
| `POST /api/runs/{id}/cancel` | Gracefully terminate process group |
| `GET /api/runs/{id}/diff` | Unified diff of worktree changes |
| `POST /api/runs/{id}/worktree/apply` / `discard` | Apply worktree changes to target repo or clean up worktree |
| `GET /api/runs/{id}/artifacts/{relpath}` | Safely serve generated report/SARIF/patch file (confined to `artifact_dir`) |
| `GET /api/env-profiles` | List named local `.env` profiles and variable *keys only* |
| `WS /api/runs/{id}/stream` | Structured live log streaming + status updates |
| `WS /api/runs/{id}/pty` | Bidirectional interactive PTY (`input`, `resize`, `output`, `exit`) |

---

## 6. UI / UX Information Architecture

1. **Global Sidebar + Top Bar:**
   - Navigation: **Dashboard**, **Repositories**, **Skills**, **Agents & Engines**, **Runs** (with live running count badge), **Settings & Runners**.
   - Global quick-search (`Cmd/Ctrl + K`) across repos, skills, subagents, and CLI engines.
   - Quick actions: **+ Run Anything** and **+ New Repo**.
2. **Repositories View:**
   - Card/table grid showing git branch, dirty state, stack badges, counts of local/linked skills & subagents, and quick "Run on Repo" button.
   - **Repo Detail Page:** Tabs for *Overview / `AGENTS.md`*, *Skills & Subagents* (with Symlink/Copy/Drift badges + "+ Attach from Hub" picker), *Engines*, and *Recent Runs*.
3. **Catalog View (Skills / Subagents / CLI Engines):**
   - Filterable list + split detail pane showing rendered Markdown/YAML, compatibility badges, "Used in N repos" table, **Attach to Repo...** modal, **Edit** drawer, and **Run...** button.
4. **Universal Run Modal:**
   - Step-free compact form: Target Repo selector → Runner/Mode selector (`stream` vs `pty`, `worktree` vs `direct`) → Dynamic typed inputs (for CLI engines) or Prompt + Ephemeral Skills picker (for coding CLIs) → Env profile toggle → Resolved Command Preview → **Launch**.
5. **Run Detail View:**
   - Header: Status, duration, target repo, isolation badge, Cancel button, optional **Open in Langfuse** button.
   - Tabs: **Live Output / Interactive Terminal (`xterm.js`)**, **Git Diff** (with Apply / Discard actions for worktree runs), **Artifacts** (rendered Markdown, JSON/SARIF viewer, `.patch` viewer), and **Parameters / Command**.

---

## 7. Security & Safety Requirements

> [!IMPORTANT]
> Because this tool runs local commands and edits local files, strict local security boundaries are mandatory from day one.

1. **Network Binding & CSRF Protection:** Bind to `127.0.0.1` only; enforce strict `Host` and `Origin` checks plus a per-session random CSRF token for mutating API calls and WebSocket upgrades.
2. **Path Confinement:** Every file read, edit, symlink, artifact download, and repo bootstrap validates canonicalized paths (`Path.resolve()`) against configured roots or run artifact directories—blocking path traversal (`..`).
3. **No Raw Shell Execution:** Never invoke `sh -c` with interpolated user strings. Manifest commands render into discrete `argv` elements with strict type/enum/path validation.
4. **Secret Protection:** Never persist env values in SQLite, never expose secret values over HTTP GET, restrict env-profile files to `0600`, and redact secret values + common token patterns in logs and WebSocket streams.
5. **Process Group Cleanup:** Spawn child processes in their own process group/session (`start_new_session=True`) so cancelling a run cleanly terminates child trees (e.g., `uv` + Python subprocesses) with zero orphans.

---

## 8. Repository Structure

```text
agent-hub/
├── pyproject.toml                  # Python 3.12+, uv, FastAPI, aiosqlite, watchdog, pyyaml, typer, httpx
├── README.md
├── LICENSE
├── Dockerfile
├── Formula/
│   └── agent-hub.rb                # Wheel-backed Homebrew formula
├── deploy/webhook/                 # Render / Fly.io / Docker manifests for Polar/Dodo license webhook
├── docs/
│   ├── ARCHITECTURE_AND_CAPABILITIES.md
│   ├── REQUIREMENTS.md             # Checked-in copy of this spec
│   ├── MANIFEST_SPEC.md            # agent-hub.yaml reference & examples
│   ├── learning/                   # 8-chapter product & technical handbook
│   └── journeys/                   # 14 end-to-end visual walkthroughs
├── examples/
│   └── engines/                    # Sample central registry manifests (scanner, HITL TUI)
├── scripts/                        # verify_all.sh, build_release.py, issue_license.py, license_webhook_server.py
├── site/                           # Zero-dependency GitHub/Cloudflare Pages landing & Polar.sh pricing site
├── src/agent_hub/
│   ├── cli.py                      # `agent-hub serve`, `scan`, `doctor`, `mcp`, `service`
│   ├── config.py                   # Roots, ignore globs, ports, Langfuse URL, config loading
│   ├── db.py                       # SQLite migrations (v10, 33 tables) & repository layer
│   ├── scanner.py                  # Repo, SKILL.md, subagent, instruction, and manifest detectors
│   ├── linker.py                   # Symlink, Copy/Pin, drift detection, New Repo bootstrapper
│   ├── github_skills.py            # GitHub search, preview, Trust Scorecard, import & hardened clone
│   ├── server.py                   # FastAPI app factory, core routes, WS buses & static SPA mount
│   ├── control_plane/              # Always-On Conductor, Deterministic Permission PEP (L0-L4), LLM Quota Governor, Probes & Upgrade Gate
│   ├── routers/                    # 10 APIRouter modules (automation, control_plane, github_skills, goals, inventory, learning, mcp, pro, security_lab, super_agent)
│   ├── runner/                     # Orchestrator, Goal Planner/Orchestrator, Adapters, 4-Tier Sandbox, Worktrees, PTY, Redactor
│   ├── learning/                   # 5-Phase Self-Learning Engine (Poison Guard, Memory, Context Pack, Eval, Evolver, Bandit, Synthesizer, Hardener)
│   └── builtin_tools/              # Built-in web_search_agent & mcp_skill_auditor
├── web/                            # React 18 + Vite + TypeScript + Tailwind + xterm.js SPA
│   ├── package.json
│   ├── e2e/                        # Playwright E2E suite (26 flows) & screenshot/demo scripts
│   └── src/
└── tests/                          # Pytest behavioral, sandbox, security-lab, control-plane, learning, GitHub skills & packaging suites
```

---

## 9. Phased Delivery Plan & Acceptance Criteria

### Phase 1 — Core Discovery, Catalog & Cross-Repo Reuse (`v0.1`)
- [x] CLI (`uv run agent-hub serve --root ...`, `doctor`, `scan`) starts cleanly on `127.0.0.1:8765`.
- [x] Discovers all repos, `SKILL.md` skills, `.claude/agents/*.md` subagents, `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`, global `~/.agents` & `~/.claude` assets, and dual-source CLI engine manifests while skipping noisy dirs.
- [x] UI displays Repositories, Skills, Subagents, and Engines with instant search and Markdown/YAML preview + validated inline editing.
- [x] Users can **Symlink** or **Copy/Pin** any skill or subagent into another repo, detect drift on copied assets, sync updates, and bootstrap a **New Repo** pre-wired with chosen assets.
- [x] Unit + integration tests cover scanner edge cases, symlink/copy/drift, and path traversal rejection.

### Phase 2 — Unified Runner, Worktrees & Hybrid PTY UI (`v0.2`)
- [x] **Standalone CLI Engine Adapter** executes manifest-defined engines (validated end-to-end with sample manifests) with typed UI forms, live streaming logs, cancellation, and artifact viewing (Markdown/JSON/SARIF/`.patch`).
- [x] **Coding Agent CLI Adapter** auto-detects installed CLIs (`agy`, `gemini`, `claude`, `codex`, `opencode`) and runs skills/subagents against any target repo with optional **ephemeral skill attach**.
- [x] **Git Worktree Isolation** works end-to-end: run in worktree → inspect unified diff in UI → Apply or Discard cleanly.
- [x] **Interactive PTY Mode (`xterm.js`)** supports live keyboard input, terminal resize, and HITL TUI prompts while recording redacted logs.
- [x] Secret redaction, opt-in `.env`/env-profile loading, and optional Langfuse trace deep-linking verified by tests.

### Phase 3 — Workflows, MCP & Polish (`v0.2.0` Delivered)
- [x] **Bidirectional MCP Consumer & Producer** (connects to external stdio/HTTP MCP servers with SHA-256 Rug-Pull Guard, and exposes 19 tools + 3 resources via `POST /api/mcp` & `agent-hub mcp`).
- [x] **Multi-Step Autonomous Goal Orchestrator** (ARTEX Strategist Planner, human approval gates, isolated worktree Workers, deterministic Verifier, checkpoints & Phase continuation).
- [x] **Package & Release Polish**: single-wheel PyPI/Docker/Homebrew release bundling pre-built frontend assets (`uvx agent-hub-local serve`).

### Phase 4 — Always-On Control Plane, Deterministic Permission Boundaries & Goal Playbooks (`v0.3.0+` Delivered)
- [x] **Always-On Control Plane & LLM Quota Governor**: Hybrid `$0`-first Conductor monitoring live CLI/API quotas (soft-reroute at 25%, hard-reserve at 15%), coding-CLI-aware edit failover, expandable Core Goals, Spawnable Specialist Agents (5 blueprints, 7 `$0` probes), and 4-Criterion Upgrade Reasoning Gate with Attention Inbox integration.
- [x] **Deterministic Control Plane Permission Boundaries (`L0`–`L4`)**: Deny-by-default permission envelopes (`L0_observer`, `L1_advisor`, `L2_sandboxed_executor`, `L3_delegator`) with canonical SHA-256 `policy_hash`, immutable `L4` Human-Only HITL floor (`push_main`, `create_release_tag`, `sign_license`, `send_external_email`, `disable_sandbox`, `edit_own_permissions`, `approve_own_upgrade`, `modify_org_policy`), monotonic delegation attenuation (`child <= parent`), filesystem `policy.yaml` `control_plane` ceiling, fail-closed PEP (`permissions.py`), and automatic compilation into kernel-enforced SHA-256 `ExecutionMandate` objects.
- [x] **Goal Playbooks & Hardened Verifier**: Pinned default methodologies (e.g., `github/spec-kit`), per-intent worktree delta-diff verification, `max_steps` / `ask_user` rejection, quota-enriched ModelPool UI, and target-repo/tmp strace alert noise elimination.
