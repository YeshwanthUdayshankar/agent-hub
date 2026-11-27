# Journey 4: Cross-Repo Skill Sharing, Relationship Map & Interactive PTY Terminal

This walkthrough covers two interactive control-plane workflows:
1. Attaching a `SKILL.md` asset from one repository into another via Copy/Pin and inspecting the live **Relationship Map**.
2. Running an interactive terminal workflow (`Release Approval HITL Gate`) inside Agent Hub's embedded `xterm.js` PTY terminal and inspecting its persisted raw log.

---

## Step 1 — Full Input Screen: Attach Asset Across Repositories

From the **Skills** catalog, open **Attach to Repos** on `sec-audit`, choose **Copy / Pin** (with SHA-256 drift tracking and 1-click Sync), pick the target convention (`.agents/skills/`), and select `billing-api`.

![Attach Asset Across Repos Full Input Modal](screenshots/04-cross-repo-sharing-and-pty/01-input-attach-modal.png)

---

## Step 2 — Output: Interactive Relationship Map

The **Relationship Map** visualizes every schedule/CLI runtime, shared skill/subagent/engine, and target repository as an interactive 3-column SVG graph. Clicking `sec-audit` highlights its ownership and cross-repo installation edges.

![Relationship Map Showing Cross-Repo Skill Attachment](screenshots/04-cross-repo-sharing-and-pty/02-output-relationship-map.png)

---

## Step 3 — Full Input Screen: Launching an Interactive PTY Run

Select `Release Approval HITL Gate` (which automatically selects **Interactive PTY** mode).

![Interactive PTY Full Input Modal](screenshots/04-cross-repo-sharing-and-pty/03-input-pty-run.png)

---

## Step 4 — Output: Embedded `xterm.js` Interactive PTY Terminal

Type directly into the browser terminal (`yes` + Enter) to respond to the interactive prompt in real time over `/api/runs/{id}/pty`.

![Interactive xterm.js PTY Terminal Output](screenshots/04-cross-repo-sharing-and-pty/04-output-pty-terminal.png)

---

## Step 5 — Output: Persisted Raw Log Toggle on PTY Runs

Even for PTY sessions, clicking **Raw Log** switches to the searchable, copyable, downloadable log containing the full startup banner, interactive transcript (`DECISION=YES`), and exit footer.

![PTY Run Raw Log View](screenshots/04-cross-repo-sharing-and-pty/05-output-pty-raw-log.png)
