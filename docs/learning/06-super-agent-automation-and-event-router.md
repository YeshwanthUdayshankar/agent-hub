# 06 — Super-Agent Automation, Event Router & Operations Control

Agent Hub's automation stack lets autonomous workflows react continuously to repository changes, security regressions, and PR activity while keeping human cognitive load near zero.

---

## 1. Zero-Tool Event Router & Mandate Tickets (`src/agent_hub/event_router.py`)

Instead of waking an expensive agent LLM on every webhook or commit, the **Event Router** evaluates structured rules deterministically before spawning any worker:

```mermaid
flowchart LR
    Src["Git Watcher / SARIF Sync / Graph Triggers / Webhook"] -->|RouterEventIngestRequest| Engine["EventRouterService"]
    Engine -->|Check active PR Thread Subscriptions| Pass{"Matches Active PR/Thread?"}
    Pass -->|Yes| Deliver["Pass-Through Delivery to Owning Worktree Run/Goal (Zero Router Wake)"]
    Pass -->|No| Rules["Match RouterRules (event_kind, repo_name, branch_pattern, ignore_patterns, min_severity)"]
    Rules -->|Filtered e.g. skip ci| Silent["disposition = filtered_noise"]
    Rules -->|Actionable| Ticket["Issue SHA-256 MandateTicketRecord (pending_approval)"]
    Ticket --> Inbox["Surfaces in Attention Inbox (#/inbox) & Event Router (#/router)"]
    Inbox -->|Human Clicks Dispatch Worker| Goal["Scoped Goal Campaign Bounded by Ticket Mandate"]
```

### Supported Event Kinds
- **`git_commit`**: Detected by background workspace watcher (`POST /api/router/scan`) or simulated in UI (`Noise [skip ci]`, `Actionable Commit`).
- **`sarif_regression`**: Newly introduced or escalated SARIF findings.
- **`pr_comment`** / **`ci_failure`**: PR feedback and CI logs.
- **Phase 4 Shared-Graph Events:** **`graph_finding`** (uncovered critical SARIF finding), **`failure_spike`** (repo failure threshold exceeded), and **`skill_drift`**.

### Mandate Tickets
Each `RouterRule` embeds Mandate defaults (`mandate_allow_edits`, `mandate_allowed_write_globs`, `mandate_denied_write_globs`, `security_profile`, `max_duration_seconds`). Escalated tickets render a ready-to-launch prompt and SHA-256 **Execution Mandate** waiting for a single click (**Dispatch Worker** or **Dismiss**) in `#/inbox` or `#/router`.

---

## 2. Pass-Through PR Thread Subscriptions (`#/router`)

When an Agent Hub Run or Goal Campaign already owns a worktree branch or PR (`https://github.com/.../pull/77`):
1. A **`ThreadSubscriptionRecord`** binds `(repo_name, thread_ref, branch)` to `owner_kind` (`run` or `goal`) + `owner_id`.
2. Subsequent `pr_comment` or `ci_failure` events matching that thread **bypass the Router entirely** (`disposition = pass_through_routed`), append directly to the owning worker's session (including `"succeeded"` goals for follow-up revisions), and record an auditable delivery entry in the UI timeline.

---

## 3. Composable Agent Bundles (`#/bundles`, `routers/automation.py`)

`TemplateRecord` acts as reusable **Agent Bundles** uniting four orthogonal axes:
- **Capability Layer:** Selected `SKILL.md` skills (`ephemeral_asset_ids`), subagent, or CLI Engine (`asset_id`).
- **Intelligence Layer:** Preferred Brain (`brain_id` / `runner_cli`, e.g., `cli:claude`, `api:ollama`).
- **Isolation & Mandate Layer:** `security_profile`, `sandbox_backend`, `isolation_mode`, and immutable Mandate settings (`allow_edits` read-only enforcement compiled to kernel RO mounts).
- **Starter Presets:** Built-in UI templates (such as **Read-Only Security Auditor**) configure Kernel RO (`--ro-bind`) + vetted security skills in 1 click.

---

## 4. Cron Scheduler & Autostart Service (`scheduler.py`, `service.py`)

- **Scheduler (`#/schedules`):** Supports standard 5-field cron expressions (`0 9 * * 1-5`, `*/15 * * * *`) and aliases (`@hourly`, `@daily`, `@weekly`), live next-3-runs preview, Pause/Resume toggle, and immediate **Run Now** trigger launching headless isolated worktree runs.
- **OS Autostart (`agent-hub service install|status|uninstall|print`):** Generates and installs native `systemd --user` units on Linux or `launchd` LaunchAgents on macOS so schedules and background watchers survive reboots.

---

## 5. Cost Analytics, Local-Model Savings & Notifications

- **USD & Savings Analytics (`analytics.py`, `routers/pro.py`):** Tracks actual API spend alongside calculated dollars saved by running `$0` local Ollama models (surfaced on Overview with monthly budget alerts and `GET /api/analytics/costs/export.csv` export).
- **Security Webhook Alerts (`notifications.py`):** SSRF-validated webhook delivery (`Slack`, `Discord`, `Generic JSON`) for critical triggers (`notify_on_canary_kill`, `notify_on_critical_sarif`, `notify_on_goal_approval`), with `allow_local_webhook` explicitly opt-in.
- **Offline Ed25519 Licensing (`licensing.py`):** Validates `AHPRO-<payload>.<sig>` tokens cleanly offline using pure-Python Ed25519 without phone-home telemetry.
