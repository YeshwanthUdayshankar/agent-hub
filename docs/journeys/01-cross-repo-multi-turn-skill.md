# Journey 1: Cross-Repo Skill Execution with Multi-Turn User Input & Context Continuity

This walkthrough shows how Agent Hub executes a `SKILL.md` skill defined in one repository (`security-skills`) against a different target repository (`billing-api`) in an isolated Git worktree, streams structured tool activity, pauses for user input while preserving native LLM conversation context, and produces reviewable diffs and downloadable artifacts.

---

## Step 1 — Full Input Screen (`Run Agent / Skill / Engine`)

Select `[skill] sec-audit (security-skills)`, target repository `billing-api`, coding CLI runtime `agy`, **Git Worktree** isolation, **Stream Logs**, **Multi-turn interactive session** (keeps context open in `awaiting_input`), and **Auto-approve tool permissions**.

Agent Hub automatically exposes both the external skill directory and the run's artifact output folder to the coding CLI via `--add-dir`.

![Full Input Modal for Cross-Repo Multi-Turn Skill](screenshots/01-cross-repo-multi-turn-skill/01-input-run-modal.png)

---

## Step 2 — Turn 1 Output, Expanded Tool Call & Inline User Reply

After Turn 1 completes, Agent Hub:
- Captures the coding CLI's native conversation ID (`ctx:conv-7f3`) and token usage (`1,932 tok`).
- Renders the structured **Activity & Chat** timeline (User Turn #1 bubble, `[session]` bar, collapsible `view_file` tool card showing both parameters and file output, and the agent's clarifying question).
- Transitions the run to **`awaiting input`** and enables the bottom **Reply to Agent** composer with native session context linked.

![Turn 1 Awaiting Input and Inline Reply Composer](screenshots/01-cross-repo-multi-turn-skill/02-output-turn1-awaiting-input-and-reply.png)

---

## Step 3 — Turn 2 Output (Native Context Preserved Across Turns)

Clicking **Send Input** invokes Turn 2 via `POST /api/runs/{id}/input`, resuming the exact same conversation (`--conversation conv-7f3a91c2-4b8e`) inside the same Git worktree and artifact directory. Turn 2 remembers the Turn 1 `sec-audit` finding, patches `app.py`, writes `security-report.md`, and updates the **Git Diff (1)** and **Artifacts (1)** badges live.

![Turn 2 Output with Preserved Context](screenshots/01-cross-repo-multi-turn-skill/03-output-turn2-context-preserved.png)

---

## Step 4 — Full Raw Log Output

Switching from **Activity** to **Raw Log** displays every startup banner line, resolved command, PID, formatted stream event, user turn separator, tool output, token usage, and turn summary—with line numbers, search, error filter, copy, and `.log` download.

![Full Raw Log Output](screenshots/01-cross-repo-multi-turn-skill/04-output-raw-log.png)

---

## Step 5 — Generated Artifacts & Downloads

Any report saved by the coding agent to `AGENT_HUB_ARTIFACT_DIR` appears immediately in the **Artifacts** tab with inline preview, single-file download, and **Download All (.zip)**.

![Artifacts Preview and Download](screenshots/01-cross-repo-multi-turn-skill/05-output-artifacts.png)

---

## Step 6 — Isolated Git Worktree Diff & 1-Click Apply

Only actual code changes (`app.py`) appear in **Git Diff** (ephemeral staged skills are cleanly excluded). Click **Apply to Target Repo** to merge the patch into `billing-api`, or **Discard Worktree** to abandon it safely.

![Git Worktree Unified Diff](screenshots/01-cross-repo-multi-turn-skill/06-output-git-diff.png)
