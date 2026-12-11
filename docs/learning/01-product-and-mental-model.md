# 01 — Product Vision & Mental Model

## 1. The Problem Agent Hub Solves

Modern engineering teams rapidly accumulate fragmented AI tooling across repositories and home directories:
- `SKILL.md` instructions live inside `.agents/skills/`, `.claude/skills/`, or global `~/.agents/skills/`.
- Subagent definitions live in `.claude/agents/*.md` and `.agents/agents/*.md`.
- Repository instructions (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`) drift silently as copies multiply.
- Custom security scanners, linters, and triage harnesses need custom flags, virtualenvs, and `.env` secrets.
- Multiple coding CLIs (`agy`, `claude`, `gemini`, `codex`, `opencode`) and local/cloud model providers (`Ollama`, Anthropic, OpenAI, Gemini, OpenRouter) run in disconnected terminals with no shared memory, no isolation guarantees, and no cross-agent visibility.

**Agent Hub** resolves this by acting as a **local-first control plane** (`127.0.0.1:8765`) where:
1. **Your filesystem remains the source of truth**—nothing locks your skills or repos into a proprietary cloud database.
2. **Everything shares one execution, sandbox, audit, and learning substrate.**
3. **Humans review decisions, not babysit prompts**—background agents operate inside isolated worktrees and sandboxes and escalate only approvals, verified diffs, security blocks, and evolution proposals to the **Attention Inbox**.

---

## 2. Core Domain Model

```mermaid
flowchart LR
    WS["Workspace Roots + ~/.agents / ~/.claude / ~/.gemini"] -->|Scanner| Repo["Repositories (Git + SBOM + Tags)"]
    WS -->|Scanner| Asset["Assets (SKILL.md | Subagent | CLI Engine | AGENTS.md)"]
    Cfg["brains + providers.yaml + env-profiles"] --> Brain["Resolved Brains (Coding CLIs | Cloud APIs | Local Ollama)"]
    Asset & Brain --> Bundle["Composable Agent Bundles"]
    Repo & Asset & Brain -->|Direct / Agent / Worktree| Run["Isolated Run (Logs | Diff | Artifacts | PTY | OS Audit)"]
    Repo & Asset & Brain -->|Strategist Planner| Goal["Goal Campaign (Intent DAG -> Worker Runs -> Verifier -> Report)"]
    Run & Goal -->|Human Verdicts & Telemetry| Graph["Shared Context Graph & Learning Lab"]
    Graph -->|Context Packs & Mandates| Goal
    Graph -->|19 MCP Tools + 3 Resources| External["External Agents (agy, Claude Code, Hermes, Cursor)"]
```

### 2.1 Repositories (`RepoInfo`)
Any Git repository under configured `roots`. The deterministic inventory tagger (`src/agent_hub/inventory_tagger.py`) inspects manifests (`pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `Dockerfile`, GitHub workflows) to populate:
- Stack & surface tags (`lang:python`, `framework:fastapi`, `infra:docker`, etc.)
- Direct & transitive CycloneDX-compatible **SBOM components** (`inventory_components`)
- Custom user tags alongside Git branch, dirty state, and README excerpt

### 2.2 Assets (`AssetRecord`) & Linking (`AssetLinkRecord`)
Four canonical asset kinds are indexed automatically:
1. **`skill`**: Directories containing `SKILL.md` with YAML frontmatter (`name`, `description`, etc.).
2. **`subagent`**: Markdown role prompts under `.claude/agents/*.md` or `.agents/agents/*.md`.
3. **`cli-engine`**: Declared in `agent-hub.yaml`, registered via **+ Register Local CLI**, or installed into the vetted Security Arsenal.
4. **`instruction`**: Repo-level AI instruction files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`).

**Cross-Repo Sharing Modes (`src/agent_hub/linker.py`):**
- **Symlink (Canonical Link):** Changes in the source asset propagate immediately to every target repository or global folder (`~/.agents/`, `~/.claude/`).
- **Copy / Pin:** Creates a portable snapshot while storing source/target SHA-256 checksums so the UI highlights **Source Updated** or **Locally Modified** drift with 1-click **Sync**.
- **Ephemeral Attach:** Injects skills only into a single run's isolated worktree staging directory without mutating the target repository.

**GitHub Skill Search & Hardened Repo Clone (`src/agent_hub/github_skills.py`):**
- Search GitHub repositories, inspect short summaries, `README.md`, and Zero-Trust Trust Scorecards, and import native `SKILL.md` packs or synthesize Skills/Subagents directly (`POST /api/github/skills/import`).
- Run hardened repository clones into `<data_dir>/repos` (`POST /api/github/skills/clone`) to build linked Skills, Subagents, or sandboxed stdio MCP servers (`wrapper_kind`: `auto|skill|subagent|mcp`).

### 2.3 Brains & CLI-as-Agent
Agent Hub decouples **what task/tool runs** from **which intelligence drives it**:
- Every CLI Engine (`ruff`, `pytest`, `trivy`, custom scripts) or built-in tool can execute in **`Direct CLI`** mode (deterministic `argv` substitution) OR **`Run as Agent`** mode (wrapping the discrete single-CLI binary inside an autonomous agent loop driven by any selected Brain).
- Multi-brain campaigns and A/B Arena matches treat Coding CLIs and direct HTTP model providers uniformly through `ModelPool` (`src/agent_hub/runner/providers.py`).

### 2.4 Runs vs. Goal Campaigns
- **Run (`RunRecord`):** Single execution unit with `stream` (WebSocket JSON events) or `pty` (`xterm.js` interactive pseudo-terminal) mode, optional `worktree` isolation (`agent-hub/<run-id>`), `OS Interactions` trace, `Data Shared` provenance ledger, and optional multi-turn `awaiting_input` continuation.
- **Goal Campaign (`GoalCampaignRecord`):** Multi-step autonomous objective compiled by a zero-tool **Strategist Planner** (`src/agent_hub/runner/goal_planner.py`) into an Intent DAG (`GoalIntentRecord` steps with dependencies, anchors, capability assignments, and acceptance criteria). Campaigns pause at human permission gates (**Approve & Execute**, plus explicit install gates when missing tools are needed), maintain checkpoints (`state.json`, `execution_plan.md`), and support Phase `N -> N+1` continuation or forking.

### 2.5 Agent Bundles (`TemplateRecord`)
Users can bundle **Brain + 1..N Skills + Sandbox Profile + Immutable Execution Mandate + Repo Target** into reusable presets (e.g., *Read-Only Security Auditor*) launchable in 1 click or attached to 5-field Cron schedules.

### 2.6 Attention Inbox (`#/inbox`)
Rather than forcing operators to monitor every running process tab, Agent Hub consolidates only actionable decisions in `AttentionInboxView`:
- **Security Alerts**: Canary `SIGKILL`s, High/Critical open SARIF findings, Runtime MCP Rug-Pull blocks.
- **Mandate Tickets**: Escalations emitted by the background Event Router (`#/router`).
- **Goal Approvals & Install Gates**: Reviewed plans or missing capability installations awaiting consent.
- **Awaiting Reply**: Multi-turn sessions paused for user clarification.
- **Verified Diffs Ready**: Completed worktree diffs that passed Mandate compliance checks.
- **Evolution Proposals**: Synthesized `SKILL.md` / `AGENTS.md` / playbook candidates benchmarked by the Learning Lab.

---

## 3. Product Design Principles

| Principle | Concrete Implementation in Agent Hub |
|---|---|
| **Filesystem Truth** | Deleting the SQLite DB (`hub.db`) and rescanning rebuilds repos, assets, symlinks, and manifests directly from disk. |
| **Zero Secret Leakage** | `.env` profiles stay mode-`0600` on disk (`~/.config/agent-hub/env-profiles/`). Secret values never enter SQLite and are redacted to `[REDACTED]` across logs and WebSockets; Tier 1–4 sandboxes use a zero-key reverse proxy where feasible. |
| **Non-Destructive Default** | Mutating runs execute in isolated Git worktrees (`agent-hub/<run-id>`); read-only tasks enforce kernel read-only mounts (`allow_edits=False`) via Immutable Mandates. |
| **Empirical Over Anecdotal** | Agents prove outcomes with deterministic verifiers, SARIF parsing, A/B Arena side-by-side diffs, Skill Ablation (`OFF` vs. `ON`), Eval Suites, and Contextual Bandit routing stats. |
| **Universal Context Mobility** | Knowledge captured in Agent Hub is immediately queryable and updatable by external agents (`agy`, Claude Code, Hermes) via standard MCP (`POST /api/mcp` or `agent-hub mcp`). |
