# Journey 16 — GitHub Skill Search, Pinned Goal Playbooks & Hardened Goal Verifier

This journey walks through discovering and importing community AI skills directly from GitHub, pinning a default **Goal Playbook** (such as `github/spec-kit`) across all Goals, and executing verified multi-stage campaigns with per-intent delta-diff verification and quota-enriched ModelPool visibility (verified end-to-end by **Flows 24 & 25** in `web/e2e/ui.e2e.mjs`).

---

## 1. GitHub Skill & Agent Repository Search (`#/library` → Search GitHub Skills)

1. Open **Library** (`#/library`) from the **Workspace** sidebar section and click **Search GitHub Skills**.
2. Enter a query (e.g., `playwright` or `fastapi`) and click **Search GitHub**.
3. Review repository metadata, trust score (`Trust 100/100`), detected native `SKILL.md` files, and live **Repository README / SKILL.md Preview** before importing anything.
4. Click **Add Skill to Library** (for native `SKILL.md` packs) or **Add as Subagent** (synthesizing a clean subagent from README-only repositories)—or check **Pin as default methodology for all Goals**.

![GitHub Skill & Agent Search Modal](../screenshots/27-github-skill-search.png)

---

## 2. Pinning a Default Goal Playbook (`#/goals` — Active Goal Methodology)

1. From any Library item, click **Pin to All Goals**, OR navigate to **Goals** (`#/goals`) and click **+ Import from GitHub URL** inside the **Active Goal Methodology** bar.
2. Paste a workflow repository URL such as `https://github.com/github/spec-kit` and click **Import & Pin for All Goals**.
   - Agent Hub runs Zero-Trust Quarantine scanning first (blocking prompt injection / hidden Unicode with a structured `422` findings preview and explicit human override option).
   - Ordered workflow stages (e.g., `constitution → specify → plan → tasks → implement`) render live in the **Pipeline** preview bar.
3. Toggle **Unpin Default** or pass `"playbook_id": "none"` on `POST /api/goals` whenever you want a single Goal to run without the pinned playbook.

![Active Goal Methodology & Inline GitHub Playbook Import](../screenshots/28-goal-playbooks-methodology.png)

---

## 3. Hardened Goal Verifier, Per-Intent Delta Diffs & Quota-Enriched ModelPool

1. Launch a Goal with **Generate Execution Plan**, review every proposed step, capability, and install gate, then click **Approve & Execute**.
2. In **Goal Detail**, the **ModelPool** strip displays live **Control Plane LLM Quota Governor** status per brain (`local ∞`, `% remaining`, `soft-reroute`, or `reserved`) alongside active failover state.
3. During execution:
   - Each intent snapshots worktree file SHA-256 hashes before and after running so **per-intent delta diffs** are evaluated—stale diffs from earlier playbook stages can never mask a no-op downstream step.
   - Code implementation steps (`:implement` / code & test intents) must produce real non-doc code/test changes; hitting `max_steps` or pausing on `ask_user` fails verification cleanly instead of false-greening.
   - Edit-enabled coding steps rerouted off a `hard_reserved` CLI automatically prefer another **healthy coding CLI** (`cli:claude` / `cli:gemini`) before spilling over to local `api:ollama`.

![Goal Plan Approval Gate](../screenshots/21-goals-plan-approval.png)

![Completed Goal Report & Deliverables](../screenshots/22-goals-completed.png)
