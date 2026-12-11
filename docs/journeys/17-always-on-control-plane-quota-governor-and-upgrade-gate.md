# Journey 17 — Always-On Control Plane, LLM Quota Governor & 4-Criterion Upgrade Reasoning Gate

This journey exercises the **v0.3.0 Always-On Control Plane** (`#/control-plane`), grouped 4-section navigation shell, live **LLM Quota** sidebar footer pill, **Spawnable Specialist Agents**, strict **4-Criterion Upgrade Reasoning Gate**, and **Native Attention Inbox Upgrade Approval** (verified end-to-end by **Flow 26** in `web/e2e/ui.e2e.mjs`).

---

## 1. Grouped 4-Section Navigation, Global Search & Live Quota Footer (`#/`)

Agent Hub v0.3.0 organizes all 14 views into 4 focused sidebar groups—**Operate** (`Overview`, `Attention Inbox`, `Control Plane`, `Goals`), **Workspace** (`Repositories`, `Library`, `Agent Bundles`, `Relationship Map`), **Safety & Learning** (`Security Lab`, `Learning Lab`, `Event Router`), and **Runtime** (`Runs`, `Schedules`, `Runners & Config`):
- The sidebar footer displays a live clickable **LLM Quota** pill (green when healthy, amber at `<= 25%` soft-reroute, rose at `<= 15%` hard-reserved) that jumps straight to `#/control-plane`.
- The global topbar search box searches across repositories, skills, subagents, CLI engines, goals, and runs with instant popover navigation.

![Overview Dashboard with Grouped Sidebar & Live Quota Pill](../screenshots/01-overview.png)

---

## 2. Always-On Conductor & LLM Quota Governor (`#/control-plane`)

1. Open **Control Plane** (`#/control-plane`) to inspect the live **Main Orchestrator Conductor** running hybrid `$0`-token heartbeats (escalating to LLM reasoning only on anomalies or new goals).
2. Review the **LLM Quota & Exhaustion Governor** gauges showing live `agy usage` 5h/7d windows, HTTP `x-ratelimit-*` header telemetry, and 5h/24h token & USD spend across every configured brain.
   - Background automation automatically **soft-reroutes at 25% remaining** and **hard-reserves at 15% remaining** so interactive coding sessions never lose headroom.
3. Click **Run Heartbeat Now** to execute an immediate `$0` deterministic probe cycle and watch real-time updates arrive over WebSocket (`control_plane_updated`).

![Always-On Control Plane & LLM Quota Governor](../screenshots/29-control-plane-overview.png)

---

## 3. Deterministic Permission Boundaries (`L0`–`L4`), Core Goals & Spawnable Specialist Agents (`Run Now`)

1. Add standing organizational objectives under **Core Goals** (e.g., `Audit dependency CVEs nightly`) with priority levels (`P10`–`P50`).
2. Inspect every Specialist Agent card to see its **Permission Tier badge** (**`L0 Observer`**, **`L1 Advisor`**, **`L2 Sandboxed`**, or **`L3 Delegator`**), its **Boundary Strip** (`Read-Only` vs `Worktree Edits`, sandbox profile, daily run/token cap, and SHA-256 `pol:<hash>`), its execution mode (**`Deterministic ($0)`**, **`Hybrid ($0 → LLM)`**, or **`LLM-Driven`**), and its capability chips (`quota_probe`, `failure_cluster_scan`, `git_hygiene_check`).
   - Built-in least-privilege defaults: `Health & Failure Sentinel` (`L0 Observer`), `LLM Quota Governor` (`L1 Advisor`), `App Upgrade Agent` (`L2 Sandboxed`), `Main Orchestrator` (`L3 Delegator`).
   - All tiers are capped by `~/.config/agent-hub/policy.yaml` (`control_plane.max_agent_tier`), enforce monotonic delegation attenuation (`child <= parent`), compile into kernel-enforced SHA-256 `ExecutionMandate` objects when launching Goals, and permanently deny all **L4 Human-Only HITL actions** (`push_main`, `create_release_tag`, `sign_license`, `send_external_email`, `disable_sandbox`, `edit_own_permissions`, `approve_own_upgrade`, `modify_org_policy`).
3. Click **Spawn Agent** to open the builder (including the **Deterministic Permission Boundary** selector, daily run/token caps, allowed egress domains, and extra denied write globs), choose from **5 one-click Specialist Blueprints** wired to **7 built-in `$0` deterministic probes** (such as *Worktree & Git Hygiene Sweeper* at `L0 Observer`), click **Register Agent**, and click **Run Now** to execute the probe immediately.
4. Dry-run any agent's permission gate via `POST /api/control-plane/agents/{id}/permissions/check` to inspect the exact `PermissionDecision` and compiled `ExecutionMandate`.

![Control Plane Core Goals & Spawned Specialist Agent](../screenshots/29b-control-plane-agents.png)

---

## 4. Strict 4-Criterion Upgrade Reasoning Gate & Native Attention Inbox Approval

1. Click **Scan User Goals** (or **Propose Upgrade** + **Evaluate Gate**) to evaluate capability gaps on a transparent `0–100` rubric across 4 criteria (`25 pts` each):
   - **Goal Demand & Alignment**
   - **Capability Gap & Multi-Layer Fit** (`existing_capability` vs `skill_or_mcp` vs `specialist_agent` vs `core_app_upgrade`)
   - **Feasibility & Safety / HITL** (with **Hard Policy Vetoes** that auto-reject sandbox bypasses or direct pushes to `main`, even if `force_queue=True`)
   - **Leverage, ROI & Quota Headroom**
2. Proposals scoring **`>= 75/100`** with zero vetoes enter **Pending Review** and surface natively inside **Attention Inbox** (`#/inbox`) as **`App Upgrade`** cards with **Approve Upgrade**, **Reject**, and **Open Control Plane** actions; proposals scoring `< 60` or vetoed are logged under **Evaluated / Filtered** and never pollute your inbox.

![4-Criterion Upgrade Reasoning Gate & Conductor Decision Feed](../screenshots/30-upgrade-reasoning-gate.png)

![Native App Upgrade Approval inside Attention Inbox](../screenshots/31-attention-inbox-upgrade.png)
