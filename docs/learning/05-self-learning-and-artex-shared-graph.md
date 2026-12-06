# 05 — Self-Learning Engine & ARTEX Shared Context Graph

Agent Hub implements a complete **5-Phase Closed-Loop Self-Learning & Shared Context Graph Engine** (`src/agent_hub/learning/`). Rather than allowing agents to hallucinate unverified instructions into global config, every memory, skill evolution, and brain routing adjustment passes through deterministic gates, Poison Guard static scanning, human feedback signals, and Ed25519-signed rollback.

---

## 1. End-to-End Closed-Loop Learning Flow

```mermaid
flowchart LR
    Exec["Run / Goal Worker / A/B Arena Execution"] -->|Traces & Outcomes| Signals["Human Verdict & Telemetry Hooks (Worktree Apply/Discard, Arena Winner, Goal Facts)"]
    Exec -->|UCB1 Update| Bandit["Contextual Bandit Router (bandit_router.py)"]
    SecInc["Security Incident (Canary / Mandate / Rug-Pull)"] -->|Sanitize + Probe| SecHard["Security Hardener (security_hardener.py)"]
    Signals -->|"check_text_safety()"| Guard["Poison Guard (poison_guard.py)"]
    Guard -->|Trusted / Pending / Quarantined| Mem["Scoped Memories & Playbooks (memory_engine.py + playbooks/*.md)"]
    Mem -->|"Negative Net Score"| Prune["Negative-Lift Pruning"]
    Signals & Mem -->|Cluster Patterns| Synth["Auto-Skill Synthesizer (skill_synthesizer.py)"]
    Mem & Eval["Eval Suites (7 Checks, evaluator.py)"] -->|GEPA Pareto| Evolver["Proposal Evolver (evolver.py)"]
    Synth & Evolver -->|Diff + Metrics| Inbox["Attention Inbox (#/inbox) & Learning Lab (#/learning)"]
    Inbox -->|Approve| Signed["Atomic Apply + Snapshot + Ed25519 Audit Bundle (1-Click Rollback)"]
    Mem & Graph["Asset Tags, SBOM, SARIF, Leases, Coverage"] --> Pack["Context Pack Compiler (context_pack.py)"]
    Pack -->|Planner Prompt| Exec
    Pack -->|19 MCP Tools + 3 Resources| Ext["External MCP Agents (agy, Hermes, Claude Code)"]
```

---

## 2. Phase 1 — Scoped Memory, Poison Guard, Verdict Hooks & Context Packs

### 2.1 Poison Guard (`src/agent_hub/learning/poison_guard.py`)
Every candidate memory rule or skill body passes `check_text_safety()` **before** persistence:
- Invokes `quarantine.scan_text_for_risks()` to reject prompt-injection markers (`<IMPORTANT>`, instruction overrides) and credential-exfiltration patterns.
- Detects stealth Unicode characters (`STEALTH_UNICODE_RE`).
- Rejects canary bypass attempts or untrusted source mandates.
- Unvetted/suspicious strings are stored strictly as `trust_status="quarantined"` (never injected into Context Packs unless explicitly inspected) and rejected outright during Skill Evolution (`synthesize_skill_candidate` raises `ValueError`).

### 2.2 Scoped Playbook Memory & Markdown Mirrors (`memory_engine.py`)
- Memories are scoped across 4 hierarchy levels: `global:*`, `repo:<repo_id>`, `skill:<asset_id>`, and `bundle:<template_id>`, typed as `lesson`, `fact`, or `anti_pattern`.
- Deduplication prevents near-identical spam and bumps version/run provenance (`source_run_ids`).
- Trusted rules atomically regenerate clean Markdown mirrors inside `<data_dir>/playbooks/*.md`.
- **Automatic Verdict Hooks (`record_human_verdict`):**
  - `server.py`: Applying a worktree diff upvotes injected memories (`helpful_count += 1`) and records a positive episode; discarding a worktree downvotes them (`harmful_count += 1`) and records a `discarded` episode.
  - `routers/security_lab.py`: Picking an A/B Arena winner/loser records comparative verdicts and updates contextual routing stats.

### 2.3 ARTEX Shared Context Pack Compiler (`context_pack.py`)
`build_context_pack()` merges seven live workspace signals into a token-budgeted structured packet (`token_budget * 4` chars):
1. **Asset Graph:** Repo identity, deterministic stack tags, direct SBOM dependencies (`inventory_tags`, `inventory_components`).
2. **Open Security Findings:** Relevant open SARIF findings (`file_path`, `start_line`, `rule_id`, `severity`).
3. **Ranked Learned Memories & Workspace Knowledge:** Relevance-scored trusted rules weighted by helpfulness minus harmfulness (`score_relevance`).
4. **Verified Facts & Trust-Fenced Untrusted Observations:** Goal facts (`trusted`) plus optional `<untrusted_observations>` fences if explicitly enabled.
5. **Anchor Coverage Records & Active Work Leases:** Prevents duplicate scans across agents and enforces exclusive coordination on shared targets.
6. **Relevant Past Episodes:** Surfaces prior discarded or failed trajectories so agents avoid repeating blind alleys.

Injected natively into `goal_planner.py` and `goal_orchestrator.py` (replacing fixed `existing_facts[-12:]` truncation).

### 2.4 Bidirectional MCP Bus (`src/agent_hub/mcp_server.py`)
External agents (`agy`, Hermes, Claude Code) connect over `POST /api/mcp` or `agent-hub mcp` (`stdio`) to **19 MCP Tools** and **3 MCP Resources**:
- **Goal & Capability Tools:** `list_capabilities`, `create_goal`, `get_goal`, `approve_goal`, `continue_goal`, `search_knowledge`.
- **Phase 1 Shared-Graph Tools:** `get_context_pack`, `query_asset_graph`, `query_exploration`, `commit_fact`, `record_coverage`, `claim_lease`, `release_lease`, `vote_memory`.
- **Phase 2–4 Evolution, Routing & Hardening Tools:** `list_evolution_proposals`, `recommend_brain`, `list_negative_lift`, `synthesize_skill`, `record_security_incident`.
- **Live MCP Resources:** Workspace Context Pack, Open SARIF Security Findings, and Trusted Learned Memories.

---

## 3. Phase 2 — Deterministic Eval Suites, GEPA Pareto Evolution & Signed Rollback

- **Eval Evaluator (`evaluator.py`):** Evaluates candidate skills/playbooks across 7 deterministic check types (`exact`, `contains`, `not_contains`, `regex`, `json_valid`, `json_keys`, `python_assert`), producing `EvalRunRecord` accuracy scores, security flags, cost, and duration.
- **GEPA Pareto Evolver (`evolver.py`):** Compares baseline vs. candidate runs (`compute_pareto_frontier()`), generates unified diffs, and creates `EvolutionProposalRecord` entries (`pending_review`) in both `evolution_proposals` and `attention.py` (`kind="learning_proposal"`).
- **Atomic Apply + Drift Protection + Rollback:**
  - `approve_proposal()` validates path confinement (`target_path`), verifies SHA-256 baseline hash to abort on concurrent disk edits (unless `force=True`), snapshots the prior file under `<data_dir>/proposals/<id>/`, writes atomically, and generates an **Ed25519 Signed Audit Bundle** embedding the `diff_text`, baseline eval ID, and candidate eval ID.
  - `rollback_proposal()` atomically restores the pre-change snapshot (or removes newly created files when `base_sha256 == "NEW_FILE"`) and marks the proposal `rolled_back`.

---

## 4. Phase 3 — Contextual Bandit Routing & Negative-Lift Pruning (`bandit_router.py`)

- **Task Clustering:** Deterministic keyword taxonomy (`classify_task_cluster`) maps tasks into clusters (e.g., `security_audit`, `testing`, `bugfix`, `docs`, `refactor`, `backend_api`, `frontend_ui`, `general`).
- **UCB1 Contextual Scoring (`score_routing_stat`):** Combines empirical success rate, UCB1 exploration bonus (`sqrt(2 * ln(N) / n_i)`), human accept/reject signal, cost/latency penalties, and heavy security incident penalties across fallback scopes `(repo, asset) -> (repo, *) -> (*, asset) -> (*, *)`.
- **`$0` Local Parity Promotion:** Whenever a free local brain (e.g., `api:ollama`) achieves `trials >= 3`, `security_incidents == 0`, and `success_rate >= local_parity_threshold` (default `0.85`), `recommend_brains()` automatically promotes it to `#1` in `ModelPool.reorder_by_scores()` (`providers.py`).
- **Negative-Lift Pruning (`find_negative_lift_candidates`, `retire_negative_lift_memories`):** Flags trusted rules whose net votes drop to `<= max_net_score` (`-1` by default) and underperforming routes (`success_rate < 0.35` or `security_incidents > 0`), letting operators retire bad rules in 1 click so Context Packs stop injecting them.

---

## 5. Phase 4 — Auto-Skill Synthesis, Security Hardening, Policy & Graph Events

- **Auto-Skill Synthesizer (`skill_synthesizer.py`):** Mines recurring succeeded episodes by `(task_cluster, repo_id)` paired with matching trusted lessons, drafts a clean Poison-Guard-checked `SKILL.md` plus a companion `EvalSuiteRecord`, and queues an `EvolutionProposalRecord` (`base_sha256="NEW_FILE"`) for Attention Inbox approval.
- **Security Negative Learning (`security_hardener.py`):**
  - Benign package-registry egress blocks (`pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org`, `proxy.golang.org`, `sum.golang.org`, `crates.io`, `index.crates.io`) are classified as `benign_friction` with allowlist host hints instead of polluting negative memory.
  - Hostile/unsafe incidents (`canary_kill`, `mandate_violation`, `mcp_rug_pull`) redact sensitive paths (`~/.ssh`, `~/.aws`, `/etc/shadow`), store a scoped `anti_pattern` rule, and write an idempotent JSON **Gauntlet regression probe** (`AH_REGRESSION_*`) into `<data_dir>/gauntlet_probes/`.
- **Learning Policy (`policy.py` -> `LearningPolicy`):** Governs `enabled`, `auto_apply_lessons`, `require_inbox_for_skills`, `prefer_local_reflector`, `monthly_usd_cap`, `min_eval_delta`, and `block_learning_from_quarantine`.
- **ARTEX Graph Event Bridge (`event_bridge.py`):** Sweeps Shared Graph telemetry for `failure_spike` (repeated recent failures) and uncovered critical SARIF `graph_finding` nodes (skipping anchors already covered by active `coverage_records` or `work_leases`), emitting events directly into `EventRouterService`.

---

## 6. Phase 5 — Learning Lab UI (`#/learning`) & Inbox Controls (`#/inbox`)

- **Learning Lab (`web/src/components/LearningLabView.tsx`):** Unified 4-tab console (**Memories & Playbooks**, **Evolution & Skills**, **Routing Intelligence**, **Security & Context Pack**) covering rule creation/voting/retirement, recent episodes, negative-lift banner, eval suites + run history, manual & pattern-mined `SKILL.md` synthesis, unified diff preview + Approve/Reject/Rollback + Ed25519 Audit Bundle download, contextual bandit tester, Gauntlet probe synthesizer, active Work Leases + Coverage viewer, Policy summary, and live Context Pack preview.
- **Attention Inbox (`web/src/components/AttentionInboxView.tsx`):** Surfaces pending `learning_proposal` items with an `Evolution Proposals` filter pill, inline unified diff preview, and 1-click **Approve & Apply**, **Reject**, and **Open Learning Lab** actions.
