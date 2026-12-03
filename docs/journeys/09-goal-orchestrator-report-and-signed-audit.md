# Journey 09: Goal Orchestrator (Plan → Approve → Execute), Formatted Report & Signed Audit

This walkthrough shows the **Goal Orchestrator** lifecycle: high-level campaign creation, human-approved sandboxed execution, Dual-Graph Knowledge Graph verification, **Formatted / Raw `.md`** report rendering, Phase-2 state continuation, and Ed25519 Signed Audit verification.

---

## Step 1 — Goal Orchestrator Composer & Campaigns Dashboard

The **Goals (`#/goals`)** dashboard provides the Goal Orchestrator composer (with **Safe Sandbox / Air-Gapped / Monitored** guardrails, **Self-Healing Brain Failover Pool**, token budget, and **Carry Forward Saved State** selector) above the live **Goal Campaigns** grid.

![Goal Orchestrator Composer and Campaigns Grid](screenshots/09-goal-orchestrator-and-signed-audit/01-input-goals-orchestrator.png)

---

## Step 2 — Verified Execution Plan, Knowledge Graph & Phase-2 Continuation

After clicking **Approve & Execute**, the sandboxed worker runs `MCP & Skill Security Auditor` inside `Safe Sandbox`, verifies exit code `0`, records verified Knowledge Graph facts, saves a durable disk checkpoint (`state.json` & `execution_plan.md`), and unlocks **Continue with a Further Goal** (**Continue Here (Phase 2)** or **Fork as New Goal**).

![Completed Goal Campaign Detail and Verified Step](screenshots/09-goal-orchestrator-and-signed-audit/02-output-goal-plan-and-knowledge-graph.png)

---

## Step 3 — Synthesized Formatted Report (`Formatted` / `Raw .md`) & Ed25519 Signed Audit

Opening **Final Report & Diff** renders the synthesized Markdown completion report cleanly with 1-click **Formatted / Raw `.md`** switching and **Download `.md`**, while the header **Signed Audit** button exports an Ed25519-signed tamper-evident bundle covering all 6 campaign evidence sections.

![Formatted Synthesized Goal Report and Signed Audit](screenshots/09-goal-orchestrator-and-signed-audit/03-output-formatted-report-and-signed-audit.png)

**Captured Goal Ed25519 Verification Output (`POST /api/audit-bundle/verify`):**
```json
{
  "valid": true,
  "signature_valid": true,
  "subject_kind": "goal",
  "sections_verified": [
    "campaign",
    "events",
    "facts",
    "install_requests",
    "intents",
    "worktree_diffs"
  ],
  "tampered_sections": [],
  "errors": []
}
```
