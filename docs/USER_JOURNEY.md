# Agent Hub — End-to-End User Journey

This guide walks through the full **Agent Hub** experience—the **Local-First Control Plane & 4-Tier Sandbox for Autonomous Coding Agents**—from discovering repositories, skills, subagents, and CLI engines, to governing LLM quotas, launching multi-stage Goals & Playbooks inside isolated OS/MicroVM sandboxes, triaging decisions in the Attention Inbox, and supervising upgrades through the Control Plane.

All screenshots below are captured directly from the automated headless Chrome Playwright end-to-end test suite (`cd web && CAPTURE_SCREENSHOTS_DIR=../docs/screenshots npm run test:ui`).

---

## 1. Workspace Overview & Runtime Detection

When you launch `uv run agent-hub serve --root /path/to/projects`, Agent Hub scans every configured workspace root and global agent folder (`~/.agents`, `~/.claude`, `~/.gemini`), keeping the local filesystem as the single source of truth.

The **Overview** dashboard shows:
- Counts of discovered **Repositories**, **Skills (`SKILL.md`)**, **Subagents**, and **CLI Engines**.
- Auto-detected local coding agent CLIs (`agy`, `gemini`, `claude`, `codex`, `opencode`) and their readiness status.
- Live **LLM Quota** health pill (clickable jump to `#/control-plane`) and **Langfuse** connectivity status in the sidebar footer for quota awareness and optional trace deep-linking.

![Overview Dashboard](screenshots/01-overview.png)

---

## 2. Browsing Repositories & Inspecting Repo Assets

Open **Repositories** to see every project under your workspace roots with Git branch & dirty-state badges, detected technology stacks (`Python`, `Node/TS`, `Go`, `Rust`, `Docker`), README excerpts, and asset counts.

![Repositories Grid](screenshots/02-repositories.png)

Clicking any repository opens its **Repository Detail** view, showing all local, symlinked, or copied skills, subagents, instructions (`AGENTS.md` / `CLAUDE.md` / `GEMINI.md`), and engines—plus a 1-click **Run Agent on Repo** launcher.

![Repository Detail](screenshots/03-repo-detail.png)

---

## 3. Sharing Skills & Subagents Across Repositories

From the **Skills** or **Subagents** catalog, click **Attach to Repos** to reuse any asset from Repo A in Repo B (or install it globally into `~/.agents` / `~/.claude`):

- **Symlink (Recommended):** Keeps a single canonical source of truth; edits propagate automatically across every linked repo.
- **Copy / Pin:** Snapshots the asset into the target repo for standalone/public portability while tracking SHA-256 hashes to flag `Source Updated` or `Locally Modified` drift with 1-click **Sync**.
- **Directory Convention:** Install into `.agents/`, `.claude/`, or **Both** simultaneously.

![Attach Skill Modal](screenshots/05-attach-modal.png)

Once attached, the **Skills Catalog** detail pane lists all **Attached Installations** (with per-link **Sync** and **Remove** controls) alongside a frontmatter-validated inline **Definition Content** editor.

![Skills Catalog and Inline Editor](screenshots/04-skills-catalog.png)

---

## 4. Bootstrapping a Brand-New Repository

Click **New Repo** in the top bar to scaffold a brand-new repository under any configured workspace root:
- Choose a starter template (`Python (uv + pyproject.toml)`, `Node / TypeScript`, `Go module`, or `Empty`).
- Automatically run `git init` and generate `README.md`, `.gitignore`, and `AGENTS.md`.
- Multi-select any existing **Skills** and **Subagents** from your other repos to pre-wire via Symlink or Copy.

![Bootstrap New Repository Modal](screenshots/06-bootstrap-modal.png)

---

## 5. Running Agents, Skills & Standalone CLI Engines

Click **Run Anything** (or **Run** on any repo/asset card) to open the **Universal Run Modal**:
- **Standalone CLI Engines** (declared via `agent-hub.yaml` or `~/.config/agent-hub/engines/*.yaml`) automatically render typed forms (`repo`, `enum`, `string`, `boolean`, `integer`).
- **Skills, Subagents & Freeform Tasks** execute through any auto-detected coding agent CLI (`agy`, `gemini`, `claude`, `codex`, `opencode`) with optional **ephemeral skill overlays** (zero mutation to the target repo).
- Choose **Isolation Mode** (**Git Worktree** vs **Direct Path**), **Execution Viewer** (**Stream Logs** vs **Interactive PTY**), and an optional **Named Env Profile** (loaded from mode-`0600` `.env` files, never stored in SQLite).

![Universal Run Modal](screenshots/07-run-modal.png)

---

## 6. Live Streaming Output & Automatic Secret Redaction

Headless runs stream real-time output over WebSockets into the **Live Output** viewer. All loaded `.env` secret values and common token formats (`sk-...`, `ghp_...`, `AKIA...`, `Bearer ...`) are automatically scrubbed to `[REDACTED]` before persisting to disk or streaming to the browser.

![Live Streaming Output with Secret Redaction](screenshots/08-run-output.png)

---

## 7. Inspecting Generated Artifacts

Any report, SARIF scan, JSON output, or patch file written to `{{run.artifact_dir}}` is automatically indexed in the **Artifacts** tab for instant browser inspection (with strict directory confinement).

![Run Artifacts Viewer](screenshots/09-run-artifacts.png)

---

## 8. Reviewing Isolated Git Worktree Diffs & Applying Changes

Mutating runs execute inside an isolated Git worktree (`agent-hub/<run-id>`) so your target repository's working tree stays completely untouched until you review the result.

Switch to the **Git Diff** tab to inspect color-coded additions, deletions, and new files—then click **Apply to Target Repo** to bring changes back cleanly, or **Discard Worktree** to clean up with zero side effects.

![Isolated Worktree Git Diff Viewer](screenshots/10-run-diff.png)

---

## 9. Interactive Browser PTY Terminal (`xterm.js`) for HITL & CLIs

For interactive coding sessions or engines with Human-in-the-Loop (HITL) approval TUIs (such as `psirt-engine review`), choose **Interactive PTY**. Agent Hub allocates a real Linux pseudo-terminal (`pty.openpty`) bridged over WebSockets to an embedded **`xterm.js`** terminal—supporting live keyboard input, terminal resizing, and full redacted transcript recording.

![Interactive PTY Terminal](screenshots/11-pty-terminal.png)

---

## 10. Scheduling Recurring Actions (Cron Scheduler)

Open **Schedules** in the sidebar and click **New Schedule** to trigger any CLI engine, skill, or subagent automatically on a recurring cron schedule (standard 5-field cron expressions like `0 9 * * 1-5`, `*/15 * * * *`, or aliases like `@hourly`, `@daily`, `@weekly`).

The modal validates the cron expression live and previews the **next 3 upcoming run times** before saving.

![Create Scheduled Action Modal](screenshots/13-schedule-modal.png)

Once saved, the **Schedules** page shows every schedule's cadence, status (`Active` / `Paused`), run count, next/last run timestamps, and 1-click **Run Now**, **Pause / Resume**, **Last Run**, and **Delete** controls. Scheduled runs execute automatically in headless `stream` mode (and in isolated Git worktrees when configured).

![Scheduled Actions List](screenshots/14-schedules-list.png)

---

## 11. Interactive Relationship Map (Agents, Skills, Engines & Repos)

Open **Relationship Map** in the sidebar to see a visual 3-column dependency graph connecting:
1. **Triggers & Agent Runtimes** (Cron Schedules + auto-detected Coding Agent CLIs like `agy`, `gemini`, `claude`)
2. **Agents, Skills & CLI Engines** (`SKILL.md` skills, `.claude/agents` subagents, `agent-hub.yaml` CLI engines, and `AGENTS.md` instructions)
3. **Target Repositories**

Hover or click any node to highlight its full connected path (dimming unrelated links) and inspect its connections, with 1-click jump links to **Inspect Definition**, **Attach to Repos**, **Run...**, or **Open Repository**.

![Interactive Relationship Map](screenshots/15-relationship-map.png)

---

## 12. Runners, OS Startup Service, Env Profiles & Langfuse Configuration

Open **Runners & Config** to audit configured workspace roots, global agent directories, **OS Startup Autostart Service** status (`systemd --user` on Linux / `launchd` on macOS), named local `.env` profiles (showing **variable names only—never secret values**), and Langfuse observability connectivity.

![Runners and Configuration](screenshots/12-settings.png)

---

## 13. Multi-Turn Cross-Repo Coding Agent Session (User Input & Context Continuity)

Launch any `skill`, `subagent`, `instruction`, or freeform coding task against any local repository with **Multi-turn interactive session** enabled:
- External skill directories and the run's artifact output folder are automatically exposed via `--add-dir` / `--include-directories`.
- Structured `stream-json` events render live in the **Activity & Chat** view (collapsible tool calls, outputs, errors, token usage, and native `ctx:<session_id>` badge).
- When the agent asks a question or completes a turn, the run pauses in **`awaiting input`** so you can reply inline without losing context or worktree state.

![Multi-Turn Session Awaiting Input](screenshots/16-multi-turn-awaiting-input.png)

Replying in the inline composer resumes the exact native CLI conversation (`--conversation` / `--resume`) in the same worktree, preserving full context, accumulating artifacts, and updating the Git diff cleanly until you click **Mark Complete**:

![Multi-Turn Turn 2 Context Preserved](screenshots/17-multi-turn-turn2.png)

---

## 14. Failed Run Diagnostics, Error Highlighting & Downloadable Logs

When any CLI engine or coding agent exits non-zero or hits a runtime/tool error, Agent Hub surfaces a prominent **Run Failed** diagnostic banner with exit-code explanation, extracted error lines (with line numbers), 1-click **Filter Errors**, full startup/exit metadata, and downloadable `.log` files:

![Failed Run Error Diagnostics](screenshots/18-failed-run-diagnostics.png)

---

## 15. GitHub Skill Search, Goal Playbooks & Pinned Default Methodologies (`#/library` & `#/goals`)

Discover community skills directly in **Library → Search GitHub Skills** (with Trust Score, native `SKILL.md` detection, and README preview), or paste any workflow repository URL (such as `https://github.com/github/spec-kit`) directly in the **Active Goal Methodology** bar on **Goals**:
- Agent Hub runs Zero-Trust Quarantine scanning (with structured `422` findings preview and explicit override if needed), extracts ordered workflow stages (e.g., `constitution → specify → plan → tasks → implement`), and pins it as the default methodology for every new Goal (pass `"playbook_id": "none"` or click **Unpin Default** to opt out).
- When launching a Goal against a selected **Target Repository**, already-initialized setup stages (such as an existing `.specify/memory/constitution.md`) are automatically skipped, edit steps are strictly verified via **per-intent delta diffs** (rejecting no-op runs, `max_steps` exhaustion, or unanswered `ask_user` pauses), and completed Goals surface a prominent **Deliverables Ready** banner with direct Docs/Code links and **1-Click Create PR**.

![GitHub Skill & Agent Repository Search](screenshots/27-github-skill-search.png)

![Active Goal Methodology & Playbook Pipeline](screenshots/28-goal-playbooks-methodology.png)

---

## 16. Always-On Control Plane, LLM Quota Governor & Upgrade Reasoning Gate (`#/control-plane` & `#/inbox`)

Open **Control Plane** (under the **Operate** sidebar group—or click the live **LLM Quota** footer pill) to supervise Agent Hub's continuous **Main Orchestrator Conductor**:
- **LLM Quota & Exhaustion Governor:** Tracks live `agy usage` 5h/7d windows, API `x-ratelimit-*` header telemetry, and 5h/24h token & USD spend across every configured brain—automatically soft-rerouting background traffic at `25%` remaining and enforcing a `15%` hard reserve floor so automation never drains your interactive quota (while preferring healthy coding CLIs over local small models when rerouting coding edits).
- **Expandable Core Goals, Deterministic Permission Boundaries & Spawnable Specialist Agents:** Every Control Plane agent carries a deny-by-default **Permission Tier** (`L0 Observer`, `L1 Advisor`, `L2 Sandboxed`, `L3 Delegator`) with a canonical SHA-256 `pol:<hash>` boundary strip (read-only vs. worktree edits, sandbox profile, daily run/token caps, repo/probe/domain allowlists, and `policy.yaml` ceiling), an **immutable `L4` Human-Only HITL floor** (`push_main`, `create_release_tag`, `sign_license`, `disable_sandbox`, `edit_own_permissions`, `approve_own_upgrade`), monotonic delegation attenuation (`child <= parent`), and automatic compilation into kernel-enforced `ExecutionMandate` objects. Inspect execution mode (`Deterministic ($0)`, `Hybrid ($0 → LLM)`, `LLM-Driven`), capability chips, bound Library assets, or spawn new specialists from 5 blueprints wired to 7 `$0` deterministic probes and click **Run Now**.
- **Goal-Driven Upgrade Reasoning Gate & Native Inbox Approval:** Click **Scan User Goals** (or **Propose Upgrade** + **Evaluate Gate**) to evaluate capability gaps on a strict 4-criterion `0–100` rubric (Goal Demand, Gap & Layer Fit, Safety/HITL with Hard Policy Vetoes, ROI/Quota). Only proposals scoring `>=75` with zero vetoes enter **Pending Review** and surface natively as **`App Upgrade`** cards inside **Attention Inbox** (`#/inbox`), while redundant, vague, or policy-violating ideas are transparently logged under **Evaluated / Filtered**.

![Always-On Control Plane & LLM Quota Governor](screenshots/29-control-plane-overview.png)

![Spawnable Specialist Agents & Deterministic Probes](screenshots/29b-control-plane-agents.png)

![4-Criterion Upgrade Reasoning Gate & Conductor Decision Feed](screenshots/30-upgrade-reasoning-gate.png)

![Native App Upgrade Approval in Attention Inbox](screenshots/31-attention-inbox-upgrade.png)

---

## Detailed Full-Screen Input & Output Walkthroughs

For dedicated step-by-step walkthroughs with full screenshots and real captured outputs, see **[docs/journeys/README.md](journeys/README.md)**:
1. [Cross-Repo Multi-Turn Skill & Context Continuity](journeys/01-cross-repo-multi-turn-skill.md)
2. [CLI Engine Parameters, Secret Redaction, Templates & Cron Schedules](journeys/02-cli-engine-templates-and-schedules.md)
3. [Failed Run Diagnostics, Stderr Highlighting & Error Filtering](journeys/03-failed-run-error-diagnostics.md)
4. [Cross-Repo Skill Sharing, Relationship Map & Interactive PTY](journeys/04-cross-repo-sharing-and-interactive-pty.md)
5. [Zero-Trust Agent Quarantine Lab, Snippet Auditor & Safe Probe](journeys/05-agent-quarantine-lab-and-safe-probe.md)
6. [Side-by-Side Multi-Agent A/B Arena](journeys/06-multi-agent-ab-arena.md)
7. [1-Click Security Playbooks, Ephemeral Git URL Audit & Webhook Alerts](journeys/07-security-playbooks-ephemeral-audit-and-alerts.md)
8. [Unified SARIF 2.1.0 Findings Hub & 22-Item Security Arsenal](journeys/08-sarif-findings-hub-and-security-arsenal.md)
9. [Goal Orchestrator, Formatted Report & Ed25519 Signed Audit](journeys/09-goal-orchestrator-report-and-signed-audit.md)
10. [Control Plane Overview, Tier-4 MicroVM Run Modal & Policy-as-Code](journeys/10-isolation-tiers-policy-as-code-and-control-plane.md)
11. [Unified Human Attention Inbox & Kernel-Enforced Immutable Mandates](journeys/11-attention-inbox-and-immutable-mandates.md)
12. [Live Sandbox Self-Test, Red-Team Gauntlet & Skill A/B Ablation](journeys/12-sandbox-selftest-gauntlet-and-skill-ablation.md)
13. [Always-On Event Router, Pass-Through PR Subscriptions & Runtime MCP Rug-Pull Guard](journeys/13-event-router-pr-subscriptions-and-mcp-guard.md)
14. [Learning Lab, Evolution Proposals & Shared Context Pack](journeys/14-learning-lab-evolution-and-context-pack.md)
15. [Continuous Asset Tagging, CycloneDX SBOM & Threat Watchtower](journeys/15-asset-tagging-sbom-and-threat-watchtower.md)
16. [GitHub Skill Search, Pinned Goal Playbooks & Hardened Goal Verifier](journeys/16-github-skills-goal-playbooks-and-hardened-verifier.md)
17. [Always-On Control Plane, LLM Quota Governor & 4-Criterion Upgrade Gate](journeys/17-always-on-control-plane-quota-governor-and-upgrade-gate.md)


