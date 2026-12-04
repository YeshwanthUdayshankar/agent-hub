# Journey 11 — Unified Human Attention Inbox & Kernel-Enforced Immutable Mandates

**Level 1 Super-Agent Runtime** shifts Agent Hub from a multi-tab monitor to an **attention-minimizing decision control plane** backed by **kernel-enforced Immutable Execution Mandates**.

---

## Step 1 — Unified Human Attention Inbox (`#/inbox`)

Autonomous workers execute quietly in the background (`33 recent succeeded runs` stayed silent without interrupting the user). The **Attention Inbox** surfaces **only** actionable items requiring human judgment:
- **Critical Security Alerts** (Canary `SIGKILL`s, Immutable Mandate Violations, Runtime MCP Rug-Pull Blocks, High/Critical open SARIF findings)
- **Router Mandate Tickets** & **Goal Plan/Replan Approval Gates**
- **Pending Capability Install Gates**
- **Multi-Turn Runs in `awaiting_input`**
- **Verified Mandate-Compliant Worktree Diffs** ready for 1-click **Apply Diff** or **Inspect / PR**

![Human Attention Inbox](screenshots/11a-attention-inbox.png)

---

## Step 2 — Kernel-Enforced Immutable Execution Mandates (`Run Anything`)

Inside the **Run Anything** modal, expanding **Sandbox Policy & Network Allowlist Details** reveals **Immutable Execution Mandate (Kernel & Glob Scope)**:
- **Read-Only Workspace (`kernel --ro-bind / EROFS`)**: Compiles `allow_edits=False` directly into Linux `bwrap --ro-bind`, macOS Seatbelt RO profiles, Docker/Podman `:ro`, and Tier-4 gVisor MicroVM OCI mounts — any mutation attempt fails at the OS kernel with `EROFS`.
- **Allowed Write Globs / Denied Write Globs**: Enforced inline inside `cli_agent_runner.py` and audited post-turn by `verify_mandate_compliance()`, which hard-blocks `POST /api/runs/{id}/worktree/apply` (HTTP `400`) on any violation and embeds both `mandate` and `mandate_compliance` inside Ed25519 Signed Audit Bundles.
- **Max Duration (sec)**: Enforces hard execution wall-clock timeouts.

![Immutable Execution Mandate Controls](screenshots/11b-immutable-mandate-controls.png)
