# Journey 2: CLI Engine Parameters, Secret Redaction, Run Templates & Cron Scheduling

This walkthrough demonstrates running a typed standalone CLI engine (`Policy Scanner Engine`) against a target repository with a mode-`0600` environment profile, verifying automatic secret redaction, inspecting artifacts and worktree diffs, saving a reusable Run Template, and attaching a recurring cron schedule.

---

## Step 1 — Full Input Screen (Typed CLI Engine Form + Env Profile)

Selecting `Policy Scanner Engine` dynamically renders its typed parameter form (`Target Repository`, `Scan Depth`), **Git Worktree** isolation, and **Env Profile** selector (`staging-secrets (2 vars)`—only profile names and variable keys are exposed to the UI).

![CLI Engine Full Input Modal](screenshots/02-cli-engine-templates-schedules/01-input-cli-engine-run.png)

---

## Step 2 — Output: Live Redacted Log Stream

The engine runs in an isolated Git worktree with `PYTHONUNBUFFERED=1`. Secret values loaded from `staging-secrets.env` are automatically scrubbed to `[REDACTED]` in both the WebSocket stream and persisted `output.log`, alongside the full startup/exit diagnostic banner.

![CLI Engine Output with Secret Redaction](screenshots/02-cli-engine-templates-schedules/02-output-redacted-log.png)

---

## Step 3 — Output: Generated Artifacts (`scan-report.md` & `findings.sarif.json`)

Inspect every generated file inline, download individual artifacts, or download the entire bundle as a `.zip`.

![CLI Engine Generated Artifacts](screenshots/02-cli-engine-templates-schedules/03-output-artifacts.png)

---

## Step 4 — Output: Isolated Worktree Git Diff

Review all files modified or added by the engine before applying them to `billing-api`.

![CLI Engine Worktree Diff](screenshots/02-cli-engine-templates-schedules/04-output-worktree-diff.png)

---

## Step 5 — Full Input Screen: Creating a Reusable Run Template

Save the engine, target repository, typed parameters, isolation mode, and env profile as a named **Run Template** (`Nightly Billing Policy Scan`).

![Create Run Template Full Input Modal](screenshots/02-cli-engine-templates-schedules/05-input-template-modal.png)

---

## Step 6 — Full Input Screen: Creating a Cron Schedule from the Template

Schedules always bind to a saved Run Template (so editing the template propagates live to future scheduled runs). Select a cron preset (`Daily 09:00`) or enter any 5-field cron expression with live next-run previews.

![Create Scheduled Action Full Input Modal](screenshots/02-cli-engine-templates-schedules/06-input-schedule-modal.png)

---

## Step 7 — Output: Active Schedules Dashboard

Manage recurring schedules with **Run Now**, **Pause / Resume**, **Last Run** jump links, and linked template badges.

![Active Scheduled Actions List](screenshots/02-cli-engine-templates-schedules/07-output-schedules.png)
