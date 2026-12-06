# Journey 14 — Learning Lab, Evolution Proposals & Shared Context Pack

This journey exercises the complete **Phase 5 Closed-Loop Self-Learning & ARTEX Shared Context Graph** UI workflow across **Learning Lab** (`#/learning`) and **Attention Inbox** (`#/inbox`), as verified end to end by **Flow 23** in `web/e2e/ui.e2e.mjs`.

---

## 1. Scoped Playbook Memory & Human Feedback (`#/learning` → Memories & Playbooks)

1. Open **Learning Lab** from the left sidebar (`#/learning` hash updates cleanly).
2. Click **Add Rule** and enter a scoped engineering rule (e.g., title `Pin Deterministic Regression Rule`, scope `repo` or `global`, kind `lesson`). Poison Guard automatically scans the rule before persistence.
3. Click the **Upvote (`+1 Helpful`)** control on the card—net score increments live and regenerates the Markdown mirror under `<data_dir>/playbooks/*.md`.
4. View **Recent Learning Episodes** right below the rule cards, and retire flagged low-scoring memories in 1 click whenever the **Negative-Lift Cleanup** banner appears.

---

## 2. Eval Suites, Draft Skill Proposals & Inbox Review (`#/learning` + `#/inbox`)

1. Switch to the **Evolution & Skills** sub-tab.
2. Click **New Eval Suite** and register a deterministic check (`contains`, prompt, target scope).
3. Click **Draft Skill Proposal**, enter skill name `e2e-learned-skill`, cluster, description, and verified steps, then click **Generate Proposal & Queue for Review**.
4. Navigate to **Attention Inbox** (`#/inbox`) and click the **Evolution Proposals (1)** filter pill. Inspect the inline colorized unified diff preview and click **Open Learning Lab** (or approve/reject directly from the Inbox card).
5. Back inside **Evolution & Skills**, click **View Diff** → **Approve & Apply**, open the **Ed25519 Signed Audit Bundle** modal to inspect or download the signed JSON provenance pack, then test **Rollback** to verify atomic reversion to `rolled_back`.

---

## 3. Contextual Bandit Routing Intelligence (`#/learning` → Routing Intelligence)

1. Switch to **Routing Intelligence** to inspect observed `(task_cluster, brain_id, repo_id)` trial rates, human verdicts, security incident counts, average cost, and latency.
2. Click **Recommend Brain** in the interactive tester to view detected `task_cluster`, winning brain, UCB1 `bandit_score`, and `$0 Local Parity Promoted` badges when free local models match frontier accuracy.

---

## 4. Security Hardening, Graph Triggers, Leases & Context Pack (`#/learning` → Security & Context Pack)

1. Inspect the active `LearningPolicy` (`policy.yaml`) rules and trigger an **ARTEX Graph Event Trigger Sweep**.
2. Click **Record Security Incident** inside the Gauntlet card, submit an incident (e.g., `canary_kill` mentioning `~/.ssh/id_rsa`), and confirm sensitive paths are redacted while both a defensive `anti_pattern` rule and a **Gauntlet regression probe** (`AH_REGRESSION_*`) are synthesized.
3. Click **Compile Context Pack** to preview the exact prompt assembled from Asset Tags/SBOM, SARIF findings, trusted playbook rules, Coverage stamps, and Active Work Leases for internal workers and external MCP agents.
