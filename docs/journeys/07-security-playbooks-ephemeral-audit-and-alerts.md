# Journey 07: 1-Click Security Playbooks, Ephemeral Git URL Audit & Webhook Alerts

This walkthrough covers **Security Lab → Playbooks & Alerts**, showing all 5 built-in 1-click Security Playbooks, the zero-persistence **Ephemeral Git URL Audit**, immediate SSRF protection on security webhooks, and sub-second Playbook-to-Goal launch.

---

## Step 1 — 1-Click Security Playbooks & Ephemeral Git URL Security Audit

In **Playbooks & Alerts**, all 5 pre-configured playbooks are ready to launch against any discovered repository:
1. **Full Repo AppSec Audit** (`safe_sandbox`)
2. **Fast PR / Pre-Release Security Gate** (`airgapped`)
3. **OWASP API & Auth Boundary Review** (`safe_sandbox`)
4. **Dependency, CVE & Supply-Chain Vetting** (`safe_sandbox`)
5. **AI, Prompt & MCP Red-Team Audit** (`airgapped`)

Below the playbooks, pasting an external GitHub URL into **Ephemeral Git URL Security Audit** and clicking **Audit & Wipe** clones the repository with hardened `git` flags into an isolated scratch folder, runs static supply-chain & prompt-injection checks, signs an Ed25519 audit bundle, and **immediately deletes the clone**.

![Security Playbooks and Ephemeral Git URL Audit](screenshots/07-playbooks-ephemeral-audit-and-alerts/01-playbooks-and-ephemeral-audit.png)

**Captured Output (Ephemeral Git URL Audit):**
- Repository: `quickstart-resources`
- **Trust Score:** `96/100`
- **Files Scanned:** `41` · `2 finding(s)` (auto-ingested into SARIF Findings Hub)
- **Scratch clone wiped:** `Yes ✓`
- **Signed Ed25519 Report:** Downloadable JSON bundle ready immediately

---

## Step 2 — SSRF Guard on Slack / Discord / Webhook Security Alerts

Attempting to save a loopback or non-HTTPS webhook (`http://127.0.0.1:9999/ssrf-test`) is **rejected immediately on Save Alerts** (`HTTP 400`) without writing the invalid URL to `notifications.yaml`.

![Webhook SSRF Validation Banner](screenshots/07-playbooks-ephemeral-audit-and-alerts/02-output-webhook-ssrf-guard.png)

**Captured Error Output (`PUT /api/security/notifications`):**
```json
{
  "detail": "Webhook URL must use https:// (enable allow_local_webhook for local http endpoints)"
}
```

---

## Step 3 — Instant 1-Click Playbook Launch to Reviewable Goal Plan

Selecting `payment-service` and clicking **Launch Playbook** on **Full Repo AppSec Audit** navigates directly to `#/goals/<goal_id>` in **<150 ms**, where the Strategist Planner builds a read-only sandboxed execution plan and pauses at the human permission gate (**Approve & Execute**).

![Playbook Launched into Reviewable Goal Plan](screenshots/07-playbooks-ephemeral-audit-and-alerts/03-output-playbook-launched-goal.png)
