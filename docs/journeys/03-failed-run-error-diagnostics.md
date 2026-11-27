# Journey 3: Failed Run Diagnostics, Stderr Highlighting & Error Filtering

This walkthrough shows how Agent Hub surfaces full diagnostic context whenever a CLI engine or coding agent exits non-zero—highlighting stderr exceptions, explaining exit codes, enabling 1-click error filtering, and exposing the exact resolved `argv` and inputs.

---

## Step 1 — Full Input Screen (`Strict Policy Validator`)

Launch the `Strict Policy Validator` CLI engine against `billing-api`.

![Failing Engine Full Input Modal](screenshots/03-failed-run-error-diagnostics/01-input-failing-engine.png)

---

## Step 2 — Output: Failure Diagnostic Banner + Full Color-Coded Log

When the process exits with code `2`:
- A prominent rose **Run Failed (exit code 2)** banner summarizes the exit-code meaning and extracts the recent error lines with line numbers (`L10 FatalError`, `L11 ValueError`, `L16 [agent-hub error]`).
- Every stdout, stderr, and `[agent-hub]` lifecycle line is preserved in chronological order with automatic rose highlighting for `*Error:` / `*Exception:` lines.

![Failed Run Full Output with Diagnostic Banner](screenshots/03-failed-run-error-diagnostics/02-output-failed-full-log.png)

---

## Step 3 — Output: 1-Click Errors-Only Filter

Clicking **Filter Errors (3)** (or the `3 errors` pill in the toolbar) isolates only the error lines for rapid triage while keeping full line numbers and `.log` download available.

![Failed Run Errors-Only Filtered View](screenshots/03-failed-run-error-diagnostics/03-output-errors-only.png)

---

## Step 4 — Output: Command & Inputs Inspection

Switch to **Command & Inputs** to verify the exact discrete `argv` array and input parameters used for the failed execution.

![Command and Inputs Tab](screenshots/03-failed-run-error-diagnostics/04-output-command-inputs.png)
